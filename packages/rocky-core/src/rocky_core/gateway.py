"""Single-bridge (`rocky serve <app>`) and multi-app gateway (`rocky serve --apps a,b`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - mcp v1 fallback
    from mcp.server.fastmcp import FastMCP as MCPServer

from .library_loader import DiscoveredBridge, discover_bridges, load_bridge_module
from .manifest_runner import create_manifest_server
from .mcp_app import configure_stderr_logging


def _instantiate_bridge(
    bridge: DiscoveredBridge,
    *,
    mcp_instance: Any = None,
    tool_prefix: str = "",
    device: Any = None,
) -> Any:
    if bridge.spec.plugin_module:
        mod = load_bridge_module(bridge)
        if not hasattr(mod, "create_server"):
            raise RuntimeError(f"Bridge '{bridge.spec.slug}' entrypoint must define create_server().")
        return mod.create_server(mcp_instance=mcp_instance, tool_prefix=tool_prefix)
    raw = yaml.safe_load((bridge.directory / "spec.yaml").read_text(encoding="utf-8")) or {}
    return create_manifest_server(
        bridge,
        raw,
        mcp_instance=mcp_instance,
        tool_prefix=tool_prefix,
        device=device,
    )


def build_single_bridge_server(
    slug: str,
    *,
    repo_root: Path | None = None,
    user_library_dir: Path | None = None,
) -> MCPServer:
    """Build an MCPServer for a single bridge from rocky/library/ or local overlay."""
    configure_stderr_logging()
    bridges = discover_bridges(repo_root=repo_root, user_library_dir=user_library_dir)
    if slug not in bridges:
        available = ", ".join(sorted(bridges.keys())) or "(none)"
        raise KeyError(f"Unknown Rocky Bridge '{slug}'. Available bridges: {available}")
    app = _instantiate_bridge(bridges[slug])
    return app.mcp if hasattr(app, "mcp") else app


def build_multi_app_gateway(
    slugs: list[str],
    *,
    repo_root: Path | None = None,
    user_library_dir: Path | None = None,
) -> MCPServer:
    """Mount multiple Rocky Bridge apps onto one namespaced MCPServer gateway."""
    configure_stderr_logging()
    bridges = discover_bridges(repo_root=repo_root, user_library_dir=user_library_dir)
    gateway = MCPServer(
        name="rocky-gateway",
        instructions=(
            "Consolidated Rocky Bridge MCP gateway serving Android apps: "
            + ", ".join(slugs)
        ),
    )
    for slug in slugs:
        if slug not in bridges:
            available = ", ".join(sorted(bridges.keys())) or "(none)"
            raise KeyError(f"Unknown Rocky Bridge '{slug}'. Available bridges: {available}")
        prefix = f"{slug.replace('-', '_')}_"
        _instantiate_bridge(bridges[slug], mcp_instance=gateway, tool_prefix=prefix)
    return gateway
