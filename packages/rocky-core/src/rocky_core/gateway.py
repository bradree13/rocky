"""Single-bridge (`rocky serve <app>`) and multi-app gateway (`rocky serve --apps a,b`)."""

from __future__ import annotations

from pathlib import Path

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - mcp v1 fallback
    from mcp.server.fastmcp import MCPServer as MCPServer

from .library_loader import discover_bridges, load_bridge_module
from .mcp_app import configure_stderr_logging


def build_single_bridge_server(
    slug: str,
    *,
    repo_root: Path | None = None,
) -> MCPServer:
    """Build a MCPServer server for a single bridge from rocky/library/ or local overlay."""
    configure_stderr_logging()
    bridges = discover_bridges(repo_root=repo_root)
    if slug not in bridges:
        available = ", ".join(sorted(bridges.keys())) or "(none)"
        raise KeyError(f"Unknown Rocky Bridge '{slug}'. Available bridges: {available}")
    bridge = bridges[slug]
    mod = load_bridge_module(bridge)
    if not hasattr(mod, "create_server"):
        raise RuntimeError(f"Bridge '{slug}' entrypoint must define create_server().")
    app = mod.create_server()
    return app.mcp if hasattr(app, "mcp") else app


def build_multi_app_gateway(
    slugs: list[str],
    *,
    repo_root: Path | None = None,
) -> MCPServer:
    """Mount multiple Rocky Bridge apps onto one namespaced MCPServer gateway."""
    configure_stderr_logging()
    bridges = discover_bridges(repo_root=repo_root)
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
        mod = load_bridge_module(bridges[slug])
        prefix = f"{slug.replace('-', '_')}_"
        mod.create_server(mcp_instance=gateway, tool_prefix=prefix)
    return gateway
