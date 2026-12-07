#!/usr/bin/env python3
"""Atheris harness: input de-smuggling and spotlighting (``prism.security``).

Properties:
* ``desmuggle(text)`` never raises on arbitrary Unicode text (zero-width, bidi
  Trojan Source overrides, Unicode TAG block, variation selectors, C0/C1
  control chars, full-width compatibility forms);
* ``total_removed == sum(removed.values())`` and every class count is >= 0;
* any bidi, TAG, or C0/C1 control char forces ``suspicious is True``;
* deterministic: two calls yield identical ``NormalizationReport``;
* ``spotlight(content, label=label)`` produces a deterministic 24-hex-char
  boundary, wraps ``content`` verbatim between ``[BEGIN_UNTRUSTED_...]`` and
  ``[END_UNTRUSTED_...]``, and names both markers in ``clause``.

Run: ``python fuzz/fuzz_security.py -atheris_runs=100000 fuzz/corpus/security``
"""

from __future__ import annotations

import sys

from fuzz_common import Provider, instrument, main

with instrument(__name__ == "__main__"):
    from prism.security.normalize import desmuggle
    from prism.security.spotlight import spotlight

_SMUGGLE_CHARS = (
    "\u200b",  # ZWSP
    "\u200c",  # ZWNJ
    "\u200d",  # ZWJ
    "\u2060",  # WJ
    "\ufeff",  # BOM
    "\u202e",  # RLO (Trojan Source)
    "\u2066",  # LRI
    "\U000e0041",  # TAG 'A'
    "\ufe0f",  # VS16
    "\x00",  # NUL
    "\x07",  # BEL
    "\x85",  # NEL (C1)
    "\t",
    "\n",
    "\r",
    "\uff29",  # full-width 'I'
)

_LABELS = ("DATA", "SOURCE", "CLAIM", "CONTEXT", "RESPONSE")


def _build_text(p: Provider) -> str:
    if p.bool():
        return p.rest_text()
    parts: list[str] = []
    for _ in range(p.int_in_range(1, 16)):
        if p.bool():
            parts.append(p.pick(_SMUGGLE_CHARS))
        else:
            parts.append(p.text(12))
    return "".join(parts)


def check_security(data: bytes) -> None:
    p = Provider(data)
    label = p.pick(_LABELS)
    text = _build_text(p)

    r1 = desmuggle(text)
    r2 = desmuggle(text)
    assert r1 == r2, "desmuggle is not deterministic"
    assert isinstance(r1.normalized, str)
    assert isinstance(r1.suspicious, bool)
    assert all(v >= 0 for v in r1.removed.values())
    assert r1.total_removed == sum(r1.removed.values())

    if r1.removed["bidi"] > 0 or r1.removed["tag"] > 0 or r1.removed["control"] > 0:
        assert r1.suspicious is True, f"hard smuggling signal not marked suspicious: {r1.removed}"

    s1 = spotlight(text, label=label)
    s2 = spotlight(text, label=label)
    assert s1 == s2, "spotlight is not deterministic"
    assert len(s1.boundary) == 24
    int(s1.boundary, 16)  # must be valid lowercase hex

    begin = f"[BEGIN_UNTRUSTED_{label}_{s1.boundary}]"
    end = f"[END_UNTRUSTED_{label}_{s1.boundary}]"
    assert s1.text == f"{begin}\n{text}\n{end}"
    assert begin in s1.clause and end in s1.clause


def TestOneInput(data: bytes) -> None:  # noqa: N802
    check_security(data)


if __name__ == "__main__":
    sys.exit(main(TestOneInput))
