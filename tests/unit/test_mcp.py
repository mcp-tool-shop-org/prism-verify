"""Tests for the prism MCP server tool schemas."""

from __future__ import annotations

import pytest

pytest.importorskip("mcp")  # the MCP server is an optional extra (prism-verify[mcp])

# The four explicit boolean behavior hints every registered tool must declare (MCP
# ToolAnnotations). "Explicit" = a real bool, never a defaulted None, so a client never has to
# guess. Values below are the AUDITED ground truth (see src/prism/mcp/server.py rationale):
#   verify  WRITES a receipt + calls external LLM providers -> not read-only, open-world, and
#           non-idempotent (new receipt id per call); additive, so not destructive.
#   replay  only SELECTs + verifies a signature locally -> read-only, idempotent, closed-world.
_BOOLEAN_HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
_EXPECTED_HINTS = {
    "verify": {
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
    "replay": {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
}


async def _list_tools(monkeypatch):
    """Build the server (env-configured) and invoke its registered list_tools handler.

    PRISM_DEV=1 lets the receipt store resolve a (dev) signing key so create_server() doesn't
    raise SigningSecretError; no provider keys are needed because we only inspect the schema.
    """
    monkeypatch.setenv("PRISM_DEV", "1")
    monkeypatch.delenv("PRISM_SIGNING_SECRET", raising=False)
    monkeypatch.delenv("PRISM_SIGNING_KEY", raising=False)
    from mcp.types import ListToolsRequest

    from prism.mcp.server import create_server

    server = create_server()
    handler = server.request_handlers[ListToolsRequest]
    result = await handler(ListToolsRequest(method="tools/list"))
    return {tool.name: tool for tool in result.root.tools}


async def test_verify_tool_does_not_require_caller_model(monkeypatch):
    """SURF-A-004: caller_model is optional (handler defaults it to 'unknown'), so it must NOT
    appear in the verify tool's `required` array — but it stays an advertised property, and the
    genuinely-required inputs (artifact / intent / caller_family) remain required."""
    tools = await _list_tools(monkeypatch)
    verify = tools["verify"]
    schema = verify.inputSchema
    required = schema["required"]
    assert "response" in schema["properties"]["artifact_type"]["enum"]

    assert "caller_model" not in required  # the SURF-A-004 fix
    assert "caller_model" in schema["properties"]  # still advertised, just optional
    assert set(required) == {"artifact", "intent", "caller_family"}


async def test_replay_tool_requires_receipt_id(monkeypatch):
    """Sanity: the replay tool still requires receipt_id (guards against a copy-paste regression
    that loosens the wrong schema)."""
    tools = await _list_tools(monkeypatch)
    assert tools["replay"].inputSchema["required"] == ["receipt_id"]


async def test_every_tool_emits_all_four_explicit_boolean_hints(monkeypatch):
    """100%-coverage gate: tools/list must emit ToolAnnotations with ALL FOUR explicit boolean
    hints (readOnlyHint / destructiveHint / idempotentHint / openWorldHint) on EVERY registered
    tool. A defaulted None (hint omitted) fails — the whole point is no hint is left to guess.

    Asserted on the wire-serialized form (model_dump(mode="json")) so this proves what tools/list
    actually emits, not just an in-memory attribute."""
    tools = await _list_tools(monkeypatch)
    assert tools, "expected at least one registered tool"

    for name, tool in tools.items():
        annotations = tool.annotations
        assert annotations is not None, f"tool {name!r} has no ToolAnnotations"

        emitted = tool.model_dump(mode="json")["annotations"]
        for hint in _BOOLEAN_HINTS:
            # Present on the model...
            attr_value = getattr(annotations, hint)
            assert isinstance(attr_value, bool), (
                f"tool {name!r} hint {hint!r} must be an explicit bool, got {attr_value!r}"
            )
            # ...and emitted as a JSON boolean by tools/list (not dropped / not None).
            assert hint in emitted, f"tool {name!r} did not emit {hint!r} in tools/list"
            assert isinstance(emitted[hint], bool), (
                f"tool {name!r} emitted {hint!r} as non-bool {emitted[hint]!r}"
            )


async def test_tool_hints_match_audited_behavior(monkeypatch):
    """Behavior-accuracy gate (anti-`Caution` rule): each tool's hint VALUES match what the
    handler actually does. Guards against a blanket readOnlyHint=True that would mislabel verify
    (which writes a receipt and calls external LLMs) as a safe read-only, closed-world tool."""
    tools = await _list_tools(monkeypatch)

    # Every tool we ship is covered by an audited expectation (and vice-versa): a new tool added
    # without an audited hint set fails here instead of silently shipping unaudited.
    assert set(tools) == set(_EXPECTED_HINTS), (
        f"registered tools {set(tools)} != audited set {set(_EXPECTED_HINTS)}"
    )

    for name, expected in _EXPECTED_HINTS.items():
        annotations = tools[name].annotations
        actual = {hint: getattr(annotations, hint) for hint in _BOOLEAN_HINTS}
        assert actual == expected, f"tool {name!r} hints {actual} != audited {expected}"
