"""Unit tests for MCP schema simplicity, CallToolResult(isError=True), write gates, and gateway."""

from __future__ import annotations

import json
import logging
import sys

import pytest
from rocky_core.device import AndroidDevice
from rocky_core.gateway import build_multi_app_gateway, build_single_bridge_server
from rocky_core.mcp_app import (
    RockyMcpApp,
    configure_stderr_logging,
    error_tool_result,
    validate_flat_tool_schema,
)


def test_validate_flat_tool_schema_flags_recursive_ref_and_complex_oneof() -> None:
    clean = {
        "type": "object",
        "properties": {
            "limit": {"type": "integer"},
            "filter": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        },
    }
    assert validate_flat_tool_schema(clean, tool_name="clean") == []

    bad_oneof = {
        "type": "object",
        "properties": {
            "target": {"oneOf": [{"type": "string"}, {"type": "integer"}]},
        },
    }
    assert len(validate_flat_tool_schema(bad_oneof, tool_name="bad")) == 1

    recursive = {
        "$defs": {"Node": {"type": "object", "properties": {"child": {"$ref": "#/$defs/Node"}}}},
        "type": "object",
        "properties": {"root": {"$ref": "#/$defs/Node"}},
    }
    assert any("recursive $ref" in v for v in validate_flat_tool_schema(recursive, tool_name="rec"))


def test_error_tool_result_and_stderr_logging() -> None:
    res = error_tool_result(
        error_code="DEVICE_LOCKED",
        message="Tablet is locked.",
        recovery_hint="Unlock screen and retry.",
    )
    assert res.is_error is True
    payload = json.loads(res.content[0].text)
    assert payload["error_code"] == "DEVICE_LOCKED"
    assert "Unlock" in payload["recovery_hint"]

    configure_stderr_logging()
    handlers = logging.getLogger().handlers
    assert handlers and all(getattr(h, "stream", None) is sys.stderr for h in handlers)


@pytest.mark.asyncio
async def test_write_tool_enforces_server_side_confirmation() -> None:
    dev = AndroidDevice(package_name="com.example.test", serial="MOCK")
    app = RockyMcpApp(
        name="test-app",
        instructions="Test",
        device=dev,
        detect_screen=lambda _n, _p: "home",
        register_base_tools=False,
    )
    executed = False

    @app.write_tool(acquire_lock=False, require_confirm=True)
    def dangerous_action(recipient: str, confirm: bool = False) -> dict[str, object]:
        nonlocal executed
        executed = True
        return {"sent_to": recipient}

    blocked = await dangerous_action(recipient="Alice", confirm=False)
    assert blocked.is_error is True
    assert not executed

    allowed = await dangerous_action(recipient="Alice", confirm=True)
    assert allowed == {"sent_to": "Alice"}
    assert executed


@pytest.mark.asyncio
async def test_all_library_bridges_and_consolidated_gateway_have_clean_schemas() -> None:
    for slug, expected_count in (("google-voice", 7), ("amazon-pharmacy", 7), ("dignity-health", 12)):
        srv = build_single_bridge_server(slug)
        tools = await srv.list_tools()
        assert len(tools) == expected_count
        for tool in tools:
            schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", {})
            assert validate_flat_tool_schema(schema, tool_name=f"{slug}.{tool.name}") == []

    gw = build_multi_app_gateway(["google-voice", "amazon-pharmacy", "dignity-health"])
    gw_tools = await gw.list_tools()
    assert len(gw_tools) == 26
