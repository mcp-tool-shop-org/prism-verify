#!/usr/bin/env python3
"""Atheris harness: Lock 2 reasoning-stripping middleware (``prism.core.stripping``).

Properties:
* ``strip_reasoning(content, verify=True)`` either returns a valid ``StripResult``
  or raises ``StripVerificationError`` — never crashes on deeply nested JSON,
  malformed XML reasoning tags, vendor trace fields, or arbitrary bytes;
* deterministic: two runs on the same input produce identical output or both
  raise ``StripVerificationError``;
* post-strip Lock 2 invariant: no pattern in ``_VERIFICATION_PATTERNS`` survives
  in ``result.content``;
* hash & byte-count invariants hold exactly;
* idempotent: stripping ``result.content`` again produces the same content with
  ``bytes_removed == 0``.

Run: ``python fuzz/fuzz_stripping.py -atheris_runs=100000 fuzz/corpus/stripping``
"""

from __future__ import annotations

import hashlib
import json
import sys

from fuzz_common import Provider, instrument, main

with instrument(__name__ == "__main__"):
    from prism.core.stripping import (
        _REASONING_KEYS,
        _REASONING_TAGS,
        _VERIFICATION_PATTERNS,
        StripVerificationError,
        strip_reasoning,
    )

_WRAPPERS = (
    "<thinking>{body}</thinking>",
    '<thinking signature="sig-1">{body}</thinking>',
    "<scratchpad>{body}</scratchpad>",
    "<reasoning>{body}",
    '{{"answer": "{body}", "thinking": "secret", "cot": {{"step": 1}}}}',
    '{{"nested": "{nested}"}}',
    '"claude.thinking": "{body}"',
    "{body}",
)


def _build_content(p: Provider) -> str:
    mode = p.int_in_range(0, 3)
    if mode == 0:
        return p.rest_text()
    if mode == 1:
        tag = p.pick(_REASONING_TAGS)
        attr = ' sig="x"' if p.bool() else ""
        body = p.text(40)
        tail = p.text(40)
        close = f"</{tag}>" if p.bool() else ""
        return f"{tail}<{tag}{attr}>{body}{close}{p.text(20)}"
    if mode == 2:
        key = p.pick(tuple(_REASONING_KEYS))
        val = p.text(30)
        payload = {"answer": p.text(30), key: val}
        if p.bool():
            payload["inner"] = json.dumps({key: val, "keep": "ok"})
        return json.dumps(payload)
    tmpl = p.pick(_WRAPPERS)
    body = p.text(30).replace('"', "'")
    nested = json.dumps({"reasoning": body, "ok": True}).replace('"', '\\"')
    return tmpl.format(body=body, nested=nested)


def check_stripping(data: bytes) -> None:
    p = Provider(data)
    content = _build_content(p)

    try:
        first = strip_reasoning(content, verify=True)
    except StripVerificationError as exc:
        assert exc.surviving_patterns, "StripVerificationError had empty surviving_patterns"
        try:
            strip_reasoning(content, verify=True)
        except StripVerificationError:
            return
        raise AssertionError("strip_reasoning was non-deterministic across error/ok")

    second = strip_reasoning(content, verify=True)
    assert first == second, "strip_reasoning is not deterministic"

    expected_pre = hashlib.sha256(content.encode()).hexdigest()
    expected_post = hashlib.sha256(first.content.encode()).hexdigest()
    assert first.pre_strip_hash == expected_pre
    assert first.post_strip_hash == expected_post
    assert first.bytes_removed == len(content.encode()) - len(first.content.encode())
    assert first.patterns_matched >= 0

    for pat in _VERIFICATION_PATTERNS:
        assert not pat.search(first.content), (
            f"Lock 2 leak: pattern {pat.pattern!r} survived in {first.content!r}"
        )

    again = strip_reasoning(first.content, verify=True)
    assert again.content == first.content, "strip_reasoning is not idempotent"
    assert again.bytes_removed == 0


def TestOneInput(data: bytes) -> None:  # noqa: N802
    check_stripping(data)


if __name__ == "__main__":
    sys.exit(main(TestOneInput))
