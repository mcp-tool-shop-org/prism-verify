#!/usr/bin/env python3
"""Atheris harness: citation parsing, numeric/unit floor, lens coercion & submodularity.

Targets:
* ``prism.core.citations.parse_citations``
* ``prism.core.citations.numeric_mismatch`` and ``numeric_unit_mismatch``
* ``prism.core.citations.parse_citation_groundedness``
* ``prism.lenses.base.parse_lens_response``
* ``prism.core.submodularity.compute_pairwise_rho``

Properties:
* ``parse_lens_response`` and ``parse_citation_groundedness`` NEVER raise,
  always emit finite confidence in ``[0.0, 1.0]``, and clamp/fallback safely
  even on ``NaN``, ``Infinity``, booleans, or deeply nested JSON;
* ``numeric_mismatch`` and ``numeric_unit_mismatch`` never raise, preserve the
  ``(flagged, detail)`` empty/non-empty contract, and never flag a text against
  itself on percentages;
* ``parse_citations`` either returns valid ``Citation`` objects or raises
  ``(json.JSONDecodeError, ValueError, ValidationError, RecursionError)``;
* ``compute_pairwise_rho`` returns all pairwise rhos in ``[0.0, 1.0]``.

Run::

    python fuzz/fuzz_citations_and_lenses.py -atheris_runs=100000 fuzz/corpus/citations_and_lenses
"""

from __future__ import annotations

import json
import math
import sys

from fuzz_common import Provider, instrument, main

with instrument(__name__ == "__main__"):
    from pydantic import ValidationError

    from prism.core.citations import (
        numeric_mismatch,
        numeric_unit_mismatch,
        parse_citation_groundedness,
        parse_citations,
    )
    from prism.core.submodularity import compute_pairwise_rho
    from prism.core.types import Finding, LensOutcome, LensResult
    from prism.lenses.base import parse_lens_response

_PARSE_ALLOWED = (json.JSONDecodeError, ValueError, ValidationError, RecursionError)
_VALID_GROUNDEDNESS = {"supported", "contradicted", "not_addressed"}
_UNITS = ("mas", "uas", "µas", "km", "mm", "nm", "GHz", "MHz", "GeV", "MeV", "%", "sigma")
_COMP = ("exceeded", "greater than", "less than", "below", "above", "equals")


def check_citations_and_lenses(data: bytes) -> None:
    p = Provider(data)
    mode = p.int_in_range(0, 4)

    if mode == 0:
        raw = p.rest_text()
        res1 = parse_lens_response(raw, lens="fuzz", model_family="openai", model_id="m")
        res2 = parse_lens_response(raw, lens="fuzz", model_family="openai", model_id="m")
        assert res1 == res2, "parse_lens_response is not deterministic"
        assert res1.outcome in (LensOutcome.PASS, LensOutcome.FAIL, LensOutcome.UNCERTAIN)
        assert math.isfinite(res1.confidence), f"non-finite lens confidence: {res1.confidence!r}"
        assert 0.0 <= res1.confidence <= 1.0
        assert res1.sees_reasoning is False
        return

    if mode == 1:
        raw = p.rest_text()
        outcome, span, conf = parse_citation_groundedness(raw)
        assert outcome in _VALID_GROUNDEDNESS
        assert span is None or (isinstance(span, str) and bool(span.strip()))
        assert math.isfinite(conf), f"non-finite groundedness confidence: {conf!r}"
        assert 0.0 <= conf <= 1.0
        return

    if mode == 2:
        raw = p.rest_text()
        try:
            cits = parse_citations(raw)
        except _PARSE_ALLOWED:
            return
        assert isinstance(cits, list)
        return

    if mode == 3:
        if p.bool():
            claim = p.text(80)
            source = p.rest_text()
        else:
            u1, u2 = p.pick(_UNITS), p.pick(_UNITS)
            n1 = p.int_in_range(0, 200)
            n2 = p.int_in_range(0, 200)
            cmp_word = p.pick(_COMP)
            claim = f"observed signal {n1} {u1} {cmp_word} expected signal {n2} {u2} ({n1}%)"
            source = f"observed signal {n2} {u2}; expected signal {n1} {u1} ({n2}%)"
        flagged_p, detail_p = numeric_mismatch(claim, source)
        assert isinstance(flagged_p, bool) and isinstance(detail_p, str)
        assert flagged_p == bool(detail_p)
        self_flag, self_detail = numeric_mismatch(claim, claim)
        assert not self_flag and self_detail == "", f"self-contradiction on {claim!r}"

        flagged_u, detail_u = numeric_unit_mismatch(claim, source)
        assert isinstance(flagged_u, bool) and isinstance(detail_u, str)
        assert flagged_u == bool(detail_u)
        return

    # mode == 4: submodularity pairwise Jaccard invariants
    n_lenses = p.int_in_range(0, 4)
    results: list[LensResult] = []
    for idx in range(n_lenses):
        findings = [
            Finding(
                file=p.pick((None, "a.py", "b.py")),
                line=p.pick((None, 1, 10, 42)),
                category=p.pick(("bug", "security", "style")),
                evidence="ev",
                severity=p.pick(("critical", "major", "minor")),
            )
            for _ in range(p.int_in_range(0, 4))
        ]
        results.append(
            LensResult(
                lens=f"L{idx}",
                model_family="openai",
                model_id="m",
                outcome=LensOutcome.FAIL if findings else LensOutcome.PASS,
                findings=findings,
                confidence=0.8,
                sees_reasoning=False,
            )
        )
    sub = compute_pairwise_rho(results)
    for pair, rho in sub.pairwise_rho.items():
        assert math.isfinite(rho) and 0.0 <= rho <= 1.0, f"bad rho for {pair}: {rho!r}"
    assert sub.passed == (len(sub.collapsed_pairs) == 0)


def TestOneInput(data: bytes) -> None:  # noqa: N802
    check_citations_and_lenses(data)


if __name__ == "__main__":
    sys.exit(main(TestOneInput))
