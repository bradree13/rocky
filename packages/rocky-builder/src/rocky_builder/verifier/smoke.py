"""Offline pytest runner and live read-only smoke verification runner."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import yaml
from pydantic import BaseModel, Field
from rocky_core.device import AndroidDevice
from rocky_core.gateway import _instantiate_bridge
from rocky_core.library_loader import BridgeSpec, DiscoveredBridge

from ..explorer.redactor import LocalPhiRedactor


class SmokeToolOutcome(BaseModel):
    tool_name: str
    passed: bool
    detected_screen: str = "unknown"
    error: str | None = None
    redacted_failure_xml: str | None = None


class SmokeReport(BaseModel):
    passed: bool
    outcomes: list[SmokeToolOutcome] = Field(default_factory=list)


def run_offline_pytest(bridge_dir: Path) -> tuple[bool, str]:
    """Run pytest on a generated bridge's golden test suite."""
    tests_dir = bridge_dir / "tests"
    if not tests_dir.is_dir():
        return True, "No tests directory present."
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", str(tests_dir)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    return proc.returncode == 0, output


def run_live_read_smoke(
    bridge_dir: Path,
    device: AndroidDevice,
    *,
    redactor: LocalPhiRedactor | None = None,
) -> SmokeReport:
    """Execute READ-only tools live against a connected device (strictly skips WRITE tools)."""
    scrub = redactor or LocalPhiRedactor()
    raw_spec = yaml.safe_load((bridge_dir / "spec.yaml").read_text(encoding="utf-8")) or {}
    spec = BridgeSpec.model_validate(raw_spec)
    bridge = DiscoveredBridge(spec=spec, directory=bridge_dir, source="user_overlay")
    app_obj = _instantiate_bridge(bridge, device=device)

    # Inject caller's device instance (enables both live devices and mock smoke testing!)
    app_obj.device = device
    detect_screen = app_obj.detect_screen

    read_tool_specs = [
        ts
        for ts in (raw_spec.get("tool_specs") or [])
        if isinstance(ts, dict) and ts.get("mode", "read") == "read"
    ]
    outcomes: list[SmokeToolOutcome] = []

    # 1. Verify current screen detection against live device
    pkg, _ = device.current_app()
    raw_xml = device.dump_xml()
    nodes = device.dump_nodes()
    cur_screen = detect_screen(nodes, pkg)
    if cur_screen == "unknown":
        outcomes.append(
            SmokeToolOutcome(
                tool_name="detect_screen",
                passed=False,
                detected_screen=cur_screen,
                error="detect_screen() returned 'unknown' on live device hierarchy.",
                redacted_failure_xml=scrub.redact_xml(raw_xml),
            )
        )
    else:
        outcomes.append(
            SmokeToolOutcome(
                tool_name="detect_screen",
                passed=True,
                detected_screen=cur_screen,
            )
        )

    # 2. Verify each declared READ tool executes without crashing or returning is_error
    mcp_srv = app_obj.mcp if hasattr(app_obj, "mcp") else app_obj
    for ts in read_tool_specs:
        tname = str(ts["name"])
        try:
            res = asyncio.run(mcp_srv.call_tool(tname, {}))
            is_err = bool(getattr(res, "is_error", False) or getattr(res, "isError", False))
            if is_err:
                outcomes.append(
                    SmokeToolOutcome(
                        tool_name=tname,
                        passed=False,
                        detected_screen=cur_screen,
                        error=f"Tool '{tname}' returned is_error=True: {res}",
                        redacted_failure_xml=scrub.redact_xml(device.dump_xml()),
                    )
                )
            else:
                outcomes.append(
                    SmokeToolOutcome(
                        tool_name=tname,
                        passed=True,
                        detected_screen=cur_screen,
                    )
                )
        except Exception as exc:
            outcomes.append(
                SmokeToolOutcome(
                    tool_name=tname,
                    passed=False,
                    detected_screen=cur_screen,
                    error=str(exc),
                    redacted_failure_xml=scrub.redact_xml(device.dump_xml()),
                )
            )

    return SmokeReport(
        passed=all(o.passed for o in outcomes),
        outcomes=outcomes,
    )
