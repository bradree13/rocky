"""Auto-generated Multi-Condition Golden Tests for Lowes (`com.lowes.android`).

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
PACKAGE_NAME = 'com.lowes.android'
MCP_NAME = 'lowes'
FORBIDDEN_IDS = frozenset([])
FIRST_TIER1_TOOL = 'get_store_overview'
FIRST_TIER2_TOOL = ''
FIRST_TIER2_BOUNDARY = ''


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
        f'<node index="0" text="Content" resource-id="{PACKAGE_NAME}:id/root" class="android.view.ViewGroup" '
        f'package="{PACKAGE_NAME}" content-desc="" clickable="false" enabled="true" password="false" bounds="[0,40][800,1220]" />'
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
        f'<node index="0" text="Home" resource-id="{PACKAGE_NAME}:id/tab_home" class="android.view.ViewGroup" '
        f'package="{PACKAGE_NAME}" content-desc="Home" clickable="true" enabled="true" password="false" bounds="[0,1150][200,1240]" />'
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
        assert tname not in FORBIDDEN_IDS, f"Forbidden tool {tname} MUST NOT be registered!"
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
        f'<node index="0" text="Order Total: $62.40" resource-id="{PACKAGE_NAME}:id/total" '
        f'class="android.widget.TextView" package="{PACKAGE_NAME}" content-desc="" '
        f'clickable="false" enabled="true" password="false" bounds="[40,200][760,260]" />'
        f'<node index="1" text="{FIRST_TIER2_BOUNDARY}" resource-id="{PACKAGE_NAME}:id/commit_btn" '
        f'class="android.widget.Button" package="{PACKAGE_NAME}" content-desc="{FIRST_TIER2_BOUNDARY}" '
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


def test_detect_screen_and_top_search_bar_across_fixtures() -> None:
    mod = load_bridge_module(BRIDGE_DIR)
    selectors = mod.selectors if hasattr(mod, "selectors") else __import__("library.lowes.selectors", fromlist=["*"])

    expected = {
        "screen_00.xml": "home",
        "screen_01.xml": "search_input",
        "screen_02.xml": "product_detail",
        "screen_03.xml": "product_detail",
        "screen_04_search_results.xml": "search_results",
        "screen_05_pdp_top.xml": "product_detail",
        "screen_06_cart.xml": "cart",
    }
    for fname, exp_screen in expected.items():
        fx = FIXTURES_DIR / fname
        if not fx.is_file():
            continue
        nodes = parse_hierarchy(fx.read_text(encoding="utf-8"))
        assert mod.detect_screen(nodes, PACKAGE_NAME) == exp_screen
        if exp_screen != "cart":
            bar = selectors.find_top_search_bar(nodes)
            assert bar is not None, f"Expected top search bar / search icon on {fname}"
            assert bar.short_id != "chatbot_chat_input_text_field"
            assert bar.bounds[1] < 250


def test_parse_cart_summary_fixture() -> None:
    from library.lowes.flows.tier1_safe import parse_cart_summary

    nodes = parse_hierarchy((FIXTURES_DIR / "screen_06_cart.xml").read_text(encoding="utf-8"))
    summary = parse_cart_summary(nodes)
    assert summary["empty"] is False
    assert summary["store"] == "Sonora Lowe's"
    assert summary["item_count"] == 2
    assert summary["subtotal"] == "$14.26"
    assert summary["subtotal_usd"] == 14.26
    assert summary["estimated_tax"] == "Calculated at Checkout"
    assert summary["estimated_total"] == "$14.26"
    assert summary["estimated_total_usd"] == 14.26
    assert len(summary["cart_items"]) == 1
    ci = summary["cart_items"][0]
    assert "Eaton 15 -Amp" in ci["title"]
    assert ci["quantity"] == 2
    assert ci["line_total"] == "$14.26"
    assert ci["unit_price_usd"] == 7.13
    assert "Sonora Lowe's" in ci["fulfillment"]


def test_parse_search_results_fixture() -> None:
    from library.lowes.flows.tier1_safe import parse_search_results

    fx = FIXTURES_DIR / "screen_04_search_results.xml"
    nodes = parse_hierarchy(fx.read_text(encoding="utf-8"))
    parsed = parse_search_results(nodes)
    assert parsed["store"] == "Sonora Lowe's"
    assert parsed["total_results"] == 469
    products = parsed["products"]
    assert len(products) >= 3

    first = products[0]
    assert "Eaton 15 -Amp" in first["title"]
    assert first["price"] == "$7.13"
    assert first["price_usd"] == 7.13
    assert first["in_stock"] is True
    assert first["stock_count"] == 34
    assert first["aisle"] == "Aisle 10"
    assert first["bay"] == "Bay 5"
    assert first["location"] == "Aisle 10, Bay 5"

    second = products[1]
    assert second["price"] == "$0.98"
    assert second["stock_count"] == 311


def test_parse_product_details_fixtures() -> None:
    from library.lowes.flows.tier1_safe import parse_product_details

    top_nodes = parse_hierarchy((FIXTURES_DIR / "screen_05_pdp_top.xml").read_text(encoding="utf-8"))
    top = parse_product_details(top_nodes)
    assert top["brand"] == "Eaton"
    assert "15 -Amp" in top["title"]
    assert top["item_number"] == "72604"
    assert top["model_number"] == "270W-10-LW"
    assert top["price"] == "$7.13"
    assert top["price_usd"] == 7.13
    assert "Aisle 10" in top["location"]

    mid_nodes = parse_hierarchy((FIXTURES_DIR / "screen_03.xml").read_text(encoding="utf-8"))
    mid = parse_product_details(mid_nodes)
    assert mid["store"] == "Sonora Lowe's"
    assert mid["in_stock"] is True
    assert mid["stock_count"] == 1000
    assert "1,000 available" in mid["pickup"]

    from library.lowes.flows.tier1_safe import _infer_in_stock, _parse_stock_count

    assert _parse_stock_count("Tomorrow | 34 in stock | FREE") == 34
    assert _infer_in_stock("Tomorrow | 34 in stock | FREE") is True
    assert _infer_in_stock("Out of stock") is False


@pytest.mark.asyncio
async def test_search_products_tool_flow_and_validation(tmp_path: Path) -> None:
    mod = load_bridge_module(BRIDGE_DIR)
    home_xml = (FIXTURES_DIR / "screen_00.xml").read_text(encoding="utf-8")
    search_in_xml = (FIXTURES_DIR / "screen_01.xml").read_text(encoding="utf-8")
    results_xml = (FIXTURES_DIR / "screen_04_search_results.xml").read_text(encoding="utf-8")

    state = {"xml": home_xml}
    dev = MagicMock()
    dev.package_name = PACKAGE_NAME
    dev.serial = "GOLDEN_MOCK"
    dev.resolved_serial.return_value = "GOLDEN_MOCK"
    dev.current_app.return_value = (PACKAGE_NAME, ".HomeActivity")
    dev.screen_size.return_value = (800, 1280)
    dev.dump_nodes.side_effect = lambda: parse_hierarchy(state["xml"])

    def _tap_node(node, pause=0.6):
        if state["xml"] == home_xml:
            state["xml"] = search_in_xml

    def _press_enter(pause=0.5):
        state["xml"] = results_xml

    dev.tap_node.side_effect = _tap_node
    dev.press_enter.side_effect = _press_enter

    pol_path = tmp_path / "policies.yaml"
    app = mod.create_bridge_app(device=dev, policies_path=pol_path)
    tools = dict(getattr(app.mcp, "_tool_manager")._tools)

    # Empty query must fail cleanly with is_error=True
    bad = await tools["search_products"].fn(query="   ")
    assert getattr(bad, "isError", False) or getattr(bad, "is_error", False)

    # Valid query taps search bar, types text, presses Enter, and parses results (fast path without PDP enrichment)
    res = await tools["search_products"].fn(
        query="15 Amp outlet",
        limit=5,
        max_scrolls=0,
        include_item_numbers=False,
    )
    assert isinstance(res, dict)
    assert res["ok"] is True
    assert res["store"] == "Sonora Lowe's"
    assert res["total_results"] == 469
    assert len(res["products"]) >= 3
    dev.set_field_text.assert_called_once()
    assert dev.set_field_text.call_args[0][1] == "15 Amp outlet"
    dev.press_enter.assert_called_once()


@pytest.mark.asyncio
async def test_search_products_enriches_item_and_model_numbers(tmp_path: Path) -> None:
    mod = load_bridge_module(BRIDGE_DIR)
    home_xml = (FIXTURES_DIR / "screen_00.xml").read_text(encoding="utf-8")
    search_in_xml = (FIXTURES_DIR / "screen_01.xml").read_text(encoding="utf-8")
    results_xml = (FIXTURES_DIR / "screen_04_search_results.xml").read_text(encoding="utf-8")
    pdp_top_xml = (FIXTURES_DIR / "screen_05_pdp_top.xml").read_text(encoding="utf-8")

    state = {"xml": home_xml}
    dev = MagicMock()
    dev.package_name = PACKAGE_NAME
    dev.serial = "GOLDEN_MOCK"
    dev.resolved_serial.return_value = "GOLDEN_MOCK"
    dev.current_app.return_value = (PACKAGE_NAME, ".HomeActivity")
    dev.screen_size.return_value = (800, 1280)
    dev.dump_nodes.side_effect = lambda: parse_hierarchy(state["xml"])

    def _tap_node(node, pause=0.6):
        if state["xml"] == home_xml:
            state["xml"] = search_in_xml
        elif state["xml"] == results_xml:
            state["xml"] = pdp_top_xml

    def _press_enter(pause=0.5):
        state["xml"] = results_xml

    def _press_back(pause=0.6):
        if state["xml"] == pdp_top_xml:
            state["xml"] = results_xml

    dev.tap_node.side_effect = _tap_node
    dev.press_enter.side_effect = _press_enter
    dev.press_back.side_effect = _press_back

    app = mod.create_bridge_app(device=dev, policies_path=tmp_path / "policies.yaml")
    tools = dict(getattr(app.mcp, "_tool_manager")._tools)

    res = await tools["search_products"].fn(
        query="15 Amp outlet",
        limit=3,
        max_scrolls=0,
        include_item_numbers=True,
        detail_limit=1,
    )
    assert isinstance(res, dict) and res["ok"] is True
    first = res["products"][0]
    assert first["item_number"] == "72604"
    assert first["model_number"] == "270W-10-LW"
    assert first["brand"] == "Eaton"
    assert first["price"] == "$7.13"
    assert first["stock_count"] == 34
    dev.press_back.assert_called_once()


def test_pdp_cart_controls_locators() -> None:
    from library.lowes.selectors import (
        find_add_to_cart_button,
        find_fulfillment_option,
        find_pdp_quantity_controls,
    )

    mid_nodes = parse_hierarchy((FIXTURES_DIR / "screen_03.xml").read_text(encoding="utf-8"))
    pickup_btn = find_fulfillment_option(mid_nodes, "pickup")
    shipping_btn = find_fulfillment_option(mid_nodes, "shipping")
    assert pickup_btn is not None and pickup_btn.clickable
    assert shipping_btn is not None and shipping_btn.clickable
    assert pickup_btn.bounds[0] < shipping_btn.bounds[0]

    minus_btn, qty_input, plus_btn = find_pdp_quantity_controls(mid_nodes)
    assert minus_btn is not None and qty_input is not None and plus_btn is not None
    assert qty_input.text == "1"
    assert minus_btn.center[0] < qty_input.bounds[0]
    assert plus_btn.center[0] > qty_input.bounds[2]

    add_btn = find_add_to_cart_button(mid_nodes)
    assert add_btn is not None and add_btn.clickable


@pytest.mark.asyncio
async def test_add_to_cart_for_pickup_by_item_number_and_quantity(tmp_path: Path) -> None:
    mod = load_bridge_module(BRIDGE_DIR)
    home_xml = (FIXTURES_DIR / "screen_00.xml").read_text(encoding="utf-8")
    search_in_xml = (FIXTURES_DIR / "screen_01.xml").read_text(encoding="utf-8")
    pdp_top_xml = (FIXTURES_DIR / "screen_05_pdp_top.xml").read_text(encoding="utf-8")
    pdp_mid_xml = (FIXTURES_DIR / "screen_03.xml").read_text(encoding="utf-8")

    state = {"xml": home_xml, "qty": 1, "tapped_pickup": False, "tapped_add": False}
    dev = MagicMock()
    dev.package_name = PACKAGE_NAME
    dev.serial = "GOLDEN_MOCK"
    dev.resolved_serial.return_value = "GOLDEN_MOCK"
    dev.current_app.return_value = (PACKAGE_NAME, ".HomeActivity")
    dev.screen_size.return_value = (800, 1280)

    def _current_xml() -> str:
        xml = state["xml"]
        if state["qty"] != 1 and 'text="1"' in xml:
            xml = xml.replace(
                'text="1" resource-id="" class="android.widget.EditText"',
                f'text="{state["qty"]}" resource-id="" class="android.widget.EditText"',
            )
        return xml

    dev.dump_nodes.side_effect = lambda: parse_hierarchy(_current_xml())

    def _tap_node(node, pause=0.6):
        if state["xml"] == home_xml:
            state["xml"] = search_in_xml
        elif state["xml"] == pdp_mid_xml:
            if node.bounds == (8, 476, 396, 594):
                state["tapped_pickup"] = True
            elif node.bounds == (344, 1080, 392, 1128):
                state["qty"] += 1
            elif node.bounds == (400, 1080, 790, 1128):
                state["tapped_add"] = True

    def _press_enter(pause=0.5):
        state["xml"] = pdp_top_xml

    def _swipe(*args, **kwargs):
        state["xml"] = pdp_mid_xml

    dev.tap_node.side_effect = _tap_node
    dev.press_enter.side_effect = _press_enter
    dev.swipe.side_effect = _swipe

    app = mod.create_bridge_app(device=dev, policies_path=tmp_path / "policies.yaml")
    tools = dict(getattr(app.mcp, "_tool_manager")._tools)

    # Invalid quantity fails cleanly
    bad_qty = await tools["add_to_cart_for_pickup"].fn(item_number="72604", quantity=0)
    assert getattr(bad_qty, "isError", False) or getattr(bad_qty, "is_error", False)

    # Mismatched item_number fails safely without adding to cart
    wrong = await tools["add_to_cart_for_pickup"].fn(item_number="999999", quantity=2)
    assert getattr(wrong, "isError", False) or getattr(wrong, "is_error", False)
    assert state["tapped_add"] is False

    # Reset to Home and add 4 of Item #72604 for pickup
    state["xml"] = home_xml
    res = await tools["add_to_cart_for_pickup"].fn(item_number="Item #72604", quantity=4)
    assert isinstance(res, dict)
    assert res["ok"] is True
    assert res["added"] is True
    assert res["fulfillment"] == "pickup"
    assert res["quantity"] == 4
    assert res["product"]["item_number"] == "72604"
    assert res["product"]["model_number"] == "270W-10-LW"
    assert state["tapped_pickup"] is True
    assert state["qty"] == 4
    assert state["tapped_add"] is True


@pytest.mark.asyncio
async def test_get_product_details_tool_flow_and_validation(tmp_path: Path) -> None:
    mod = load_bridge_module(BRIDGE_DIR)
    results_xml = (FIXTURES_DIR / "screen_04_search_results.xml").read_text(encoding="utf-8")
    pdp_top_xml = (FIXTURES_DIR / "screen_05_pdp_top.xml").read_text(encoding="utf-8")
    pdp_mid_xml = (FIXTURES_DIR / "screen_03.xml").read_text(encoding="utf-8")

    state = {"xml": results_xml}
    dev = MagicMock()
    dev.package_name = PACKAGE_NAME
    dev.serial = "GOLDEN_MOCK"
    dev.resolved_serial.return_value = "GOLDEN_MOCK"
    dev.current_app.return_value = (PACKAGE_NAME, ".SearchActivity")
    dev.screen_size.return_value = (800, 1280)
    dev.dump_nodes.side_effect = lambda: parse_hierarchy(state["xml"])

    def _tap_node(node, pause=0.6):
        state["xml"] = pdp_top_xml

    def _swipe(*args, **kwargs):
        state["xml"] = pdp_mid_xml

    dev.tap_node.side_effect = _tap_node
    dev.swipe.side_effect = _swipe

    pol_path = tmp_path / "policies.yaml"
    app = mod.create_bridge_app(device=dev, policies_path=pol_path)
    tools = dict(getattr(app.mcp, "_tool_manager")._tools)

    bad = await tools["get_product_details"].fn(index=-1)
    assert getattr(bad, "isError", False) or getattr(bad, "is_error", False)

    res = await tools["get_product_details"].fn(query="", index=0, max_scrolls=1)
    assert isinstance(res, dict)
    assert res["ok"] is True
    product = res["product"]
    assert product["item_number"] == "72604"
    assert product["model_number"] == "270W-10-LW"
    assert product["price"] == "$7.13"
    assert product["store"] == "Sonora Lowe's"
    assert product["in_stock"] is True

