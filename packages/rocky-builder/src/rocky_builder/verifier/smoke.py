"""Live Read-Only Smoke Test for generated Rocky Bridges on a connected Android tablet."""

from __future__ import annotations

import asyncio
import inspect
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


def _smoke_kwargs_for_tool(tname: str, fn: Any, sample_query: str) -> dict[str, Any]:
    """Supply safe read-only sample kwargs (e.g. query) for search tools during smoke tests."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return {}
    kwargs: dict[str, Any] = {}
    if "query" in sig.parameters and (
        tname.startswith("search_") or tname.endswith("_search") or "_search_" in tname
    ):
        kwargs["query"] = sample_query
    if "max_scrolls" in sig.parameters:
        kwargs["max_scrolls"] = 0
    if "include_item_numbers" in sig.parameters:
        kwargs["include_item_numbers"] = False
    return kwargs


async def _run_smoke_async(
    bridge_dir: Path,
    *,
    serial: str | None = None,
    max_read_tools: int = 3,
    sample_query: str = "outlet",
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
        kwargs = _smoke_kwargs_for_tool(tname, tobj.fn, sample_query)
        try:
            res: Any = await tobj.fn(**kwargs)
            is_err = bool(getattr(res, "isError", False) or getattr(res, "is_error", False))
            if is_err:
                all_ok = False
                results.append(SmokeToolResult(tool_name=tname, ok=False, summary=str(res)[:200]))
                continue
            # Behavioral check: search tools must actually navigate off Home and wait past loading shimmers
            is_search = tname.startswith("search_") or tname.endswith("_search") or "_search_" in tname
            if is_search and isinstance(res, dict):
                det = str(res.get("detected_screen") or "").strip().lower()
                if det in ("home", "screen_00"):
                    all_ok = False
                    results.append(
                        SmokeToolResult(
                            tool_name=tname,
                            ok=False,
                            summary=f"Stayed on '{det}' screen without navigating to search results.",
                        )
                    )
                    continue
                raw_items = res.get("items") or res.get("products") or []
                if isinstance(raw_items, list) and raw_items:
                    blob = " ".join(str(x).lower() for x in raw_items)
                    if ("shimmer" in blob or "stay tuned" in blob) and not res.get("products"):
                        all_ok = False
                        results.append(
                            SmokeToolResult(
                                tool_name=tname,
                                ok=False,
                                summary="Returned loading shimmer placeholder before search results settled.",
                            )
                        )
                        continue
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
    sample_query: str = "outlet",
) -> SmokeTestReport:
    """Execute read-only smoke verification on the live tablet."""
    return asyncio.run(
        _run_smoke_async(
            bridge_dir,
            serial=serial,
            max_read_tools=max_read_tools,
            sample_query=sample_query,
        )
    )
