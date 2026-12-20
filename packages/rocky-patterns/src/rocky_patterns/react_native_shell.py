"""Reusable React Native shell helpers (testID bottom tabs, prefix row containers, disclosures)."""

from __future__ import annotations

from collections.abc import Sequence

from rocky_core.device import AndroidDevice, UiNode
from rocky_core.navigation import expand_disclosure_toggle
from rocky_core.selectors import find_by_resource_id_prefix
from rocky_core.viewport import ViewportMetrics, app_nodes, sort_visual


def find_prefix_row_containers(
    nodes: Sequence[UiNode],
    *,
    package_name: str,
    row_id_prefixes: Sequence[str],
    exclude_id_substrings: Sequence[str] = ("modify-btn", "edit-btn", "delete-btn", "schedule"),
    min_height: int = 70,
) -> list[UiNode]:
    """Prefer explicit React Native testID prefix rows, falling back to dynamic viewport cards.

    Codifies the Dec 19 Form Health (`mountain c1cd42b`) lesson: explicit `resource_id_prefix`
    containers beat geometric guessing and exclude nested action buttons cleanly.
    """
    anodes = app_nodes(nodes, package_name)
    vp = ViewportMetrics.from_nodes(anodes, package_name=package_name)
    excluded = tuple(s.lower() for s in exclude_id_substrings)

    prefixed = [
        n
        for n in find_by_resource_id_prefix(anodes, row_id_prefixes, package=package_name)
        if not any(ex in n.short_id.lower() for ex in excluded)
        and vp.in_content_y(n, bottom_pad=8)
    ]
    if prefixed:
        return sort_visual(prefixed)

    fallback = [
        n
        for n in anodes
        if n.clickable
        and n.width >= vp.min_card_width
        and n.height >= min_height
        and vp.in_content_y(n, bottom_pad=8)
        and not any(ex in n.short_id.lower() for ex in excluded)
    ]
    return sort_visual(fallback)


def extract_rn_bottom_tabs(
    nodes: Sequence[UiNode],
    *,
    package_name: str,
    tab_id_prefix: str = "tab-",
) -> list[UiNode]:
    """Return visually sorted React Native bottom-tab nodes by testID prefix."""
    tabs = find_by_resource_id_prefix(nodes, (tab_id_prefix,), package=package_name)
    return sort_visual(tabs)


def expand_if_collapsed(
    device: AndroidDevice,
    nodes: Sequence[UiNode],
    *,
    toggle_labels: Sequence[str],
    package_name: str | None = None,
) -> tuple[bool, list[UiNode]]:
    """Expand a safe read-only React Native progressive-disclosure section if present."""
    return expand_disclosure_toggle(
        device,
        nodes,
        toggle_labels,
        package_name=package_name or device.package_name,
    )
