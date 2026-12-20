"""Declarative spec.yaml compiler for generated Rocky Bridge packages."""

from __future__ import annotations

from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field
from rocky_core.selectors import Locator

from ..auth_interview import AuthCaptureSpec
from ..explorer.graph import AppGraph


class NavStepSpec(BaseModel):
    action: Literal["open_url", "tap", "expand_disclosure", "wait_screen", "scroll_to_top"]
    url: str | None = None
    selector: Locator | None = None
    labels: list[str] = Field(default_factory=list)
    target_screen: str | None = None


class GeneratedScreenSpec(BaseModel):
    screen_id: str
    archetype: str = "unknown"
    fingerprint_selectors: list[Locator] = Field(default_factory=list)
    fixtures: list[str] = Field(default_factory=list)
    disclosure_toggles: list[str] = Field(default_factory=list)


class GeneratedToolSpec(BaseModel):
    name: str
    description: str
    mode: Literal["read", "write"] = "read"
    archetype: Literal[
        "paginated_list",
        "list_with_detail",
        "tabbed_or_date_filtered_list",
        "messaging_inbox_and_compose",
        "transactional_form",
        "dashboard_summary",
    ] = "paginated_list"
    confidence: Literal["high", "medium", "low"] = "high"
    target_screen: str
    entry_steps: list[NavStepSpec] = Field(default_factory=list)
    disclosure_toggles: list[str] = Field(default_factory=list)
    detail_identity_check: bool = False
    require_confirm: bool = True
    limit_default: int = 30
    max_scrolls: int = 6
    write_boundary_label: str | None = None
    write_boundary_resource_id: str | None = None


def compile_bridge_spec(
    *,
    slug: str,
    mcp_server_name: str,
    graph: AppGraph,
    auth: AuthCaptureSpec | None,
    selected_tools: list[GeneratedToolSpec],
    manifest_only: bool = False,
) -> dict[str, Any]:
    """Compile Stage 1-4 outputs into a clean, version-controlled `spec.yaml` dictionary."""
    base_tools = ["get_device_status", "inspect_current_screen"]
    if auth and auth.auth_archetype != "pre_authenticated":
        base_tools.append("login")
        if auth.otp_kind != "none":
            base_tools.append("submit_verification_code")

    all_tool_names = list(dict.fromkeys(base_tools + [t.name for t in selected_tools]))
    screens_dict: dict[str, Any] = {}
    for scr in graph.screens:
        screens_dict[scr.screen_id] = {
            "archetype": scr.archetype,
            "fingerprint_selectors": [
                loc.model_dump(exclude_none=True) for loc in scr.fingerprint_selectors
            ],
            "fixtures": [f"tests/{f}" for f in scr.xml_fixtures],
            "disclosure_toggles": list(scr.disclosure_toggles),
        }

    auth_block: dict[str, Any] = {
        "archetype": auth.auth_archetype if auth else "pre_authenticated",
        "otp_kind": auth.otp_kind if auth else "none",
    }
    if auth:
        if auth.otp_sender_hint:
            auth_block["otp_sender_hint"] = auth.otp_sender_hint
        if auth.authenticated_shell_selectors:
            auth_block["authenticated_shell_selectors"] = [
                loc.model_dump(exclude_none=True) for loc in auth.authenticated_shell_selectors
            ]

    env_prefix = slug.upper().replace("-", "_")
    spec_dict: dict[str, Any] = {
        "schema_version": "1.0",
        "slug": slug,
        "display_name": graph.app_label,
        "mcp_server_name": mcp_server_name,
        "package_name": graph.package_name,
        "ui_stack": graph.ui_stack if graph.ui_stack != "opaque_canvas" else "hybrid",
        "auth_archetype": auth.auth_archetype if auth else "pre_authenticated",
        "otp_kind": auth.otp_kind if auth else "none",
        "entry_intent_url": (auth.entry_intent_url if auth else None) or graph.entry_intent_url,
        "requires_webview_nudge": graph.ui_stack == "webview_hybrid",
        "patterns": list(graph.matched_patterns),
        "tools": all_tool_names,
        "plugin_module": None if manifest_only else "bridge.py",
        "env_prefix": env_prefix,
        "status": "beta",
        "description": (
            f"Rocky Bridge MCP server for {graph.app_label} ({graph.package_name}), "
            f"forged for phone & Android 16 tablet form factors."
        ),
        "auth": auth_block,
        "screens": screens_dict,
        "tool_specs": [t.model_dump(exclude_none=True) for t in selected_tools],
    }
    # Strip None top-level entry_intent_url if unset
    if spec_dict["entry_intent_url"] is None:
        del spec_dict["entry_intent_url"]
    return spec_dict


def dump_spec_yaml(spec_dict: dict[str, Any]) -> str:
    return yaml.safe_dump(spec_dict, sort_keys=False, allow_unicode=False)
