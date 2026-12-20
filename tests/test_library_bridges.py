"""Regression tests for the 3 migrated Phase 1 bridges (including Android 16 800x1280 tablet tests)."""

from __future__ import annotations

from rocky_core.device import UiNode
from rocky_core.library_loader import discover_bridges, ensure_bridge_package


def _node(
    *,
    pkg: str,
    cls: str = "android.widget.TextView",
    rid: str = "",
    text: str = "",
    desc: str = "",
    clickable: bool = False,
    bounds: tuple[int, int, int, int] = (0, 200, 760, 250),
) -> UiNode:
    return UiNode(
        package=pkg,
        class_name=cls,
        resource_id=rid,
        text=text,
        content_desc=desc,
        hint="",
        clickable=clickable,
        focusable=clickable,
        focused=False,
        enabled=True,
        selected=False,
        password=False,
        scrollable=False,
        bounds=bounds,
    )


def _load_sub(slug: str, submod: str):
    bridges = discover_bridges()
    full_pkg = ensure_bridge_package(bridges[slug])
    import importlib

    return importlib.import_module(f"{full_pkg}.{submod}")


def test_dignity_health_800x1280_tablet_results_and_taskbar_filter() -> None:
    """Verifies boucher's critical Android 16 tablet fixes: dynamic lab result widths & taskbar filtering."""
    sel = _load_sub("dignity-health", "selectors")
    res_mod = _load_sub("dignity-health", "flows.results")
    otp_mod = _load_sub("dignity-health", "gmail_otp")
    pkg = "org.dignityhealth.healthelife.chw_ca.play"

    # 1. Launcher taskbar must NOT mask a loading screen or pollute menu items
    loading_with_taskbar = [
        _node(pkg="com.android.systemui", text="14:05", bounds=(0, 0, 800, 36)),
        _node(pkg="com.android.launcher3", text="Chrome", bounds=(50, 1200, 150, 1280)),
        _node(pkg="com.sec.android.app.launcher", text="Files", bounds=(160, 1200, 260, 1280)),
    ]
    assert sel.detect_screen(loading_with_taskbar, pkg) == "loading"
    assert sel.extract_menu_items(loading_with_taskbar) == []

    # 2. 800x1280 tablet lab results (previously failed because legacy boucher hardcoded width >= 1200!)
    tablet_results_nodes = [
        _node(pkg="com.android.launcher3", text="Home", bounds=(10, 1210, 90, 1280)),
        _node(pkg=pkg, cls="android.view.ViewGroup", rid=f"{pkg}:id/toolbar", bounds=(0, 36, 800, 100)),
        _node(pkg=pkg, text="Results", bounds=(24, 48, 300, 90)),
        _node(pkg=pkg, text="Chemistry", bounds=(24, 150, 740, 195)),
        _node(pkg=pkg, text="Hemoglobin A1c", bounds=(24, 210, 420, 250)),
        _node(pkg=pkg, cls="android.view.View", desc="Learn more about this", clickable=True, bounds=(430, 210, 490, 250)),
        _node(pkg=pkg, text="5.4 %", bounds=(24, 260, 300, 295)),
        _node(pkg=pkg, text="Date:", bounds=(24, 305, 110, 335)),
        _node(pkg=pkg, text="12/10/2026", bounds=(120, 305, 320, 335)),
    ]
    assert sel.detect_screen(tablet_results_nodes, pkg) == "results"
    parsed, category = res_mod.parse_results_from_nodes(tablet_results_nodes)
    assert category == "Chemistry"
    assert len(parsed) == 1
    assert parsed[0].name == "Hemoglobin A1c"
    assert parsed[0].value == "5.4 %"
    assert parsed[0].category == "Chemistry"

    # 3. Shared Gmail OTP parser
    assert otp_mod.extract_verification_code("Your verification code:\n\n232249\n") == "232249"


def test_google_voice_800x1280_tablet_compose_header_and_24h_timestamps() -> None:
    gv_sel = _load_sub("google-voice", "selectors")
    gv_msg = _load_sub("google-voice", "flows.messaging")
    pkg = gv_sel.GOOGLE_VOICE_PACKAGE

    # Reverse XML order as emitted by Jetpack Compose on 800x1280 Android 16 tablets
    nodes = [
        _node(pkg=pkg, text="849201 is your Amazon code", bounds=(40, 320, 620, 370)),
        _node(pkg=pkg, text="14:11", bounds=(300, 270, 460, 300)),
        _node(pkg=pkg, cls="android.widget.EditText", text="Text message", bounds=(80, 1180, 650, 1240)),
        _node(pkg=pkg, text="98626", bounds=(96, 48, 300, 88)),
        _node(pkg=pkg, cls="android.widget.ImageButton", desc="Navigate up", clickable=True, bounds=(8, 40, 80, 96)),
    ]
    assert gv_sel.detect_screen(nodes, pkg) == "message_thread"
    title, msgs = gv_msg.parse_chat_messages_from_nodes(nodes)
    assert title == "98626"
    assert len(msgs) == 1
    assert "849201" in msgs[0].body
    assert msgs[0].timestamp == "14:11"


def test_amazon_pharmacy_tablet_unsupported_banner_and_dynamic_bounds() -> None:
    ap_sel = _load_sub("amazon-pharmacy", "selectors")
    pkg = ap_sel.AMAZON_PACKAGE

    banner_nodes = [
        _node(
            pkg=pkg,
            text="Amazon Pharmacy is not yet supported on tablet devices.",
            bounds=(40, 300, 760, 420),
        )
    ]
    assert ap_sel.detect_screen(banner_nodes, pkg) == "amazon_tablet_unsupported"

    wv_nodes = [
        _node(pkg=pkg, cls="android.webkit.WebView", bounds=(0, 112, 800, 1170)),
        _node(pkg=pkg, cls="android.widget.Button", text="B Brad", clickable=True, bounds=(16, 130, 160, 180)),
    ]
    assert ap_sel.webview_viewport_bounds(wv_nodes) == (112, 1170)
    assert ap_sel.extract_signed_in_user(wv_nodes) == "Brad"
