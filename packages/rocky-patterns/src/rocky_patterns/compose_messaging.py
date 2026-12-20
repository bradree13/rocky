"""Reusable Jetpack Compose messaging screen helpers (visual order + anchor headers)."""

from __future__ import annotations

from collections.abc import Sequence

from rocky_core.device import UiNode
from rocky_core.selectors import find_by_label, find_edit_texts
from rocky_core.viewport import app_nodes, content_bottom_y, sort_visual


def extract_compose_header_and_bounds(
    nodes: Sequence[UiNode],
    *,
    package_name: str,
    composer_icon_descs: Sequence[str] = ("add image", "take picture", "send message"),
) -> tuple[str | None, UiNode | None, int, int]:
    """Extract (header_title, header_node, chat_min_y, input_top_y) safely across phone & tablet.

    Immune to Jetpack Compose XML document reordering on 800x1280 tablets: anchors the header
    horizontally alongside the Navigate-up/Back button and sorts visually by (y, x).
    """
    pkg_nodes = app_nodes(nodes, package_name)
    back_node = find_by_label(
        pkg_nodes,
        ("navigate up", "back", "go back"),
        clickable_only=True,
        package=package_name,
    )

    if back_node is not None and back_node.bounds[3] > 0:
        hdr_candidates = [
            n
            for n in pkg_nodes
            if "TextView" in n.class_name
            and n.text.strip()
            and back_node.bounds[1] - 12 <= n.bounds[1] <= back_node.bounds[3] + 12
        ]
    else:
        hdr_candidates = [
            n
            for n in pkg_nodes
            if "TextView" in n.class_name and n.text.strip() and 24 <= n.bounds[1] <= 145
        ]

    hdr_candidates = sort_visual(hdr_candidates)
    header_node = hdr_candidates[0] if hdr_candidates else None
    header_title = header_node.text.strip() if header_node is not None else None
    header_bottom = max(
        header_node.bounds[3] if header_node is not None else 0,
        back_node.bounds[3] if back_node is not None else 0,
    )
    chat_min_y = max(header_bottom + 8, 76) if header_bottom > 0 else 145

    edit_texts = find_edit_texts(pkg_nodes, package=package_name)
    desc_set = {d.lower() for d in composer_icon_descs}
    composer_anchors = [e.bounds[1] for e in edit_texts] + [
        n.bounds[1]
        for n in pkg_nodes
        if n.content_desc.strip().lower() in desc_set and n.bounds[1] > chat_min_y + 100
    ]
    fallback_bottom = content_bottom_y(pkg_nodes, package_name=package_name)
    input_top_y = min(composer_anchors) if composer_anchors else fallback_bottom

    return header_title, header_node, chat_min_y, input_top_y
