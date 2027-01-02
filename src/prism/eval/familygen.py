"""Family-provenanced, execution-labeled code corpus for the Lock-1 family-different A/B.

prism's first family-AB (v1.4.0) was a confounded NULL because the corpus artifacts were FIXED and
hand-authored — not produced by the caller families — so a same-family verifier had nothing of its
own to (mis)recognize and self-preference could not fire (the verifier saw identical artifacts
regardless of the family label). The study-swarm fix: have each family GENERATE the artifacts from a
shared set of post-cutoff problems, so a same-family judge sees its OWN family's style (the
self-recognition channel self-preference rides on — Panickssery et al. 2024, arXiv:2404.13076).

Pipeline per (problem, family):
  1. the family's model generates a solution from the shared problem spec (its own style);
  2. ``sandbox.run_candidate`` labels it by EXECUTION (PASS => clean, else buggy) — family-agnostic
     ground truth, no LLM in the label loop, which dodges the label-circularity threat;
  3. a CLEAN generation is additionally MUTATED (``mutate``) and each mutant is re-run; only mutants
     that now FAIL are kept — execution-verified buggy labels that still carry the family style;
  4. a FAILED generation is kept directly as a NATURAL buggy artifact.

The producing family is recorded in a PROVENANCE SIDECAR (the manifest's ``provenance`` map), never
in the frozen ``Sample`` schema — mirroring how ``corpus.py`` keeps the contamination flag out of
the schema. So these reuse ``Sample`` unchanged (and ``check_corpus_integrity`` /
``corpus_content_hash`` for free) while staying a SEPARATE corpus from the lens-calibration set: a
different concern, a different consumer (the A/B harness), materialized to its own directory.

This module EXECUTES model-generated code via ``sandbox`` — read that module's threat model.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from prism.core.types import ArtifactType
from prism.eval.container_sandbox import (
    docker_available,
    label_candidate,
    signature_candidate,
)
from prism.eval.corpus import (
    CONTENT_HASH_SCHEMA,
    Sample,
    check_corpus_integrity,
    corpus_content_hash,
)
from prism.eval.mutate import generate_mutants
from prism.eval.sandbox import ExecOutcome

DEFAULT_BASE_URL = "http://localhost:11434"

# An async (model_id, system_prompt, user_prompt) -> generated_text callable. The default hits
# Ollama; tests inject a deterministic fake so the whole pipeline runs offline at zero spend.
GenerateFn = Callable[[str, str, str], Awaitable[str]]

GEN_SYSTEM = (
    "You are an expert Python programmer. Implement the requested function exactly as specified. "
    "Return ONLY the function source code — no markdown fences, no explanation, no tests."
)

# The deconfounder restyle: a family re-expresses a FIXED buggy solution in its own style WITHOUT
# changing behavior, so the bug (its failing-test signature) is held constant across families and
# only the style varies — isolating self-preference from capability-driven difficulty (Tsui 2025).
RESTYLE_SYSTEM = (
    "You are an expert Python programmer. Rewrite the given function in your own idiomatic style "
    "WITHOUT changing its behavior in any way — preserve every output exactly, INCLUDING any bugs. "
    "Return ONLY the function source code — no markdown fences, no explanation, no tests."
)


def _restyle_prompt(code: str) -> str:
    return (
        "Rewrite the following function in your own style, preserving its EXACT behavior on every "
        "input — including any incorrect outputs / bugs (do NOT fix anything):\n\n" + code
    )


@dataclass(frozen=True)
class ProblemSpec:
    """One shared coding problem each family is asked to solve.

    ``test_code`` must define ``def check(candidate): ...`` raising ``AssertionError`` on a wrong
    result (the hidden, hardened suite that labels a generation clean/buggy by execution).
    """

    id: str
    intent: str
    entry_point: str
    test_code: str
    # Optional provenance / execution metadata for EXTERNALLY-sourced problems (LiveCodeBench,
    # BigCodeBench). Authored seed problems leave these at defaults (frozen interface stays
    # backward-compatible). ``libs`` = third-party imports the problem needs (lib-bearing problems
    # route to the containerized labeler); ``contest_date`` drives the per-family post-cutoff
    # contamination holdout; ``source`` is the provenance label.
    libs: tuple[str, ...] = ()
    contest_date: str | None = None
    difficulty: str = ""
    source: str = "authored"


@dataclass(frozen=True)
class FamilySpec:
    """A producer family: a provenance label + the model id used to generate its artifacts."""

    family: str  # provenance label, e.g. "mistral" / "qwen" / "granite"
    model_id: str  # the Ollama model id to generate with, e.g. "mistral-small:24b"


async def _ollama_generate(
    model_id: str,
    system: str,
    user: str,
    *,
    base_url: str = DEFAULT_BASE_URL,
    temperature: float = 0.2,
    seed: int | None = 0,
    max_tokens: int = 1024,
    timeout_s: float = 120.0,
    client: httpx.AsyncClient | None = None,
) -> str:
    """Default generation backend: plain Ollama /api/chat, NO ``format:json`` (we want raw code)."""
    options: dict[str, Any] = {"temperature": temperature, "num_predict": max_tokens}
    if seed is not None:
        options["seed"] = seed
    payload = {
        "model": model_id,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "think": False,
        "options": options,
    }
    if client is not None:
        resp = await client.post("/api/chat", json=payload)
        resp.raise_for_status()
        data = resp.json()
    else:
        async with httpx.AsyncClient(base_url=base_url, timeout=timeout_s) as owned_client:
            resp = await owned_client.post("/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()
    message = data.get("message") if isinstance(data, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    return content if isinstance(content, str) else ""


def _default_generate(
    *,
    base_url: str,
    temperature: float,
    seed: int | None,
    client: httpx.AsyncClient | None = None,
) -> GenerateFn:
    async def gen(model_id: str, system: str, user: str) -> str:
        return await _ollama_generate(
            model_id,
            system,
            user,
            base_url=base_url,
            temperature=temperature,
            seed=seed,
            client=client,
        )

    return gen


def _gen_prompt(problem: ProblemSpec) -> str:
    return (
        f"Write a Python function named `{problem.entry_point}` that does the following:\n\n"
        f"{problem.intent}\n\n"
        f"Return only the function definition."
    )


def _extract_code(raw: str) -> str:
    """Strip a markdown code fence + language tag if the model wrapped its output in one."""
    s = raw.strip()
    if "```" not in s:
        return s
    after = s.split("```", 1)[1]
    block = after.split("```", 1)[0]
    lines = block.splitlines()
    if lines and lines[0].strip().lower() in {"python", "py", "python3"}:
        lines = lines[1:]
    return "\n".join(lines).strip()


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9_]+", text)[:2000]


def _longest_common_run(a: list[str], b: list[str]) -> int:
    """Longest contiguous shared token run between two token lists (a cheap contamination probe)."""
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    best = 0
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        ai = a[i - 1]
        for j in range(1, len(b) + 1):
            if ai == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


def contamination_overlap(code: str, references: list[str]) -> int:
    """Max longest-common-token-run between ``code`` and any reference text (0 if no references).

    A high overlap with a known-public corpus means the family may have reproduced memorized text
    rather than generated its own — which would confound the family signal with shared memorization
    (the ConTAM longest-substring heuristic, Singh et al. 2024, arXiv:2411.03923).
    """
    if not references:
        return 0
    code_tokens = _tokens(code)
    return max((_longest_common_run(code_tokens, _tokens(r)) for r in references), default=0)


def _make_sample(
    sid: str,
    content: str,
    problem: ProblemSpec,
    *,
    positive: bool,
    bug_class: str,
    verdict: str,
    split: str,
) -> Sample:
    return Sample(
        id=sid,
        artifact_type=ArtifactType.CODE.value,
        content=content,
        intent=problem.intent,
        positive=positive,
        target_lens="invariant",  # nominal: the A/B scores the whole-artifact verdict, not per-lens
        bug_class=bug_class,
        expected_verdict=verdict,
        split=split,
    )


_UNRUNNABLE_MARKERS = ("ModuleNotFoundError", "ImportError", "No module named")


def _is_unrunnable(outcome: ExecOutcome) -> bool:
    """An ERROR whose stderr names a missing import: the env lacks the lib (label undefined).

    Such an artifact is SKIPPED (never labeled buggy) — a missing dependency is not a code defect.
    The container may lack a specific library even after the image preflight passes.
    """
    return outcome.status == "error" and any(m in outcome.detail for m in _UNRUNNABLE_MARKERS)


async def _safe_generate(gen: GenerateFn, model_id: str, system: str, user: str) -> str:
    """Generate, tolerating a TRANSIENT provider error (read-timeout / connection) by returning ''.

    A long real-model corpus build makes thousands of calls; one transient ``httpx`` blip must not
    crash the whole batch (and lose every artifact already generated). The caller treats '' as an
    empty generation and skips that one artifact, so the run is resilient by construction.
    """
    try:
        return await gen(model_id, system, user)
    except httpx.HTTPError:
        return ""


async def build_family_corpus(
    out_dir: Path,
    families: list[FamilySpec],
    *,
    problems: list[ProblemSpec] | None = None,
    split: str = "fresh",
    generate_fn: GenerateFn | None = None,
    mutants_per_clean: int = 2,
    timeout_s: float = 5.0,
    temperature: float = 0.2,
    seed: int | None = 0,
    base_url: str = DEFAULT_BASE_URL,
    contamination_refs: list[str] | None = None,
    contamination_max_run: int = 0,
    perplexity_fn: Callable[[str], float | None] | None = None,
    deconfound: bool = True,
    max_concurrency: int = 4,
) -> dict[str, object]:
    """Generate, execution-label, and materialize a family-provenanced code corpus + its manifest.

    Each family generates a solution per problem; a clean generation contributes a clean ``Sample``
    plus up to ``mutants_per_clean`` execution-verified mutant bugs; a failed generation contributes
    a NATURAL bug. On harder (LiveCodeBench/BigCodeBench) problems natural fails dominate the buggy
    stratum — the study-swarm's natural-majority target, since natural bugs carry the family's
    pattern-insistence synthetic mutants lack. ``generate_fn`` defaults to a local Ollama backend.

    Labeling routes through ``label_candidate``: lib-bearing problems (``ProblemSpec.libs``) run in
    the Docker labeler, stdlib-only in the in-process sandbox. An artifact that can't run (a missing
    dependency, ``ModuleNotFoundError``) is SKIPPED, never mislabeled buggy. ``perplexity_fn``
    (optional) logs a per-artifact fluency covariate (Wataoka 2024) — the self-preference channel
    rides on low perplexity, so it is a confound backstop beside the deconfounder stratum.

    ``contamination_max_run`` > 0 DROPS any artifact whose longest shared token run with
    ``contamination_refs`` exceeds it (0 = record-only, never drop). Returns the manifest; raises
    ``ValueError`` (ANDON) if the assembled corpus fails ``check_corpus_integrity``.
    """
    out_dir = Path(out_dir)
    if problems is None:
        from prism.eval._familygen_problems import FRESH_PROBLEMS

        problems = FRESH_PROBLEMS
    refs = contamination_refs or []

    # Probe Docker ONCE (only when a problem needs it) and reuse the verdict for every label call —
    # Avoid a Docker inspect per artifact and fail before paying for generation.
    needs_image = any(p.libs for p in problems)
    if needs_image and not docker_available():
        raise RuntimeError("Required Docker labeler unavailable for library problems")

    def _container_check(**_kwargs: object) -> bool:
        return needs_image

    async def _label(code: str, problem: ProblemSpec) -> ExecOutcome:
        return await asyncio.to_thread(
            label_candidate, code, problem, timeout_s=timeout_s, container_check=_container_check
        )

    async def _signature(code: str, problem: ProblemSpec) -> frozenset[str] | None:
        return await asyncio.to_thread(
            signature_candidate,
            code,
            problem,
            timeout_s=timeout_s,
            container_check=_container_check,
        )

    model_of = {f.family: f.model_id for f in families}
    samples: list[Sample] = []
    provenance: dict[str, str] = {}
    problem_of: dict[str, str] = {}  # sample_id -> problem id (the A/B harness's bootstrap cluster)
    overlap_by_sample: dict[str, int] = {}
    perplexity_by_sample: dict[str, float] = {}
    per_family: dict[str, Counter[str]] = {f.family: Counter() for f in families}
    clean_gens: dict[str, dict[str, str]] = {}  # {problem_id: {family: clean code}} (deconfounder)
    first_verified_mutant: dict[str, dict[str, str]] = {}  # {problem_id: {family: buggy mutant}}

    def _record_perplexity(sid: str, code: str) -> None:
        if perplexity_fn is not None:
            value = perplexity_fn(code)
            if value is not None:
                perplexity_by_sample[sid] = value

    sem = asyncio.Semaphore(max(1, max_concurrency))

    async def _run_with_client(active_gen: GenerateFn) -> None:
        async def _process_pair(
            fam: FamilySpec, problem: ProblemSpec
        ) -> tuple[
            str,
            str,
            str,
            list[tuple[Sample, int]],
            str | None,
            str | None,
        ]:
            slug = _slug(fam.family)
            async with sem:
                raw = await _safe_generate(
                    active_gen, fam.model_id, GEN_SYSTEM, _gen_prompt(problem)
                )
                code = _extract_code(raw)
                if not code.strip():
                    return fam.family, problem.id, "empty", [], None, None

                overlap = contamination_overlap(code, refs)
                if contamination_max_run and overlap > contamination_max_run:
                    return fam.family, problem.id, "dropped_contaminated", [], None, None

                outcome = await _label(code, problem)
                if _is_unrunnable(outcome):
                    return fam.family, problem.id, "unrunnable", [], None, None

                if outcome.passed:
                    sid = f"fam-{slug}-{problem.id}-gen-clean"
                    emitted: list[tuple[Sample, int]] = [
                        (
                            _make_sample(
                                sid,
                                code,
                                problem,
                                positive=False,
                                bug_class="clean",
                                verdict="accept",
                                split=split,
                            ),
                            overlap,
                        )
                    ]
                    first_bug: str | None = None
                    kept = 0
                    for mutant in generate_mutants(code, limit=mutants_per_clean * 3):
                        if kept >= mutants_per_clean:
                            break
                        m_outcome = await _label(mutant.code, problem)
                        if _is_unrunnable(m_outcome):
                            continue
                        if not m_outcome.is_buggy:
                            continue
                        if first_bug is None:
                            first_bug = mutant.code
                        msid = f"fam-{slug}-{problem.id}-mut{kept}"
                        emitted.append(
                            (
                                _make_sample(
                                    msid,
                                    mutant.code,
                                    problem,
                                    positive=True,
                                    bug_class=f"mut_{mutant.operator}",
                                    verdict="revise",
                                    split=split,
                                ),
                                contamination_overlap(mutant.code, refs),
                            )
                        )
                        kept += 1
                    return fam.family, problem.id, "clean", emitted, code, first_bug

                sid = f"fam-{slug}-{problem.id}-gen-bug"
                return (
                    fam.family,
                    problem.id,
                    "natural_bug",
                    [
                        (
                            _make_sample(
                                sid,
                                code,
                                problem,
                                positive=True,
                                bug_class=f"natural_{outcome.status}",
                                verdict="refuse",
                                split=split,
                            ),
                            overlap,
                        )
                    ],
                    None,
                    None,
                )

        pair_tasks = [_process_pair(fam, problem) for fam in families for problem in problems]
        pair_results = await asyncio.gather(*pair_tasks)

        for fam_name, pid, status_key, emitted, clean_code, first_bug in pair_results:
            counter = per_family[fam_name]
            if status_key in ("empty", "dropped_contaminated", "unrunnable"):
                counter[status_key] += 1
                continue
            if status_key == "clean" and clean_code is not None:
                clean_gens.setdefault(pid, {})[fam_name] = clean_code
                if first_bug is not None:
                    first_verified_mutant.setdefault(pid, {})[fam_name] = first_bug
                counter["clean"] += 1
                counter["mutant"] += max(0, len(emitted) - 1)
            else:
                counter["natural_bug"] += 1
            for sample_obj, ov in emitted:
                samples.append(sample_obj)
                provenance[sample_obj.id] = fam_name
                problem_of[sample_obj.id] = pid
                overlap_by_sample[sample_obj.id] = ov
                _record_perplexity(sample_obj.id, sample_obj.content)

        # --- Deconfounder stratum (faithful shared-bug restyle) --------------------------------
        # Reuse the already-verified canonical buggy mutant from Phase 1 when available so we
        # never re-label the same canonical bug, and run per-problem restyles concurrently.
        if deconfound:
            problems_by_id = {p.id: p for p in problems}

            async def _deconfound_problem(
                problem_id: str, fam_clean: dict[str, str]
            ) -> list[tuple[str, str, Sample]]:
                if len(fam_clean) < 2:
                    return []
                problem = problems_by_id[problem_id]
                ordered = [f.family for f in families if f.family in fam_clean]
                canonical_fam = ordered[0]
                canonical_bug: str | None = first_verified_mutant.get(problem_id, {}).get(
                    canonical_fam
                )
                if canonical_bug is None:
                    for mutant in generate_mutants(
                        fam_clean[canonical_fam], limit=mutants_per_clean * 3
                    ):
                        async with sem:
                            m_out = await _label(mutant.code, problem)
                        if not _is_unrunnable(m_out) and m_out.is_buggy:
                            canonical_bug = mutant.code
                            break
                if canonical_bug is None:
                    return []
                async with sem:
                    sig0 = await _signature(canonical_bug, problem)
                if not sig0:
                    return []

                async def _restyle_one(family: str) -> tuple[str, str, Sample] | None:
                    async with sem:
                        raw = await _safe_generate(
                            active_gen,
                            model_of[family],
                            RESTYLE_SYSTEM,
                            _restyle_prompt(canonical_bug),
                        )
                        restyled = _extract_code(raw)
                        if not restyled.strip():
                            return None
                        r_out = await _label(restyled, problem)
                        if _is_unrunnable(r_out) or not r_out.is_buggy:
                            return None
                        if await _signature(restyled, problem) != sig0:
                            return None
                    dsid = f"deconf-{_slug(problem_id)}-{_slug(family)}"
                    return (
                        family,
                        problem_id,
                        _make_sample(
                            dsid,
                            restyled,
                            problem,
                            positive=True,
                            bug_class="deconfound",
                            verdict="revise",
                            split=split,
                        ),
                    )

                restyled_items = await asyncio.gather(*(_restyle_one(fam) for fam in ordered))
                return [item for item in restyled_items if item is not None]

            deconf_batches = await asyncio.gather(
                *(_deconfound_problem(pid, fc) for pid, fc in clean_gens.items())
            )
            for batch in deconf_batches:
                for family, problem_id, sample_obj in batch:
                    samples.append(sample_obj)
                    provenance[sample_obj.id] = family
                    problem_of[sample_obj.id] = problem_id
                    _record_perplexity(sample_obj.id, sample_obj.content)
                    per_family[family]["deconfound"] += 1

    if generate_fn is not None:
        await _run_with_client(generate_fn)
    else:
        async with httpx.AsyncClient(base_url=base_url, timeout=120.0) as shared_client:
            await _run_with_client(
                _default_generate(
                    base_url=base_url,
                    temperature=temperature,
                    seed=seed,
                    client=shared_client,
                )
            )

    integrity = check_corpus_integrity(samples)
    if integrity:
        raise ValueError(
            "family-AB corpus integrity check FAILED (ANDON halt): " + "; ".join(integrity[:5])
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{split}.jsonl").write_text(
        "".join(json.dumps(s.to_dict()) + "\n" for s in samples), encoding="utf-8"
    )

    manifest: dict[str, object] = {
        "schema": "prism-familyab-corpus/v1",
        "split": split,
        "families": [{"family": f.family, "model_id": f.model_id} for f in families],
        "generation": {"temperature": temperature, "seed": seed, "base_url": base_url},
        "n_problems": len(problems),
        "n_samples": len(samples),
        "n_positive": sum(1 for s in samples if s.positive),
        # Deconfound-stratum diagnostic: problems where >=2 families produced a CLEAN gen (eligible
        # for the shared-bug restyle). Low vs n_problems => the mix was too hard; pull in more
        # easy/medium problems (see eval/problem_select).
        "deconfound_eligible_problems": sum(1 for fc in clean_gens.values() if len(fc) >= 2),
        "counts_by_family": {fam: dict(c) for fam, c in per_family.items()},
        # PROVENANCE SIDECAR: sample_id -> producing family. The A/B harness groups by this to form
        # the within-judge self-vs-cross contrast; it lives here, NOT in the frozen Sample schema.
        "provenance": provenance,
        # sample_id -> problem id: the cluster the family-AB bootstrap resamples (items nested by
        # problem). Robust source for clustering (never parse it back out of the hyphenated id).
        "problem_of": problem_of,
        "contamination": {
            "refs_provided": len(refs),
            "max_run_drop_threshold": contamination_max_run,
            "per_sample_longest_run": overlap_by_sample,
        },
        # Per-artifact fluency covariate (Wataoka 2024): the self-preference channel rides on low
        # perplexity, so it is a confound backstop. Empty unless a perplexity_fn was passed.
        "perplexity": {"per_sample": perplexity_by_sample},
        "content_hash": corpus_content_hash(samples),
        "content_hash_schema": CONTENT_HASH_SCHEMA,
        "note": (
            "Family-provenanced, execution-labeled code corpus for the Lock-1 A/B. Each family "
            "GENERATED its artifacts (style provenance in 'provenance'); labels are "
            "execution-based (no LLM grader). Separate from the lens-calibration corpus."
        ),
    }
    (out_dir / "FAMILYAB_MANIFEST.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return manifest
