"""Tests for the LiveCodeBench loader (the contamination-dated family-AB source).

Covers the two footguns directly: the base64->zlib->pickle->json private-test decode chain, and the
multi-arg newline-separated functional input parsing (unit-tested on ``build_cases``, escaping
explicit). The check-synthesis is validated END-TO-END through the real sandbox.
"""

from __future__ import annotations

import base64
import json
import pickle
import sys
import zlib
from types import SimpleNamespace

import pytest

from prism.eval.familygen import ProblemSpec
from prism.eval.livecodebench import (
    DEFAULT_FIXTURE,
    HF_REVISION,
    LCB_VERSIONS,
    _within_window,
    build_cases,
    decode_private_tests,
    livecodebench_content_hash,
    load_livecodebench,
    load_livecodebench_offline,
)
from prism.eval.sandbox import run_candidate


@pytest.mark.parametrize("data", [pickle.dumps(1), pickle.dumps("[]") + b"x"])
def test_only_one_legacy_string_is_allowed(data):
    with pytest.raises(ValueError, match="JSON string"):
        decode_private_tests(base64.b64encode(zlib.compress(data)).decode())


def test_private_test_size_and_shape(monkeypatch):
    monkeypatch.setattr("prism.eval.livecodebench._MAX_TEST_BYTES", 10)
    with pytest.raises(ValueError, match="oversized"):
        decode_private_tests(base64.b64encode(zlib.compress(pickle.dumps("[]"))).decode())
    with pytest.raises(ValueError, match="list"):
        decode_private_tests("{}")


@pytest.mark.parametrize(("version", "count"), [("release_v2", 2), ("release_latest", 6)])
def test_online_selects_only_pinned_data(monkeypatch, version, count):
    def load(reader, *, data_files, split, streaming):
        assert reader == "json" and split == "test" and streaming
        files = data_files["test"]
        assert len(files) == count
        assert all(f"/resolve/{HF_REVISION}/" in url for url in files)
        assert files[0].endswith("/test.jsonl") and files[-1].endswith(f"/test{count}.jsonl")
        return [json.loads(line) for line in DEFAULT_FIXTURE.read_text().splitlines()]

    monkeypatch.setitem(sys.modules, "datasets", SimpleNamespace(load_dataset=load))
    assert load_livecodebench(version, limit=2) == load_livecodebench_offline()


def test_offline_keeps_functional_skips_stdin() -> None:
    specs = load_livecodebench_offline()
    # 3 fixture rows: 2 functional + 1 stdin (skipped) -> 2 specs
    assert len(specs) == 2
    s = specs[0]
    assert s.id == "lcb-sumlist-1"
    assert s.entry_point == "Solution"
    assert s.source == "livecodebench"
    assert s.contest_date == "2025-06-01T00:00:00"
    assert "class Solution" in s.intent  # starter_code folded into the generation intent
    assert "def check(candidate)" in s.test_code
    assert "_CASES" in s.test_code


def test_decode_private_tests_plain_json() -> None:
    blob = json.dumps([{"input": "[1]", "output": "1", "testtype": "functional"}])
    assert decode_private_tests(blob) == [{"input": "[1]", "output": "1", "testtype": "functional"}]


def test_decode_private_tests_b64_zlib_pickle() -> None:
    # the LCB hot path: base64(zlib(pickle(JSON-STRING))) — json.loads runs AFTER pickle.loads
    payload = json.dumps([{"input": "[5]", "output": "5", "testtype": "functional"}])
    blob = base64.b64encode(zlib.compress(pickle.dumps(payload))).decode("utf-8")
    assert decode_private_tests(blob) == [{"input": "[5]", "output": "5", "testtype": "functional"}]


def test_build_cases_parses_multiline_multi_arg_input() -> None:
    # the footgun: a functional input is newline-separated per-arg JSON literals
    public = json.dumps([{"input": "2\n3", "output": "5", "testtype": "functional"}])
    cases = build_cases(public, "[]")
    assert cases == [{"args": [2, 3], "expected": 5}]


def test_build_cases_jsonifies_tuple_fallback() -> None:
    # a non-JSON literal arg falls back to literal_eval; tuples are jsonified to lists for baking
    public = json.dumps([{"input": "(1, 2)", "output": "[1, 2]", "testtype": "functional"}])
    cases = build_cases(public, "[]")
    assert cases == [{"args": [[1, 2]], "expected": [1, 2]}]


def test_max_cases_caps_baked_tests() -> None:
    # real LCB problems can bake MBs of tests; the cap keeps test_code bounded (public kept first)
    many = [{"input": f"[{i}]", "output": str(i), "testtype": "functional"} for i in range(200)]
    built = build_cases(json.dumps(many[:2]), json.dumps(many[2:]), max_cases=10)
    assert len(built) == 10


