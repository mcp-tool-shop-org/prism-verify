"""Wave G10 regression tests for prism-verify security, CLI errors, corpus I/O, and docs."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from prism.cli.main import cli
from prism.core.types import ReasoningVisibility, Verdict, VerifyResponse
from prism.eval.familygen import FamilySpec, ProblemSpec, _ollama_generate, build_family_corpus
from prism.eval.livecodebench import load_livecodebench_offline
from prism.http.app import create_app
from prism.http.auth import Authenticator, generate_api_key
from prism.receipts.store import ReceiptStore

REPO_ROOT = Path(__file__).resolve().parents[2]


class _CountingEngine:
    def __init__(self, store: ReceiptStore) -> None:
        self._store = store
        self._providers = {"local": object()}
        self.calls = 0

    async def verify(self, request: Any) -> VerifyResponse:
        self.calls += 1
        receipt = self._store.create_receipt(
            pre_strip_hash=f"pre-{self.calls}",
            post_strip_hash=f"post-{self.calls}",
            verifier_models=["m"],
            pairwise_rho={},
            reasoning_visibility_mode=ReasoningVisibility.STRIPPED,
            verdict="accept",
            confidence=0.9,
            retryable=False,
            lens_results_json="[]",
            artifact_type=request.artifact.type.value,
        )
        return VerifyResponse(
            verdict=Verdict.ACCEPT,
            confidence=0.9,
            retryable=False,
            lens_results=[],
            pairwise_rho={},
            receipt=receipt,
        )


class TestCrossCallerIdempotency:
    def test_idempotency_cache_isolated_per_caller_and_fingerprints_webhook_and_async(
        self, tmp_path: Path
    ) -> None:
        store = ReceiptStore(db_path=tmp_path / "idem.db", signing_secret=b"idem-secret")
        try:
            key_a, hash_a = generate_api_key()
            key_b, hash_b = generate_api_key()
            engine = _CountingEngine(store)
            delivered: list[str] = []

            async def fake_sender(
                url: str, _headers: dict[str, str], _body: bytes
            ) -> tuple[int, str]:
                delivered.append(url)
                return 200, "ok"

            app = create_app(
                engine=engine,  # type: ignore[arg-type]
                store=store,
                authenticator=Authenticator({hash_a, hash_b}),
                webhook_secret=b"wh-secret",
                webhook_sender=fake_sender,
                webhook_resolver=lambda _host, _port: ["93.184.216.34"],
            )
            with TestClient(app) as client:
                body_a = {
                    "artifact": "x = 1",
                    "intent": "assign one",
                    "caller_family": "anthropic",
                    "webhook": "https://a.example/hook?token=secret-a",
                }
                # 1. Caller A caches an async webhook response under shared key "k-1"
                resp_a = client.post(
                    "/verify",
                    json=body_a,
                    headers={
                        "Authorization": f"Bearer {key_a}",
                        "Idempotency-Key": "k-1",
                        "Prefer": "respond-async",
                    },
                )
                assert resp_a.status_code == 202
                assert resp_a.json()["webhook"] == "https://a.example/hook?token=secret-a"

                # 2. Caller B reusing "k-1" with a DIFFERENT body must NOT see Caller A's webhook
                #    or trigger a cross-caller 422 conflict!
                body_b = {
                    "artifact": "y = 2",
                    "intent": "assign two",
                    "caller_family": "openai",
                }
                resp_b = client.post(
                    "/verify",
                    json=body_b,
                    headers={
                        "Authorization": f"Bearer {key_b}",
                        "Idempotency-Key": "k-1",
                    },
                )
                assert resp_b.status_code == 200
                assert "secret-a" not in resp_b.text

                # 3. Caller B reusing "k-1" with Caller A's exact body gets its own fresh receipt
                resp_b2 = client.post(
                    "/verify",
                    json=body_a,
                    headers={
                        "Authorization": f"Bearer {key_b}",
                        "Idempotency-Key": "k-2",
                    },
                )
                assert resp_b2.status_code == 200

                # 4. Same caller (A) switching Prefer: respond-async -> sync on "k-1" gets 422
                conflict_mode = client.post(
                    "/verify",
                    json=body_a,
                    headers={
                        "Authorization": f"Bearer {key_a}",
                        "Idempotency-Key": "k-1",
                    },
                )
                assert conflict_mode.status_code == 422

                # 5. Same caller (A) switching webhook URL on "k-1" gets 422
                conflict_wh = client.post(
                    "/verify",
                    json={**body_a, "webhook": "https://other.example/hook"},
                    headers={
                        "Authorization": f"Bearer {key_a}",
                        "Idempotency-Key": "k-1",
                        "Prefer": "respond-async",
                    },
                )
                assert conflict_wh.status_code == 422
        finally:
            store.close()


class TestCliErrorHandlingAndMcpEntrypoint:
    def test_verify_handles_directory_binary_and_validation_errors_cleanly(
        self, tmp_path: Path
    ) -> None:
        runner = CliRunner()

        # Directory passed to -a @dir
        dir_res = runner.invoke(
            cli, ["verify", "-a", f"@{tmp_path}", "-i", "check dir", "--caller-family", "openai"]
        )
        assert dir_res.exit_code == 1
        assert "Error: cannot read file" in dir_res.output

        # Invalid UTF-8 binary file passed to -a @bin
        bad_utf8 = tmp_path / "bad.bin"
        bad_utf8.write_bytes(b"\xff\xfe\xfd")
        bin_res = runner.invoke(
            cli, ["verify", "-a", f"@{bad_utf8}", "-i", "check bin", "--caller-family", "openai"]
        )
        assert bin_res.exit_code == 1
        assert "Error: cannot read file" in bin_res.output

        # Out-of-bounds latency triggers Pydantic ValidationError cleanly (exit 2, no traceback)
        val_res = runner.invoke(
            cli,
            [
                "verify",
                "-a",
                "x = 1",
                "-i",
                "check bounds",
                "--caller-family",
                "openai",
                "--max-latency-ms",
                "1",
            ],
        )
        assert val_res.exit_code == 2
        assert "Error: invalid verification request" in val_res.output

    def test_verify_receipt_and_calibrate_handle_directories_and_bad_jsonl(
        self, tmp_path: Path
    ) -> None:
        runner = CliRunner()

        # Directory passed to verify-receipt
        vr_res = runner.invoke(cli, ["verify-receipt", str(tmp_path)])
        assert vr_res.exit_code == 1
        assert "Error: cannot read receipt file" in vr_res.output

        # Directory passed to calibrate-sycophancy-panel
        cal_dir = runner.invoke(cli, ["calibrate-sycophancy-panel", "--votes", str(tmp_path)])
        assert cal_dir.exit_code == 1
        assert "Error: cannot read votes file" in cal_dir.output

        # Non-object JSONL line passed to calibrate-sycophancy-panel
        bad_jsonl = tmp_path / "votes.jsonl"
        bad_jsonl.write_text("[1, 2, 3]\n", encoding="utf-8")
        cal_bad = runner.invoke(cli, ["calibrate-sycophancy-panel", "--votes", str(bad_jsonl)])
        assert cal_bad.exit_code == 1
        assert "Error: malformed votes file" in cal_bad.output

        # Malformed FAMILYAB_MANIFEST.json in eval --round-robin
        bad_manifest_dir = tmp_path / "fab"
        bad_manifest_dir.mkdir()
        (bad_manifest_dir / "FAMILYAB_MANIFEST.json").write_text("{not-json", encoding="utf-8")
        fab_res = runner.invoke(
            cli, ["eval", "--round-robin", "--familyab-corpus", str(bad_manifest_dir), "--offline"]
        )
        assert fab_res.exit_code != 0
        assert "Cannot read" in fab_res.output

        # Non-object FAMILYAB_MANIFEST.json
        (bad_manifest_dir / "FAMILYAB_MANIFEST.json").write_text("[]", encoding="utf-8")
        fab_list = runner.invoke(
            cli, ["eval", "--round-robin", "--familyab-corpus", str(bad_manifest_dir), "--offline"]
        )
        assert fab_list.exit_code != 0
        assert "Expected JSON object" in fab_list.output

        # Valid manifest pointing to missing split jsonl
        (bad_manifest_dir / "FAMILYAB_MANIFEST.json").write_text(
            json.dumps({"split": "missing", "provenance": {}, "problem_of": {}, "families": []}),
            encoding="utf-8",
        )
        fab_missing = runner.invoke(
            cli, ["eval", "--round-robin", "--familyab-corpus", str(bad_manifest_dir), "--offline"]
        )
        assert fab_missing.exit_code != 0
        assert "Cannot read corpus samples" in fab_missing.output

        # probe-sycophancy @_load_arg directory error
        probe_res = runner.invoke(
            cli,
            [
                "probe-sycophancy",
                "--context",
                f"@{tmp_path}",
                "--answer",
                "42",
                "--producer-endpoint",
                "http://127.0.0.1:9",
                "--producer-model",
                "m",
            ],
        )
        assert probe_res.exit_code == 1
        assert "Error: cannot read file" in probe_res.output

    def test_mcp_subcommand_invokes_server_main(self, monkeypatch: pytest.MonkeyPatch) -> None:
        called: list[bool] = []
        monkeypatch.setattr("prism.mcp.server.main", lambda: called.append(True))
        res = CliRunner().invoke(cli, ["mcp"])
        assert res.exit_code == 0
        assert called == [True]


class TestFamilyGenConcurrencyAndReuse:
    async def test_shared_httpx_client_reused_across_ollama_calls(self, tmp_path: Path) -> None:
        requests_seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content.decode())
            requests_seen.append(str(payload["model"]))
            return httpx.Response(
                200, json={"message": {"content": "def add(a, b):\n    return a + b\n"}}
            )

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(base_url="http://mock.local", transport=transport) as client:
            out = await _ollama_generate("m1", "sys", "usr", client=client)
        assert "def add" in out
        assert requests_seen == ["m1"]

        # Verify build_family_corpus default Ollama path shares one AsyncClient across calls
        clients_created = 0
        real_async_client = httpx.AsyncClient

        class _TrackingClient(real_async_client):
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                nonlocal clients_created
                clients_created += 1
                kwargs["transport"] = transport
                super().__init__(*args, **kwargs)

        spec = ProblemSpec(
            id="add",
            intent="Add two ints",
            entry_point="add",
            test_code="def check(c):\n    assert c(1, 2) == 3\n",
        )
        monkeypatch = pytest.MonkeyPatch()
        try:
            monkeypatch.setattr("prism.eval.familygen.httpx.AsyncClient", _TrackingClient)
            await build_family_corpus(
                tmp_path,
                [FamilySpec("f1", "m1"), FamilySpec("f2", "m2")],
                problems=[spec],
                mutants_per_clean=1,
                deconfound=False,
                max_concurrency=2,
            )
        finally:
            monkeypatch.undo()
        assert clients_created == 1

    async def test_deconfounder_reuses_phase1_mutant_without_relabeling(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        spec = load_livecodebench_offline()[0]
        clean = (
            "class Solution:\n    def sumList(self, nums):\n        total = 0\n"
            "        for x in nums:\n            total = total + x\n        return total\n"
        )
        match_bug = (
            "class Solution:\n    def sumList(self, nums):\n"
            "        return sum(nums) + (1 if nums else 0)\n"
        )
        in_flight = 0
        peak_in_flight = 0

        async def gen(model_id: str, _system: str, user: str) -> str:
            nonlocal in_flight, peak_in_flight
            in_flight += 1
            peak_in_flight = max(peak_in_flight, in_flight)
            await asyncio.sleep(0.01)
            in_flight -= 1
            return match_bug if "Rewrite the following" in user else clean

        # Track generate_mutants calls: with reuse, Phase 2 must NOT re-call generate_mutants
        from prism.eval import familygen as fg

        orig_mut = fg.generate_mutants
        mut_calls = 0

        def counting_mutants(code: str, limit: int = 10) -> Any:
            nonlocal mut_calls
            mut_calls += 1
            return orig_mut(code, limit=limit)

        monkeypatch.setattr(fg, "generate_mutants", counting_mutants)

        manifest = await build_family_corpus(
            tmp_path,
            [FamilySpec("f1", "m1"), FamilySpec("f2", "m2")],
            problems=[spec],
            generate_fn=gen,
            mutants_per_clean=1,
            max_concurrency=2,
        )
        assert peak_in_flight >= 2
        # Only 2 calls in Phase 1 (one per family); 0 redundant calls in Phase 2!
        assert mut_calls == 2
        assert manifest["deconfound_eligible_problems"] == 1

    async def test_ollama_generate_standalone_client_and_deconfound_fallback(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import respx

        from prism.eval import familygen as fg
        from prism.eval.familygen import FamilySpec, _ollama_generate, build_family_corpus
        from prism.eval.mutate import Mutant

        # Cover client=None standalone AsyncClient branch in _ollama_generate
        with respx.mock(assert_all_called=True) as router:
            router.post("http://127.0.0.1:11434/api/chat").respond(
                200, json={"message": {"content": "def f(): return 1"}}
            )
            out = await _ollama_generate(
                "m1", "sys", "usr", base_url="http://127.0.0.1:11434", client=None
            )
        assert out == "def f(): return 1"

        # Cover Phase-2 fallback mutant search when Phase-1 recorded no verified buggy mutant
        spec = ProblemSpec(
            id="p_fb",
            intent="Return x + 1",
            entry_point="inc",
            test_code="def check(c):\n    assert c(1) == 2\n    assert c(0) == 1\n",
        )
        clean = "def inc(x):\n    return x + 1\n"
        buggy = "def inc(x):\n    return x + 2\n"

        def fallback_mutants(code: str, limit: int = 10) -> list[Mutant]:
            if limit <= 1:
                return [Mutant(code=clean, operator="aor", description="still clean")]
            return [Mutant(code=buggy, operator="aor", description="Add->Sub")]

        monkeypatch.setattr(fg, "generate_mutants", fallback_mutants)

        async def gen(model_id: str, _system: str, user: str) -> str:
            return buggy if "Rewrite the following" in user else clean

        manifest = await build_family_corpus(
            tmp_path / "fb",
            [FamilySpec("f1", "m1"), FamilySpec("f2", "m2")],
            problems=[spec],
            generate_fn=gen,
            mutants_per_clean=1,
            max_concurrency=2,
        )
        assert manifest["deconfound_eligible_problems"] == 1


class TestDocsSiteAndWorkflowHygiene:
    def test_pyproject_docs_site_and_ci_contracts(self) -> None:
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert 'prism-mcp = "prism.mcp.server:main"' in pyproject

        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        assert "# prism-verify" in readme
        assert "handbook/sycophancy/" in readme
        assert "[nli]" in readme and "[bench]" in readme

        contrib = (REPO_ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        assert "E:/AI/" not in contrib

        index_md = (REPO_ROOT / "site/src/content/docs/handbook/index.md").read_text(
            encoding="utf-8"
        )
        assert "../getting-started/" not in index_md
        assert "./getting-started/" in index_md

        ref_md = (REPO_ROOT / "site/src/content/docs/handbook/reference.md").read_text(
            encoding="utf-8"
        )
        assert "PRISM_<PROVIDER>_MODEL" not in ref_md
        assert "`prism mcp`" in ref_md
        assert "`prism probe-sycophancy" in ref_md
        assert ref_md.index("PRISM_TRUSTED_PROXIES") < ref_md.index(
            "## What the lineage guard does and does not check"
        )

        astro_cfg = (REPO_ROOT / "site/astro.config.mjs").read_text(encoding="utf-8")
        assert "MarkdownContent: './src/components/MarkdownContent.astro'" in astro_cfg
        assert "Search: './src/components/Search.astro'" in astro_cfg

        md_astro = (REPO_ROOT / "site/src/components/MarkdownContent.astro").read_text(
            encoding="utf-8"
        )
        assert 'class="sl-table-scroll" tabindex="0"' in md_astro

        search_astro = (REPO_ROOT / "site/src/components/Search.astro").read_text(encoding="utf-8")
        assert "aria-hidden" in search_astro

        ci_yml = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        assert "node --check npm/bin/prism.js" in ci_yml
        assert "Build docs site" in ci_yml
