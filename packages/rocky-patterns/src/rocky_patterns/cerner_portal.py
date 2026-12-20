"""Reusable Cerner HealtheLife / CommonSpirit WebView portal helpers."""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import date

from rocky_core.device import AndroidDevice, UiNode
from rocky_core.navigation import wait_settled
from rocky_core.selectors import find_by_label, find_edit_texts
from rocky_core.time_utils import format_portal_date
from rocky_core.viewport import ViewportMetrics, app_nodes, sort_visual


def apply_portal_date_filter(
    device: AndroidDevice,
    *,
    package_name: str,
    start_date: date | None,
    end_date: date | None,
) -> list[UiNode]:
    """Fill Start/End date inputs and tap Apply/Filter in a Cerner HealtheLife WebView."""
    nodes = device.dump_nodes()
    if start_date is None and end_date is None:
        return nodes

    edits = sort_visual(find_edit_texts(nodes, package=package_name))
    date_inputs = [
        e
        for e in edits
        if any(
            k in f"{e.resource_id} {e.hint} {e.content_desc} {e.text}".lower()
            for k in ("date", "from", "start", "to", "end", "/")
        )
    ] or edits[:2]

    if start_date is not None and len(date_inputs) >= 1:
        device.set_field_text(date_inputs[0], format_portal_date(start_date), clear_first=True)
    if end_date is not None and len(date_inputs) >= 2:
        device.set_field_text(date_inputs[1], format_portal_date(end_date), clear_first=True)

    nodes = device.dump_nodes()
    apply_btn = find_by_label(
        nodes,
        ("apply", "filter", "search", "update", "go"),
        clickable_only=True,
        package=package_name,
    )
    if apply_btn is not None:
        device.tap_node(apply_btn, pause=1.2)
        return wait_settled(device, package_name=package_name, timeout=12.0)

    device.press_enter(pause=1.0)
    time.sleep(0.5)
    return wait_settled(device, package_name=package_name, timeout=10.0)


def portal_content_nodes(
    nodes: Sequence[UiNode],
    *,
    package_name: str,
    min_top_pad: int = 0,
) -> tuple[ViewportMetrics, list[UiNode]]:
    """Return dynamic viewport metrics and visible non-system portal nodes."""
    vp = ViewportMetrics.from_nodes(nodes, package_name=package_name)
    filtered = [
        n
        for n in app_nodes(nodes, package_name)
        if vp.in_content_y(n, top_pad=min_top_pad, bottom_pad=4)
    ]
    return vp, sort_visual(filtered)
