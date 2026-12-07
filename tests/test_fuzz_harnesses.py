"""Cross-platform tests for the Atheris fuzz harnesses in ``fuzz/``.

Atheris ships Linux wheels only, so these tests never require Atheris to be
installed. Every harness keeps its pure-Python property checker in ``check_*``,
which this suite exercises on every platform in CI against:

* ``TestCorpus`` — every committed seed corpus file plus a deterministic stream
  of pseudo-random inputs;
* ``TestHarnessesHaveTeeth`` — targeted sabotage checks proving each harness
  actually fails when the invariant it guards is broken;
* ``TestFixedFindings`` — regression tests for real edge-case bugs uncovered
  while hardening the fuzz surfaces (NaN confidence coercion, deeply nested
  JSON recursion, malformed webhook URLs / ports / IPs);
* ``TestPlumbing`` — Atheris import guard, deterministic ``Provider``, and
  executable harness contracts.
"""

from __future__ import annotations

import importlib
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FUZZ_DIR = ROOT / "fuzz"
CORPUS = FUZZ_DIR / "corpus"

if not CORPUS.is_dir():  # an sdist ships tests/ without fuzz/
    pytest.skip("fuzz/ is not part of this distribution", allow_module_level=True)

if str(FUZZ_DIR) not in sys.path:
    sys.path.insert(0, str(FUZZ_DIR))

TARGETS = {
    "stripping": ("fuzz_stripping", "check_stripping"),
    "security": ("fuzz_security", "check_security"),
    "citations_and_lenses": ("fuzz_citations_and_lenses", "check_citations_and_lenses"),
    "webhook_and_signing": ("fuzz_webhook_and_signing", "check_webhook_and_signing"),
}


def load(target: str):
    module_name, check_name = TARGETS[target]
    module = importlib.import_module(module_name)
    return module, getattr(module, check_name)


def corpus_files(target: str) -> list[Path]:
    return sorted(p for p in (CORPUS / target).iterdir() if p.is_file())


CORPUS_PARAMS = [
    pytest.param(target, path, id=f"{target}/{path.name}")
    for target in TARGETS
    for path in corpus_files(target)
]


def random_inputs(seed: int, count: int, max_len: int = 128):
    rng = random.Random(seed)
    for _ in range(count):
        yield bytes(rng.randrange(256) for _ in range(rng.randrange(1, max_len)))


class TestCorpus:
    @pytest.mark.parametrize("target", TARGETS)
    def test_every_target_has_seed_corpus(self, target: str) -> None:
        assert len(corpus_files(target)) >= 5

    @pytest.mark.parametrize(("target", "path"), CORPUS_PARAMS)
    def test_seed_passes_every_property(self, target: str, path: Path) -> None:
        _, check = load(target)
        check(path.read_bytes())

    @pytest.mark.parametrize("target", TARGETS)
    def test_random_inputs_pass_every_property(self, target: str) -> None:
        _, check = load(target)
        for data in random_inputs(seed=20261207, count=300):
            check(data)


class TestHarnessesHaveTeeth:
    """Sabotage each guarded surface to prove the fuzz properties actually bite."""

    def test_stripping_catches_leaked_thinking_tag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mod, check = load("stripping")
        orig = mod.strip_reasoning

        def leaky(content: str, *, verify: bool = True):
            return orig(content, verify=False)

        monkeypatch.setattr(mod, "strip_reasoning", leaky)
        with pytest.raises(AssertionError, match="Lock 2 leak"):
            check(b"\x00<thinking>unclosed leak")

    def test_security_catches_unsuspicious_bidi(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mod, check = load("security")
        orig = mod.desmuggle

        def blind(text: str):
            rep = orig(text)
            return type(rep)(normalized=rep.normalized, removed=rep.removed, suspicious=False)

        monkeypatch.setattr(mod, "desmuggle", blind)
        with pytest.raises(AssertionError, match="hard smuggling signal"):
            check((CORPUS / "security" / "03_trojan_bidi.seed").read_bytes())

    def test_webhook_catches_leaked_loopback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mod, check = load("webhook_and_signing")
        monkeypatch.setattr(mod, "assert_safe_url", lambda _url, resolver=None: ["127.0.0.1"])
        with pytest.raises(AssertionError, match="blocked IP leaked"):
            check(b"\x00\x01\x13https://example.com\x01\x02")


class TestFixedFindings:
    """Regression tests for real edge-case bugs uncovered while building the fuzz harnesses."""

    def test_lens_response_rejects_nan_and_inf_confidence(self) -> None:
        from prism.lenses.base import parse_lens_response

        for raw_val in ('"nan"', '"NaN"', '"inf"', '"-inf"', "NaN", "Infinity"):
            res = parse_lens_response(
                f'{{"outcome": "pass", "confidence": {raw_val}, "findings": []}}',
                lens="contract",
                model_family="openai",
                model_id="m",
            )
            assert res.confidence == 0.5, (
                f"expected 0.5 fallback for {raw_val}, got {res.confidence}"
            )

    def test_citation_groundedness_rejects_nan_and_bool_confidence(self) -> None:
        from prism.core.citations import parse_citation_groundedness

        for raw_val in ('"nan"', '"inf"', "NaN", "true"):
            outcome, _span, conf = parse_citation_groundedness(
                f'{{"outcome": "supported", "confidence": {raw_val}}}'
            )
            assert outcome == "supported"
            assert conf == 0.0, f"expected 0.0 fallback for {raw_val}, got {conf}"

    def test_deep_json_degrades_gracefully_without_recursion_error(self) -> None:
        from prism.core.citations import parse_citation_groundedness
        from prism.lenses.base import parse_lens_response

        deep = "[" * 1500 + "]" * 1500
        lens_res = parse_lens_response(deep, lens="contract", model_family="openai", model_id="m")
        assert lens_res.errored is True
        assert lens_res.confidence == 0.0

        outcome, span, conf = parse_citation_groundedness(deep)
        assert (outcome, span, conf) == ("not_addressed", None, 0.0)

    def test_webhook_malformed_port_ipv6_and_resolver_ip_raise_webhook_error(self) -> None:
        from prism.http.webhook import WebhookError, assert_safe_url

        with pytest.raises(WebhookError, match="malformed"):
            assert_safe_url("https://example.com:99999/hook", resolver=lambda _h, _p: ["1.1.1.1"])
        with pytest.raises(WebhookError, match="malformed"):
            assert_safe_url("https://[invalid]/hook", resolver=lambda _h, _p: ["1.1.1.1"])
        with pytest.raises(WebhookError, match="invalid address"):
            assert_safe_url("https://example.com/hook", resolver=lambda _h, _p: ["not-an-ip"])


class TestPlumbing:
    def test_provider_handles_empty_bytes_gracefully(self) -> None:
        import fuzz_common

        p = fuzz_common.Provider(b"")
        assert p.remaining() == 0
        assert p.bytes(10) == b""
        assert p.int_in_range(5, 10) == 5
        assert p.bool() is False
        assert p.pick(("a", "b")) == "a"
        assert p.text(20) == ""
        assert p.rest_text() == ""

    def test_main_returns_exit_2_without_atheris(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        import fuzz_common

        monkeypatch.setattr(fuzz_common, "atheris", None)
        assert fuzz_common.main(lambda _d: None) == 2
        assert "atheris is not installed" in capsys.readouterr().err

    def test_atheris_detection_markers_present(self) -> None:
        common_src = (FUZZ_DIR / "fuzz_common.py").read_text(encoding="utf-8")
        assert "import atheris" in common_src
        assert "atheris.Setup(" in common_src
        assert "atheris.Fuzz()" in common_src
