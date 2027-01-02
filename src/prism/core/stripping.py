"""Reasoning-stripping middleware.

Lock 2: Strip producer chain-of-thought before artifact crosses family boundary.
Aggressive default — strips all known reasoning tag patterns.
Post-strip re-parse verification rejects if patterns survive.

Justification: Khalifa et al. 2026 (arXiv:2601.14691) — manipulated CoT
inflates VLM-judge false positives by up to 90%.

Scope & limitation: stripping is pattern-based. It removes KNOWN reasoning markers —
the XML tags in ``_REASONING_TAGS`` (attribute/whitespace tolerant, so
``<thinking signature="...">`` is caught), the vendor trace fields, and the JSON CoT-marker
keys in ``_REASONING_KEYS`` (case-insensitive, snake/camel, recursing into double-encoded JSON
strings) — and every strip target has a verification counterpart, so a known marker that
survives raises ``StripVerificationError`` rather than leaking. It deliberately does NOT strip
ambiguous business keys (``analysis``/``rationale``/...) that are often legitimate output, and
it cannot remove reasoning a producer disguises as ordinary content under a non-marker field
(e.g. ``{"answer": "<the chain of thought>"}``) — no enumeration can. Lock 2 thus defends
against standard CoT serializations biasing the verifier (the Khalifa threat), not against an
adversarial producer hiding its trace in arbitrary fields.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

# XML reasoning tag names — ONE source of truth, shared by the strip patterns and their
# verification counterparts so the two can never diverge (the structural root cause of the
# original Lock-2 bypass). Open tags match tolerant of attributes / internal whitespace before
# '>', because Anthropic extended-thinking serializes as <thinking signature="...">, and a
# bare-tag-only match would silently leak it (CORE-V-001).
_REASONING_TAGS: tuple[str, ...] = (
    "thinking",
    "reasoning",
    "scratchpad",
    "scratch",
    "think",
    "thought",
)


def _xml_strip(tag: str) -> re.Pattern[str]:
    """A whole-element strip pattern for an (attribute-tolerant) reasoning tag."""
    return re.compile(rf"<{tag}(?:\s[^>]*)?>.*?</{tag}\s*>", re.DOTALL)


def _xml_open(tag: str) -> re.Pattern[str]:
    """A cheap opener-only verification pattern for an (attribute-tolerant) reasoning tag."""
    return re.compile(rf"<{tag}(?:\s[^>]*)?>", re.IGNORECASE)


# Compiled regex patterns for known reasoning formats.
_PATTERNS: list[re.Pattern[str]] = [
    # XML-style reasoning tags (attribute/whitespace tolerant), one per _REASONING_TAGS entry.
    *(_xml_strip(t) for t in _REASONING_TAGS),
    # Vendor-namespaced trace fields in JSON-like content
    re.compile(r'"claude\.thinking[^"]*"\s*:\s*"[^"]*"', re.DOTALL),
    re.compile(r'"openai\.reasoning[^"]*"\s*:\s*"[^"]*"', re.DOTALL),
    re.compile(r'"gemini\.thinking[^"]*"\s*:\s*"[^"]*"', re.DOTALL),
    re.compile(r'"deepseek\.think[^"]*"\s*:\s*"[^"]*"', re.DOTALL),
]

# Snapshot of the default pattern list so strip_reasoning can use the O(n) fast path
# while still honoring tests that monkeypatch ``stripping._PATTERNS``.
_DEFAULT_PATTERNS: tuple[re.Pattern[str], ...] = tuple(_PATTERNS)

# Precompiled linear-scan helpers for the XML and vendor strip fast path.
_XML_OPEN_EXACT: dict[str, re.Pattern[str]] = {
    t: re.compile(rf"<{t}(?:\s[^>]*)?>") for t in _REASONING_TAGS
}
_XML_CLOSE_EXACT: dict[str, re.Pattern[str]] = {
    t: re.compile(rf"</{t}\s*>") for t in _REASONING_TAGS
}
_COMBINED_VENDOR_STRIP: re.Pattern[str] = re.compile(
    r'"(?:claude\.thinking|openai\.reasoning|gemini\.thinking|deepseek\.think)[^"]*"\s*:\s*"[^"]*"',
    re.DOTALL,
)
_COMBINED_VERIFY_XML: re.Pattern[str] = re.compile(
    rf"<(?:{'|'.join(_REASONING_TAGS)})(?:\s[^>]*)?>",
    re.IGNORECASE,
)
_COMBINED_VERIFY_JSON: re.Pattern[str] = re.compile(
    r'"(?:claude\.thinking|openai\.reasoning|gemini\.thinking|deepseek\.think)'
    r'|"(?:reasoning|reasoning_?content|thinking|think|thoughts?|scratchpad|scratch'
    r'|chain_?of_?thought|cot)"\s*:\s*["\[{]',
    re.IGNORECASE,
)

# Reasoning-ish object keys dropped from JSON-parseable content, matched CASE-INSENSITIVELY at
# any nesting depth and over ANY value shape (bare string, nested object, array, alternate
# subfields like trace/steps, and double-encoded JSON strings). This is the JSON-key equivalent
# of the XML reasoning tags above (<thinking>/<think>/<thought>/<scratchpad>/...), so a producer
# cannot dodge Lock 2 just by emitting chain-of-thought as {"thinking": ...} or {"COT": ...}
# instead of <thinking>...</thinking>. Deliberately CONSERVATIVE: only well-known CoT-marker keys
# are dropped, NOT ambiguous business-content keys (analysis, rationale, reflection, explanation)
# that are frequently legitimate artifact output — dropping those would corrupt real content. A
# JSON-aware drop is exhaustive over value shape and, unlike a greedy [^}]* regex, never mangles
# escaped quotes or sibling keys (CORE-A-004).
_REASONING_KEYS: frozenset[str] = frozenset(
    {
        "reasoning",
        "reasoning_content",
        "reasoningcontent",
        "thinking",
        "think",
        "thought",
        "thoughts",
        "scratchpad",
        "scratch",
        "chain_of_thought",
        "chainofthought",
        "cot",
    }
)

# Quick-check patterns for post-strip verification (cheaper than full patterns).
# Every strip target has a verification counterpart here — the last line of defense.
_VERIFICATION_PATTERNS: list[re.Pattern[str]] = [
    # XML reasoning openers (attribute-tolerant, case-insensitive) — one per _REASONING_TAGS
    # entry, so every XML strip target has a verification counterpart (the last line of defense).
    *(_xml_open(t) for t in _REASONING_TAGS),
    re.compile(r'"claude\.thinking'),
    re.compile(r'"openai\.reasoning'),
    re.compile(r'"gemini\.thinking'),
    re.compile(r'"deepseek\.think'),
    # Generic JSON reasoning fields (case-insensitive; snake AND camel via optional underscores):
    # catch a surviving "<key>": <value> the JSON-aware drop did not reach — e.g. reasoning
    # embedded in non-JSON text the parser could not load. Requires a value opener (" [ {) right
    # after the colon, so a mere MENTION of the token in prose/code (a comment naming a
    # "reasoning": field) does NOT false-trip the gate; a real surviving field still trips it.
    re.compile(
        r'"(reasoning|reasoning_?content|thinking|think|thoughts?|scratchpad|scratch'
        r'|chain_?of_?thought|cot)"\s*:\s*["\[{]',
        re.IGNORECASE,
    ),
]


def _drop_reasoning_keys_tracked(obj: Any) -> tuple[Any, bool]:
    """Recursively drop reasoning-ish keys and report whether anything changed."""
    if isinstance(obj, dict):
        changed = False
        result: dict[Any, Any] = {}
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() in _REASONING_KEYS:
                changed = True
                continue
            new_v, child_changed = _drop_reasoning_keys_tracked(v)
            if child_changed:
                changed = True
            result[k] = new_v
        return (result if changed else obj), changed
    if isinstance(obj, list):
        changed = False
        result_list: list[Any] = []
        for v in obj:
            new_v, child_changed = _drop_reasoning_keys_tracked(v)
            if child_changed:
                changed = True
            result_list.append(new_v)
        return (result_list if changed else obj), changed
    if isinstance(obj, str):
        # Double-encoded reasoning: only attempt json.loads on string leaves that actually
        # look like a JSON container ({...} or [...]) with at least one quoted token, avoiding
        # thousands of JSONDecodeError exceptions on ordinary string leaves.
        stripped_str = obj.strip()
        if (
            len(stripped_str) >= 2
            and (
                (stripped_str[0] == "{" and stripped_str[-1] == "}")
                or (stripped_str[0] == "[" and stripped_str[-1] == "]")
            )
            and '"' in stripped_str
        ):
            try:
                inner = json.loads(stripped_str)
            except (json.JSONDecodeError, ValueError, RecursionError):
                return obj, False
            if isinstance(inner, (dict, list)):
                cleaned_inner, inner_changed = _drop_reasoning_keys_tracked(inner)
                if inner_changed:
                    return json.dumps(cleaned_inner), True
        return obj, False
    return obj, False


def _drop_reasoning_keys(obj: Any) -> Any:
    """Recursively drop reasoning-ish keys from a parsed-JSON structure.

    Walks dicts/lists and removes any key in ``_REASONING_KEYS`` wherever it appears
    (top level or nested). Returns a new structure; non-container values pass through.
    Vendor-namespaced (``claude.thinking`` etc.) and XML-tag reasoning are handled by
    the regex pass — this covers the generic JSON ``"reasoning"`` field of any value shape.
    """
    cleaned, _ = _drop_reasoning_keys_tracked(obj)
    return cleaned


def _strip_xml_tag_linear(text: str, tag: str) -> tuple[str, int]:
    """Strip all closed ``<tag ...>...</tag>`` blocks in strictly O(n) time.

    Unclosed openers (e.g. repeated ``<thinking>`` without ``</thinking>``) or attributes
    without a closing ``>`` bail out via C-level substring checks and ``rfind`` bounds
    instead of triggering quadratic regex backtracking.
    """
    open_prefix = f"<{tag}"
    close_prefix = f"</{tag}"
    if open_prefix not in text or close_prefix not in text:
        return text, 0
    last_close_pos = text.rfind(close_prefix)
    last_gt = text.rfind(">", 0, last_close_pos)
    if last_gt == -1:
        return text, 0
    open_re = _XML_OPEN_EXACT[tag]
    close_re = _XML_CLOSE_EXACT[tag]
    out: list[str] = []
    pos = 0
    count = 0
    while pos < last_close_pos:
        m_open = open_re.search(text, pos, last_gt + 1)
        if m_open is None:
            break
        m_close = close_re.search(text, m_open.end())
        if m_close is None:
            break
        out.append(text[pos : m_open.start()])
        pos = m_close.end()
        count += 1
    if count == 0:
        return text, 0
    out.append(text[pos:])
    return "".join(out), count


@dataclass(frozen=True)
class StripResult:
    """Result of reasoning stripping."""

    content: str
    pre_strip_hash: str
    post_strip_hash: str
    bytes_removed: int
    patterns_matched: int


class StripVerificationError(Exception):
    """Raised when post-strip re-parse finds surviving reasoning patterns."""

    def __init__(self, surviving_patterns: list[str]) -> None:
        self.surviving_patterns = surviving_patterns
        super().__init__(
            f"STRIP_VERIFICATION_FAILED: {len(surviving_patterns)} pattern(s) "
            f"survived stripping: {surviving_patterns}"
        )


def _sha256(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


def strip_reasoning(content: str, *, verify: bool = True) -> StripResult:
    """Strip all known reasoning patterns from content.

    Args:
        content: The artifact content to strip.
        verify: If True (default), re-parse post-strip and raise
                StripVerificationError if patterns survive.

    Returns:
        StripResult with stripped content and hashes.

    Raises:
        StripVerificationError: If verify=True and patterns survive stripping.
    """
    pre_bytes = content.encode()
    pre_hash = hashlib.sha256(pre_bytes).hexdigest()
    pre_len = len(pre_bytes)

    stripped = content
    patterns_matched = 0

    # JSON-aware pass first: only attempt json.loads when the artifact starts with a JSON
    # container or string opener ({, [, "), skipping parse overhead on plain code/text.
    # Recursively drop reasoning-ish keys of ANY value shape (bare string, nested object,
    # alternate subfields) and re-serialize only if a key was actually removed (CORE-A-004).
    lead = stripped.lstrip()
    if lead and lead[0] in '{["':
        try:
            parsed = json.loads(stripped)
        except (json.JSONDecodeError, ValueError, RecursionError):
            # Unparseable — including pathologically deep nesting, whose RecursionError is NOT a
            # ValueError. Fall through to the regex pass; the verification backstop still refuses
            # if a reasoning field survives, so a deep-nesting input can never crash Lock 2.
            parsed = None
        if parsed is not None:
            try:
                cleaned, changed = _drop_reasoning_keys_tracked(parsed)
            except RecursionError:
                cleaned, changed = parsed, False
            if changed:
                patterns_matched += 1
                stripped = json.dumps(cleaned)

    if tuple(_PATTERNS) == _DEFAULT_PATTERNS:
        if "<" in stripped and "</" in stripped:
            for tag in _REASONING_TAGS:
                stripped, count = _strip_xml_tag_linear(stripped, tag)
                patterns_matched += count
        if '"' in stripped and "." in stripped:
            stripped, count = _COMBINED_VENDOR_STRIP.subn("", stripped)
            patterns_matched += count
    else:
        for pattern in _PATTERNS:
            new_content, count = pattern.subn("", stripped)
            patterns_matched += count
            stripped = new_content

    if stripped == content:
        post_hash = pre_hash
        post_len = pre_len
    else:
        post_bytes = stripped.encode()
        post_hash = hashlib.sha256(post_bytes).hexdigest()
        post_len = len(post_bytes)

    if verify:
        _verify_strip(stripped)

    return StripResult(
        content=stripped,
        pre_strip_hash=pre_hash,
        post_strip_hash=post_hash,
        bytes_removed=pre_len - post_len,
        patterns_matched=patterns_matched,
    )


def _verify_strip(content: str) -> None:
    """Re-parse stripped content to ensure no reasoning patterns survive.

    Raises StripVerificationError if any pattern is found.
    """
    has_xml_candidate = False
    last_gt = -1
    if "<" in content and ">" in content:
        last_gt = content.rfind(">")
        has_xml_candidate = _COMBINED_VERIFY_XML.search(content, 0, last_gt + 1) is not None

    has_json_candidate = (
        '"' in content and _COMBINED_VERIFY_JSON.search(content) is not None
    )

    if not has_xml_candidate and not has_json_candidate:
        return

    survivors = []
    xml_count = len(_REASONING_TAGS)
    for idx, pattern in enumerate(_VERIFICATION_PATTERNS):
        if idx < xml_count:
            if has_xml_candidate and pattern.search(content, 0, last_gt + 1):
                survivors.append(pattern.pattern)
        elif has_json_candidate and pattern.search(content):
            survivors.append(pattern.pattern)

    if survivors:
        raise StripVerificationError(survivors)
