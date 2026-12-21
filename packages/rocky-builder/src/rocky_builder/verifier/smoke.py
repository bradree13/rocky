"""Live Read-Only Smoke Test for generated Rocky Bridges on a connected Android tablet."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rocky_core.library_loader import load_bridge_module

from ..discovery.models import FeaturePlan


@dataclass
class SmokeToolResult:
    tool_name: str
    ok: bool
    summary: str


@dataclass
class SmokeTestReport:
    ok: bool
    bridge_name: str
    results: list[SmokeToolResult] = field(default_factory=list)


async def _run_smoke_async(
    bridge_dir: Path,
    *,
    serial: str | None = None,
    max_read_tools: int = 3,
) -> SmokeTestReport:
    mod = load_bridge_module(bridge_dir)
    app = mod.create_bridge_app(serial=serial)
    tm = getattr(app.mcp, "_tool_manager", None)
    tools = dict(tm._tools) if (tm is not None and hasattr(tm, "_tools")) else {}

    # Strictly run ONLY base status + pure tier1_read auto_approved tools!
    safe_read_ids: list[str] = []
    spec_md = bridge_dir / "spec.md"
    if spec_md.is_file():
        plan = FeaturePlan.load_markdown(spec_md)
        safe_read_ids = [
            f.tool_name
            for f in plan.tier1_features
            if f.bucket == "tier1_read" and f.permission_mode == "auto_approved"
        ][:max_read_tools]

    to_run = [t for t in ["get_device_status", *safe_read_ids] if t in tools]
    results: list[SmokeToolResult] = []
    all_ok = True

    for tname in to_run:
        tobj = tools[tname]
        try:
            res: Any = await tobj.fn()
            is_err = bool(getattr(res, "isError", False) or getattr(res, "is_error", False))
            if is_err:
                all_ok = False
                results.append(SmokeToolResult(tool_name=tname, ok=False, summary=str(res)[:200]))
            else:
                results.append(SmokeToolResult(tool_name=tname, ok=True, summary=str(res)[:160]))
        except Exception as exc:
            all_ok = False
            results.append(SmokeToolResult(tool_name=tname, ok=False, summary=f"Exception: {exc}"))

    return SmokeTestReport(ok=all_ok, bridge_name=bridge_dir.name, results=results)


def run_live_smoke_test(
    bridge_dir: Path,
    *,
    serial: str | None = None,
    max_read_tools: int = 3,
) -> SmokeTestReport:
    """Execute read-only smoke verification on the live tablet."""
    return asyncio.run(_run_smoke_async(bridge_dir, serial=serial, max_read_tools=max_read_tools))
