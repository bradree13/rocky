"""Unit tests for rocky-core ViewportMetrics, Android 16 taskbar filter, and 12h/24h time utils."""

from __future__ import annotations

from datetime import datetime

from rocky_core.device import UiNode, parse_hierarchy
from rocky_core.time_utils import is_timestamp_fresh, parse_display_date, parse_user_date
from rocky_core.viewport import (
    ViewportMetrics,
    app_nodes,
    filter_non_system_nodes,
    is_system_node,
    sort_visual,
)


def _node(
    *,
    pkg: str = "com.example.app",
    cls: str = "android.widget.TextView",
    rid: str = "",
    text: str = "",
    desc: str = "",
    clickable: bool = False,
    bounds: tuple[int, int, int, int] = (0, 100, 800, 160),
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


def test_android16_launcher_taskbar_is_filtered() -> None:
    nodes = [
        _node(pkg="com.android.systemui", text="14:05", bounds=(0, 0, 800, 36)),
        _node(pkg="com.android.launcher3", text="Chrome", bounds=(100, 1200, 200, 1280)),
        _node(pkg="com.google.android.apps.nexuslauncher", text="Files", bounds=(220, 1200, 320, 1280)),
        _node(pkg="com.sec.android.app.launcher", text="Settings", bounds=(340, 1200, 440, 1280)),
        _node(pkg="com.vendor.customlauncher", text="Dock", bounds=(460, 1200, 560, 1280)),
        _node(pkg="com.example.app", text="Medications", bounds=(40, 120, 760, 200)),
    ]
    assert is_system_node(nodes[1])
    assert is_system_node(nodes[4])
    assert not is_system_node(nodes[5])
    clean = filter_non_system_nodes(nodes)
    assert [n.text for n in clean] == ["Medications"]
    assert [n.text for n in app_nodes(nodes, "com.example.app")] == ["Medications"]


def test_viewport_metrics_adapts_800x1280_tablet_and_1200x1920_phone() -> None:
    tablet_nodes = [
        _node(rid="com.example.app:id/toolbar", cls="android.view.ViewGroup", bounds=(0, 36, 800, 104)),
        _node(rid="com.example.app:id/tab_home", bounds=(0, 1180, 266, 1240)),
        _node(text="Card", bounds=(20, 150, 780, 300)),
    ]
    vp_tab = ViewportMetrics.from_nodes(
        tablet_nodes,
        package_name="com.example.app",
        bottom_nav_ids=("tab_home",),
    )
    assert vp_tab.screen_width == 800
    assert vp_tab.top_y == 104
    assert vp_tab.bottom_y == 1180
    assert vp_tab.min_card_width == 360

    phone_nodes = [
        _node(rid="com.example.app:id/toolbar", cls="android.view.ViewGroup", bounds=(0, 60, 1200, 180)),
        _node(rid="com.example.app:id/tab_home", bounds=(0, 1780, 400, 1920)),
    ]
    vp_phone = ViewportMetrics.from_nodes(
        phone_nodes,
        package_name="com.example.app",
        bottom_nav_ids=("tab_home",),
    )
    assert vp_phone.screen_width == 1200
    assert vp_phone.top_y == 180
    assert vp_phone.bottom_y == 1780
    assert vp_phone.min_card_width == 540


def test_sort_visual_handles_compose_reverse_xml_order() -> None:
    nodes = [
        _node(text="Bottom", bounds=(20, 500, 400, 540)),
        _node(text="TopRight", bounds=(500, 60, 760, 100)),
        _node(text="TopLeft", bounds=(20, 60, 300, 100)),
    ]
    assert [n.text for n in sort_visual(nodes)] == ["TopLeft", "TopRight", "Bottom"]


def test_is_timestamp_fresh_12h_24h_and_midnight_rollover() -> None:
    req = datetime(2026, 12, 19, 14, 5, 0)
    assert is_timestamp_fresh("2:05 PM", req)
    assert is_timestamp_fresh("14:05", req)
    assert is_timestamp_fresh("14:06", req)
    assert is_timestamp_fresh("2m ago", req)
    assert is_timestamp_fresh("Just now", req)
    assert not is_timestamp_fresh("13:45", req)
    assert not is_timestamp_fresh("25:99", req)
    assert not is_timestamp_fresh("Dec 18", req)

    # Midnight rollover: requested at 23:59, received at 00:01
    midnight_req = datetime(2026, 12, 19, 23, 59, 30)
    assert is_timestamp_fresh("00:01", midnight_req)
    assert is_timestamp_fresh("12:01 AM", midnight_req)


def test_parse_hierarchy_and_dates() -> None:
    xml = (
        '<hierarchy rotation="0">'
        '<node package="co.formhealth" class="android.widget.Button" '
        'resource-id="co.formhealth:id/login-btn" text="Sign In" content-desc="" '
        'clickable="true" focusable="true" focused="false" enabled="true" '
        'selected="true" password="false" scrollable="false" bounds="[20,100][780,180]" />'
        "</hierarchy>"
    )
    nodes = parse_hierarchy(xml)
    assert len(nodes) == 1
    assert nodes[0].short_id == "login-btn"
    assert nodes[0].selected is True
    assert nodes[0].center == (400, 140)
    assert parse_user_date("2026-12-19").isoformat() == "2026-12-19"
    assert parse_display_date("Collected on Dec 19, 2026").isoformat() == "2026-12-19"