def test_check_synthesis_labels_correct_and_buggy_via_sandbox() -> None:
    spec = load_livecodebench_offline()[0]  # Solution.sumList(nums)
    good = run_candidate(
        "class Solution:\n    def sumList(self, nums):\n        return sum(nums)\n",
        spec.test_code,
        spec.entry_point,
    )
    assert good.passed is True
    bug = run_candidate(
        "class Solution:\n    def sumList(self, nums):\n        return sum(nums) + 1\n",
        spec.test_code,
        spec.entry_point,
    )
    assert bug.is_buggy is True


def test_date_window_filters_by_contest_date() -> None:
    late = load_livecodebench_offline(start_date="2025-09-01")
    assert [s.id for s in late] == ["lcb-sumlist-2"]  # only the 2025-12-01 problem
    early = load_livecodebench_offline(end_date="2025-09-01")
    assert [s.id for s in early] == ["lcb-sumlist-1"]  # only the 2025-06-01 problem


def test_content_hash_deterministic_and_drift_sensitive() -> None:
    specs = load_livecodebench_offline()
    assert livecodebench_content_hash(specs) == livecodebench_content_hash(specs)
    assert livecodebench_content_hash(specs) != livecodebench_content_hash(specs[:1])


def test_online_rejects_unknown_version() -> None:
    assert "release_v6" in LCB_VERSIONS
    with pytest.raises(ValueError):
        load_livecodebench(version="release_v99")


def test_out_of_window_rows_skip_private_test_decompression(tmp_path, monkeypatch) -> None:
    decoded_blobs: list[str] = []
    real_decode = decode_private_tests

    def _spy(blob: str) -> list[dict[str, object]]:
        decoded_blobs.append(blob)
        return real_decode(blob)

    monkeypatch.setattr("prism.eval.livecodebench.decode_private_tests", _spy)

    rows = [
        {
            "question_id": "old-row",
            "question_content": "Old problem",
            "public_test_cases": json.dumps([{"input": "[1]", "output": "1"}]),
            "private_test_cases": "UNDECODABLE-OUT-OF-WINDOW-SENTINEL",
            "metadata": json.dumps({"func_name": "solve"}),
            "contest_date": "2024-01-10T12:00:00Z",
        },
        {
            "question_id": "in-window-row",
            "question_content": "Fresh problem",
            "public_test_cases": json.dumps([{"input": "[1]", "output": "1"}]),
            "private_test_cases": json.dumps([{"input": "[2]", "output": "2"}]),
            "metadata": json.dumps({"func_name": "solve"}),
            "contest_date": "2025-11-15T18:30:00Z",
        },
    ]
    fixture = tmp_path / "lcb.jsonl"
    fixture.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    specs = load_livecodebench_offline(source=fixture, start_date="2025-01-01")
    assert [s.id for s in specs] == ["lcb-in-window-row"]
    assert decoded_blobs == [json.dumps([{"input": "[2]", "output": "2"}])]


def test_build_cases_skips_private_decode_when_public_satisfies_max_cases(monkeypatch) -> None:
    def _fail(_blob: str) -> list[dict[str, object]]:
        raise AssertionError("decode_private_tests should not be called")

    monkeypatch.setattr("prism.eval.livecodebench.decode_private_tests", _fail)
    public = json.dumps(
        [
            {"input": "[1]", "output": "1"},
            {"input": "[2]", "output": "2"},
            {"input": "[3]", "output": "3"},
        ]
    )
    cases = build_cases(public, "NOT-VALID-PRIVATE-BLOB", max_cases=2)
    assert cases == [{"args": [[1]], "expected": 1}, {"args": [[2]], "expected": 2}]


def _spec_with_date(contest_date: str | None) -> ProblemSpec:
    return ProblemSpec(
        id="lcb-date-test",
        intent="test",
        entry_point="Solution",
        test_code="",
        contest_date=contest_date,
    )


@pytest.mark.parametrize(
    "contest_date",
    [
        "2025-06-01T00:00:00",
        "2025-06-01T14:30:00",
        "2025-06-01T23:59:59",
        "2025-06-01T12:30:00Z",
        "2025-06-01T12:30:00+00:00",
        "2025-06-01T08:30:00-04:00",
    ],
)
def test_within_window_handles_tz_aware_naive_and_same_day_end_boundary(contest_date: str) -> None:
    spec = _spec_with_date(contest_date)
    assert _within_window(spec, "2025-06-01", "2025-06-01") is True


def test_within_window_excludes_timestamps_outside_day_bounds() -> None:
    assert _within_window(_spec_with_date("2025-05-31T23:59:59Z"), "2025-06-01", None) is False
    assert _within_window(_spec_with_date("2025-06-01T00:30:00+02:00"), "2025-06-01", None) is False
    assert _within_window(_spec_with_date("2025-06-02T00:00:00"), None, "2025-06-01") is False
    assert _within_window(_spec_with_date("2025-06-01T23:30:00-02:00"), None, "2025-06-01") is False
