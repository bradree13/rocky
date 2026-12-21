"""Multi-condition Golden `pytest` Suite Generator for every generated Rocky Bridge."""

from __future__ import annotations

import re
from pathlib import Path

from ..discovery.models import FeaturePlan


def render_golden_test_py(plan: FeaturePlan, *, include_tier2: bool = True) -> str:
    first_tool = plan.tier1_features[0].tool_name if plan.tier1_features else ""
    first_tier2 = (
        plan.tier2_features[0].tool_name if (include_tier2 and plan.tier2_features) else ""
    )
    first_tier2_boundary = (
        (plan.tier2_features[0].boundary_label or "Confirm")
        if (include_tier2 and plan.tier2_features)
        else ""
    )
    return f'''"""Auto-generated Multi-Condition Golden Tests for {plan.app_label} (`{plan.package_name}`).

Verifies:
1. All PHI-redacted discovery fixtures parse cleanly & detect screens.
2. Android 16 launcher taskbar noise (`com.android.launcher3`) is stripped cleanly.
3. Cross-resolution viewport scaling (800x1280 tablet & 1080x2400 phone) works without hardcoded pixels.
4. 12-hour and 24-hour system clock freshness compatibility.
5. Every registered MCP tool exposes a flat JSON schema & ZERO forbidden tools are exposed.
6. Runtime server-side `policies.yaml` enforcement denies any dynamically forbidden tool (`is_error=True`).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from rocky_core.device import parse_hierarchy
from rocky_core.library_loader import load_bridge_module
from rocky_core.mcp_app import validate_flat_tool_schema
from rocky_core.policies import RockyPoliciesConfig, Tier2FeaturePolicy
from rocky_core.time_utils import is_timestamp_fresh
from rocky_core.viewport import ViewportMetrics, app_nodes

BRIDGE_DIR = Path(__file__).resolve().parent.parent
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
PACKAGE_NAME = {plan.package_name!r}
MCP_NAME = {plan.mcp_name!r}
FORBIDDEN_IDS = frozenset({sorted([f.feature_id for f in plan.forbidden_features])!r})
FIRST_TIER1_TOOL = {first_tool!r}
FIRST_TIER2_TOOL = {first_tier2!r}
FIRST_TIER2_BOUNDARY = {first_tier2_boundary!r}


def _make_mock_device(xml_text: str) -> MagicMock:
    dev = MagicMock()
    dev.package_name = PACKAGE_NAME
    dev.serial = "GOLDEN_MOCK"
    dev.resolved_serial.return_value = "GOLDEN_MOCK"
    dev.current_app.return_value = (PACKAGE_NAME, ".MainActivity")
    dev.dump_xml.return_value = xml_text
    dev.dump_nodes.side_effect = lambda: parse_hierarchy(xml_text)
    return dev


def test_golden_fixtures_parse_with_android16_taskbar_noise() -> None:
    mod = load_bridge_module(BRIDGE_DIR)
    fixtures = sorted(FIXTURES_DIR.glob("*.xml"))
    if not fixtures:
        pytest.skip("No discovery fixtures copied yet.")

    taskbar_node = (
        '<node index="99" text="TaskbarDock" resource-id="com.android.launcher3:id/hotseat" '
        'class="android.view.ViewGroup" package="com.android.launcher3" content-desc="Home Dock" '
        'clickable="true" enabled="true" password="false" bounds="[0,1200][800,1280]" />'
    )
    for fx in fixtures:
        raw = fx.read_text(encoding="utf-8")
        noisy = raw.replace("</hierarchy>", taskbar_node + "</hierarchy>")
        nodes = parse_hierarchy(noisy)
        # Taskbar node MUST be stripped by app_nodes()
        filtered = app_nodes(nodes, PACKAGE_NAME)
        assert all(n.package != "com.android.launcher3" for n in filtered)
        screen = mod.detect_screen(nodes, PACKAGE_NAME)
        assert isinstance(screen, str) and len(screen) > 0


def test_cross_resolution_viewport_and_12h_24h_clocks() -> None:
    # 800x1280 tablet vs 1080x2400 phone
    tablet_xml = (
        "<?xml version='1.0' encoding='UTF-8'?><hierarchy rotation='0'>"
        f'<node index="0" text="Content" resource-id="{{PACKAGE_NAME}}:id/root" class="android.view.ViewGroup" '
        f'package="{{PACKAGE_NAME}}" content-desc="" clickable="false" enabled="true" password="false" bounds="[0,40][800,1220]" />'
        "</hierarchy>"
    )
    phone_xml = tablet_xml.replace("[0,40][800,1220]", "[0,96][1080,2310]")

    vp_tab = ViewportMetrics.from_nodes(parse_hierarchy(tablet_xml), package_name=PACKAGE_NAME)
    vp_phn = ViewportMetrics.from_nodes(parse_hierarchy(phone_xml), package_name=PACKAGE_NAME)
    assert vp_tab.screen_width == 800 and vp_phn.screen_width == 1080

    req = datetime(2026, 12, 20, 16, 30, 0)
    assert is_timestamp_fresh("16:30", req)
    assert is_timestamp_fresh("4:30 PM", req)
    assert not is_timestamp_fresh("16:29", req)


def test_mcp_schemas_flat_and_zero_forbidden_tools_exposed(tmp_path: Path) -> None:
    mod = load_bridge_module(BRIDGE_DIR)
    sample_xml = (
        "<?xml version='1.0' encoding='UTF-8'?><hierarchy rotation='0'>"
        f'<node index="0" text="Home" resource-id="{{PACKAGE_NAME}}:id/tab_home" class="android.view.ViewGroup" '
        f'package="{{PACKAGE_NAME}}" content-desc="Home" clickable="true" enabled="true" password="false" bounds="[0,1150][200,1240]" />'
        "</hierarchy>"
    )
    pol_path = tmp_path / "policies.yaml"
    app = mod.create_bridge_app(device=_make_mock_device(sample_xml), policies_path=pol_path)

    tm = getattr(app.mcp, "_tool_manager", None)
    assert tm is not None and hasattr(tm, "_tools")
    tools = dict(tm._tools)
    assert "get_device_status" in tools
    assert "login" in tools

    for tname, tobj in tools.items():
        assert tname not in FORBIDDEN_IDS, f"Forbidden tool {{tname}} MUST NOT be registered!"
        schema = getattr(tobj, "parameters", None) or getattr(tobj, "input_schema", None)
        if isinstance(schema, dict):
            assert validate_flat_tool_schema(schema, tool_name=tname) == []


@pytest.mark.asyncio
async def test_runtime_policy_blocks_dynamically_forbidden_tool(tmp_path: Path) -> None:
    if not FIRST_TIER1_TOOL:
        pytest.skip("No Tier 1 tools configured.")
    mod = load_bridge_module(BRIDGE_DIR)
    pol_path = tmp_path / "policies.yaml"
    pols = RockyPoliciesConfig()
    pols.set_feature_policy(
        package_name=PACKAGE_NAME,
        feature_id=FIRST_TIER1_TOOL,
        policy=Tier2FeaturePolicy(mode="forbidden", approval_timing="none"),
    )
    pols.save(pol_path)

    sample_xml = "<?xml version='1.0' encoding='UTF-8'?><hierarchy rotation='0'></hierarchy>"
    app = mod.create_bridge_app(device=_make_mock_device(sample_xml), policies_path=pol_path)
    tm = getattr(app.mcp, "_tool_manager")
    tool = tm._tools[FIRST_TIER1_TOOL]
    res = await tool.fn()
    assert getattr(res, "isError", False) or getattr(res, "is_error", False)


@pytest.mark.asyncio
async def test_tier2_server_side_gate_stages_approves_blocks_replay_and_drift(tmp_path: Path) -> None:
    if not FIRST_TIER2_TOOL:
        pytest.skip("No Tier 2 tools configured.")
    mod = load_bridge_module(BRIDGE_DIR)
    pol_path = tmp_path / "policies.yaml"
    ledger_path = tmp_path / "ledger.json"

    boundary_xml = (
        "<?xml version='1.0' encoding='UTF-8'?><hierarchy rotation='0'>"
        f'<node index="0" text="Order Total: $62.40" resource-id="{{PACKAGE_NAME}}:id/total" '
        f'class="android.widget.TextView" package="{{PACKAGE_NAME}}" content-desc="" '
        f'clickable="false" enabled="true" password="false" bounds="[40,200][760,260]" />'
        f'<node index="1" text="{{FIRST_TIER2_BOUNDARY}}" resource-id="{{PACKAGE_NAME}}:id/commit_btn" '
        f'class="android.widget.Button" package="{{PACKAGE_NAME}}" content-desc="{{FIRST_TIER2_BOUNDARY}}" '
        f'clickable="true" enabled="true" password="false" bounds="[40,900][760,980]" />'
        "</hierarchy>"
    )
    dev = _make_mock_device(boundary_xml)
    app = mod.create_bridge_app(device=dev, policies_path=pol_path, ledger_path=ledger_path)
    tools = dict(getattr(app.mcp, "_tool_manager")._tools)
    assert "approve_pending_action" in tools
    assert "cancel_pending_action" in tools
    assert "list_pending_approvals" in tools

    # 1. Fail-closed default MUST stage and NEVER tap the commit boundary button
    staged = await tools[FIRST_TIER2_TOOL].fn()
    assert isinstance(staged, dict)
    assert staged["status"] == "awaiting_user_approval"
    assert staged["approval_id"].startswith("apr_")

    # 2. Screen drift before approval MUST fail with is_error=True
    drifted_xml = boundary_xml.replace("$62.40", "$99.99")
    dev.dump_nodes.side_effect = lambda: parse_hierarchy(drifted_xml)
    drift_res = await tools["approve_pending_action"].fn(approval_id=staged["approval_id"])
    assert getattr(drift_res, "isError", False) or getattr(drift_res, "is_error", False)

    # 3. Restore matching screen -> approve succeeds ONCE
    dev.dump_nodes.side_effect = lambda: parse_hierarchy(boundary_xml)
    committed = await tools["approve_pending_action"].fn(approval_id=staged["approval_id"])
    assert isinstance(committed, dict)
    assert committed["status"] == "executed"

    # 4. Replay with same single-use approval_id MUST fail
    replay = await tools["approve_pending_action"].fn(approval_id=staged["approval_id"])
    assert getattr(replay, "isError", False) or getattr(replay, "is_error", False)

    # 5. Pre-approval over-limit MUST escalate; under-limit MUST execute
    pols = RockyPoliciesConfig()
    pols.set_feature_policy(
        package_name=PACKAGE_NAME,
        feature_id=FIRST_TIER2_TOOL,
        policy=Tier2FeaturePolicy(
            mode="pre_approved_with_limits",
            approval_timing="prior",
            max_order_total_usd=35.00,
            max_executions_per_day=5,
            require_intervention_if_exceeded=True,
        ),
    )
    pols.save(pol_path)
    over = await tools[FIRST_TIER2_TOOL].fn()
    assert isinstance(over, dict) and over["status"] == "awaiting_user_approval"

    cheap_xml = boundary_xml.replace("$62.40", "$18.00")
    dev.dump_nodes.side_effect = lambda: parse_hierarchy(cheap_xml)
    under = await tools[FIRST_TIER2_TOOL].fn()
    assert isinstance(under, dict) and under["status"] == "executed"
'''


def write_golden_test_suite(
    *,
    bridge_dir: Path,
    plan: FeaturePlan,
    include_tier2: bool = True,
) -> Path:
    tests_dir = bridge_dir / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    safe_slug = re.sub(r"[^a-z0-9_]+", "_", plan.mcp_name.lower()).strip("_") or "bridge"
    legacy_file = tests_dir / "test_bridge_golden.py"
    if legacy_file.is_file():
        legacy_file.unlink()
    test_file = tests_dir / f"test_{safe_slug}_golden.py"
    test_file.write_text(render_golden_test_py(plan, include_tier2=include_tier2), encoding="utf-8")
    return test_file
