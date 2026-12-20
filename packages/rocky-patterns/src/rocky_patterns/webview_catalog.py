"""Reusable Chromium WebView storefront helpers (lazy accessibility wakeup + viewport filtering)."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence

from rocky_core.device import AndroidDevice, UiNode
from rocky_core.viewport import ViewportMetrics, app_nodes


def dump_webview_ready(
    device: AndroidDevice,
    *,
    has_content: Callable[[Sequence[UiNode]], bool],
    is_in_chrome: Callable[[Sequence[UiNode]], bool],
    timeout: float = 12.0,
    poll: float = 0.7,
) -> tuple[bool, list[UiNode]]:
    """Dump UI hierarchy, nudging Chromium WebView if chrome is present but DOM tree is lazy."""
    deadline = time.monotonic() + timeout
    nudged = False
    nodes = device.dump_nodes()
    while True:
        if has_content(nodes):
            return True, nodes
        if is_in_chrome(nodes) and not nudged:
            device.nudge_webview()
            nudged = True
            nodes = device.dump_nodes()
            if has_content(nodes):
                return True, nodes
        if time.monotonic() >= deadline:
            return False, nodes
        time.sleep(poll)
        nodes = device.dump_nodes()


def filter_webview_cards(
    nodes: Sequence[UiNode],
    *,
    package_name: str,
    search_bar_id: str | None = None,
    bottom_nav_id: str | None = None,
    min_height: int = 100,
    require_content_desc: bool = True,
) -> tuple[ViewportMetrics, list[UiNode]]:
    """Return (ViewportMetrics, sorted card containers) dynamically scaled for phone & tablet."""
    vp = ViewportMetrics.from_nodes(
        nodes,
        package_name=package_name,
        prefer_webview=True,
        search_bar_id=search_bar_id,
        bottom_nav_id=bottom_nav_id,
    )
    cards = [
        n
        for n in app_nodes(nodes, package_name)
        if n.clickable
        and n.short_class == "View"
        and (not require_content_desc or bool(n.content_desc.strip()))
        and n.width >= vp.min_card_width
        and n.height >= min_height
        and vp.in_content_y(n, bottom_pad=8)
    ]
    cards.sort(key=lambda n: n.bounds[1])
    return vp, cards
