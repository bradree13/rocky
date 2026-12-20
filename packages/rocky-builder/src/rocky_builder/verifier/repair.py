"""Bounded 3-iteration self-repair loop for `rocky new --live-verify` and `rocky repair <slug>`."""

from __future__ import annotations

import sys
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader
from pydantic import BaseModel, Field
from rocky_core.device import AndroidDevice, parse_hierarchy
from rocky_core.library_loader import BridgeSpec

from ..codegen.scaffold import TEMPLATES_DIR
from ..codegen.validator import StaticBridgeValidator
from ..explorer.graph import extract_fingerprint_locators
from ..explorer.redactor import LocalPhiRedactor
from .smoke import SmokeReport, run_live_read_smoke, run_offline_pytest


class RepairReport(BaseModel):
    repaired: bool
    iterations_used: int
    changes_made: list[str] = Field(default_factory=list)
    pytest_passed: bool = False
    smoke_passed: bool = False
    remaining_errors: list[str] = Field(default_factory=list)


def _evict_cached_bridge_modules(slug: str) -> None:
    prefix = f"rocky_lib.{slug.replace('-', '_')}"
    for key in [k for k in sys.modules if k == prefix or k.startswith(f"{prefix}.")]:
        del sys.modules[key]


def _regenerate_selectors_py(bridge_dir: Path, raw_spec: dict) -> None:
    if not (bridge_dir / "selectors.py").is_file():
        return
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters['pyrepr'] = repr
    screen_selectors = {
        scr_id: cfg.get("fingerprint_selectors", [])
        for scr_id, cfg in (raw_spec.get("screens") or {}).items()
    }
    auth_shell_selectors = (raw_spec.get("auth") or {}).get("authenticated_shell_selectors", [])
    rendered = env.get_template("selectors.py.j2").render(
        display_name=raw_spec.get("display_name", raw_spec.get("slug", "App")),
        package_name=raw_spec["package_name"],
        screen_selectors=screen_selectors,
        auth_shell_selectors=auth_shell_selectors,
    )
    (bridge_dir / "selectors.py").write_text(rendered + "\n", encoding="utf-8")


def repair_bridge(
    *,
    bridge_dir: Path,
    device: AndroidDevice,
    redactor: LocalPhiRedactor | None = None,
    max_iterations: int = 3,
    run_pytest: bool = True,
) -> RepairReport:
    """Run bounded (max 3 iterations) live read-only smoke check + selector drift repair.

    If detect_screen() returns 'unknown' or a selector drifts after a Play Store update,
    captures fresh redacted XML, updates spec.yaml + selectors.py + tests/fixtures/,
    re-runs StaticBridgeValidator and pytest, and re-tests up to `max_iterations` times.
    """
    scrub = redactor or LocalPhiRedactor()
    validator = StaticBridgeValidator()
    spec_path = bridge_dir / "spec.yaml"
    changes: list[str] = []

    raw_spec = yaml.safe_load(spec_path.read_text(encoding="utf-8")) or {}
    spec = BridgeSpec.model_validate(raw_spec)
    slug = spec.slug

    last_smoke: SmokeReport | None = None
    pytest_ok = True

    for iteration in range(1, max_iterations + 1):
        _evict_cached_bridge_modules(slug)
        last_smoke = run_live_read_smoke(bridge_dir, device, redactor=scrub)
        if last_smoke.passed:
            if run_pytest:
                pytest_ok, _ = run_offline_pytest(bridge_dir)
            return RepairReport(
                repaired=bool(changes) or last_smoke.passed,
                iterations_used=iteration,
                changes_made=changes,
                pytest_passed=pytest_ok,
                smoke_passed=True,
            )

        # Inspect failing outcomes that captured redacted failure XML
        repaired_any = False
        for outcome in last_smoke.outcomes:
            if outcome.passed or not outcome.redacted_failure_xml:
                continue
            fresh_nodes = parse_hierarchy(outcome.redacted_failure_xml)
            fresh_locs = extract_fingerprint_locators(
                fresh_nodes,
                package_name=spec.package_name,
                limit=4,
            )
            if not fresh_locs:
                continue

            # Save fresh redacted fixture for regression coverage
            fixtures_dir = bridge_dir / "tests" / "fixtures"
            fixtures_dir.mkdir(parents=True, exist_ok=True)
            fix_name = f"repaired_{outcome.tool_name}_{iteration:02d}.xml"
            (fixtures_dir / fix_name).write_text(outcome.redacted_failure_xml, encoding="utf-8")

            screens = raw_spec.setdefault("screens", {})
            target_screen_id = "home_screen"
            if screens:
                # Update first screen if detect_screen failed, or tool's target screen
                target_screen_id = next(iter(screens.keys()))
                for ts in raw_spec.get("tool_specs") or []:
                    if isinstance(ts, dict) and ts.get("name") == outcome.tool_name and ts.get("target_screen"):
                        target_screen_id = str(ts["target_screen"])
                        break

            scr_entry = screens.setdefault(target_screen_id, {"archetype": "unknown"})
            scr_entry["fingerprint_selectors"] = [
                loc.model_dump(exclude_none=True) for loc in fresh_locs
            ]
            scr_fixtures = list(scr_entry.get("fixtures") or [])
            rel_fix = f"tests/fixtures/{fix_name}"
            if rel_fix not in scr_fixtures:
                scr_fixtures.append(rel_fix)
            scr_entry["fixtures"] = scr_fixtures

            spec_path.write_text(
                yaml.safe_dump(raw_spec, sort_keys=False, allow_unicode=False),
                encoding="utf-8",
            )
            _regenerate_selectors_py(bridge_dir, raw_spec)
            changes.append(
                f"Iter {iteration}: refreshed fingerprint_selectors for '{target_screen_id}' "
                f"from live XML ({fix_name})"
            )
            repaired_any = True

        if not repaired_any:
            break

        _evict_cached_bridge_modules(slug)
        val = validator.validate_directory(bridge_dir, check_mcp_schemas=True)
        if not val.passed:
            return RepairReport(
                repaired=False,
                iterations_used=iteration,
                changes_made=changes,
                pytest_passed=False,
                smoke_passed=False,
                remaining_errors=[f"{v.rule}: {v.message}" for v in val.violations],
            )

    if run_pytest:
        pytest_ok, _ = run_offline_pytest(bridge_dir)
    remaining = [
        f"{o.tool_name}: {o.error}"
        for o in (last_smoke.outcomes if last_smoke else [])
        if not o.passed
    ]
    return RepairReport(
        repaired=False,
        iterations_used=max_iterations,
        changes_made=changes,
        pytest_passed=pytest_ok,
        smoke_passed=False,
        remaining_errors=remaining,
    )
