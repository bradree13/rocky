"""Dynamic Viewport Geometry Engine and Android 16 tablet taskbar filtering.

Eliminates hardcoded pixel bounds and com.android.systemui-only filters across all
phone and tablet form factors (e.g., 800x1280 Android 16 tablet, 1200x1920, 1080x2400).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .device import UiNode

SYSTEM_PACKAGES: frozenset[str] = frozenset(
    {
        "com.android.systemui",
        "com.android.launcher3",
        "com.google.android.apps.nexuslauncher",
        "com.sec.android.app.launcher",
    }
)


def is_system_node(node: UiNode) -> bool:
    """Return True if node belongs to Android system UI or a tablet launcher taskbar."""
    pkg = (node.package or "").strip()
    if not pkg:
        return False
    return pkg in SYSTEM_PACKAGES or "launcher" in pkg.lower()


def filter_non_system_nodes(nodes: Sequence[UiNode]) -> list[UiNode]:
    """Exclude Android system UI and persistent tablet launcher taskbar nodes."""
    return [n for n in nodes if not is_system_node(n)]


def app_nodes(nodes: Sequence[UiNode], package_name: str | None = None) -> list[UiNode]:
    """Return target-package nodes when present, otherwise all non-system nodes."""
    if package_name:
        exact = [n for n in nodes if n.package == package_name]
        if exact:
            return exact
    return filter_non_system_nodes(nodes)


def sort_visual(nodes: Iterable[UiNode]) -> list[UiNode]:
    """Sort UI nodes top-to-bottom, left-to-right (immune to Jetpack Compose XML order)."""
    return sorted(nodes, key=lambda n: (n.bounds[1], n.bounds[0]))


def screen_width_estimate(
    nodes: Sequence[UiNode],
    *,
    package_name: str | None = None,
    default: int = 800,
) -> int:
    """Estimate active app viewport width in pixels from the accessibility tree."""
    widths = [n.bounds[2] for n in app_nodes(nodes, package_name) if n.bounds[2] > 0]
    return max(widths) if widths else default


def screen_height_estimate(
    nodes: Sequence[UiNode],
    *,
    package_name: str | None = None,
    default: int = 1280,
) -> int:
    """Estimate active app viewport height in pixels from the accessibility tree."""
    heights = [n.bounds[3] for n in app_nodes(nodes, package_name) if n.bounds[3] > 0]
    return max(heights) if heights else default


def toolbar_bottom_y(
    nodes: Sequence[UiNode],
    *,
    package_name: str | None = None,
    default: int = 80,
) -> int:
    """Return the bottom y-coordinate of the top app toolbar/header when present."""
    anodes = app_nodes(nodes, package_name)
    candidates: list[int] = []
    for n in anodes:
        sid = n.short_id.lower()
        if ("toolbar" in sid or sid == "app_bar_layout") and 20 < n.bounds[3] <= 320:
            candidates.append(n.bounds[3])
        elif (
            n.short_class in {"ImageButton", "Button", "ImageView"}
            and n.clickable
            and n.bounds[1] <= 120
            and 40 <= n.bounds[3] <= 240
        ):
            desc_low = n.content_desc.strip().lower()
            if desc_low in {"go back", "navigate up", "back", "close"}:
                candidates.append(n.bounds[3])
    return max(candidates) if candidates else default


def content_bottom_y(
    nodes: Sequence[UiNode],
    *,
    package_name: str | None = None,
    bottom_nav_ids: Sequence[str] = (),
    default: int = 1280,
) -> int:
    """Return the bottom y-coordinate above bottom navigation tabs (or app bottom)."""
    anodes = app_nodes(nodes, package_name)
    if bottom_nav_ids:
        nav_set = {bid.lower() for bid in bottom_nav_ids}
        nav_nodes = [
            n
            for n in anodes
            if n.short_id.lower() in nav_set and n.bounds[1] > 0
        ]
        if nav_nodes:
            return min(n.bounds[1] for n in nav_nodes)
    if anodes:
        return max(n.bounds[3] for n in anodes) + 1
    return default


def webview_viewport_bounds(
    nodes: Sequence[UiNode],
    *,
    package_name: str | None = None,
    search_bar_id: str | None = None,
    bottom_nav_id: str | None = None,
) -> tuple[int, int]:
    """Return (top_y, bottom_y) of an active WebView viewport dynamically."""
    anodes = app_nodes(nodes, package_name)
    for n in anodes:
        if n.short_class == "WebView" and (n.bounds[3] - n.bounds[1]) >= 280:
            return n.bounds[1], n.bounds[3]

    top = toolbar_bottom_y(nodes, package_name=package_name, default=120)
    if search_bar_id:
        for n in anodes:
            if n.short_id.lower() == search_bar_id.lower() and n.bounds[3] > 0:
                top = max(top, n.bounds[3])
                break

    if bottom_nav_id:
        nav_nodes = [
            n
            for n in anodes
            if n.short_id.lower() == bottom_nav_id.lower() and n.bounds[1] > top
        ]
        if nav_nodes:
            return top, min(n.bounds[1] for n in nav_nodes)

    bottom = max((n.bounds[3] for n in anodes), default=1280)
    return top, max(bottom, top + 400)


@dataclass(frozen=True)
class ViewportMetrics:
    """Computed form-factor-independent viewport geometry for a UI snapshot."""

    screen_width: int
    screen_height: int
    top_y: int
    bottom_y: int

    @classmethod
    def from_nodes(
        cls,
        nodes: Sequence[UiNode],
        *,
        package_name: str | None = None,
        bottom_nav_ids: Sequence[str] = (),
        prefer_webview: bool = False,
        search_bar_id: str | None = None,
        bottom_nav_id: str | None = None,
    ) -> ViewportMetrics:
        w = screen_width_estimate(nodes, package_name=package_name)
        h = screen_height_estimate(nodes, package_name=package_name)
        if prefer_webview:
            top_y, bottom_y = webview_viewport_bounds(
                nodes,
                package_name=package_name,
                search_bar_id=search_bar_id,
                bottom_nav_id=bottom_nav_id,
            )
        else:
            top_y = toolbar_bottom_y(nodes, package_name=package_name, default=80)
            bottom_y = content_bottom_y(
                nodes,
                package_name=package_name,
                bottom_nav_ids=bottom_nav_ids,
                default=h,
            )
        return cls(screen_width=w, screen_height=h, top_y=top_y, bottom_y=bottom_y)

    @property
    def min_card_width(self) -> int:
        return max(320, int(self.screen_width * 0.45))

    def x_ratio(self, fraction: float) -> int:
        return int(self.screen_width * fraction)

    def y_ratio(self, fraction: float) -> int:
        return int(self.screen_height * fraction)

    def in_content_y(self, node: UiNode, *, top_pad: int = 0, bottom_pad: int = 0) -> bool:
        return (self.top_y + top_pad) <= node.bounds[1] and node.bounds[3] <= (
            self.bottom_y + bottom_pad
        )
