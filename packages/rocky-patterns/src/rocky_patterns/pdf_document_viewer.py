"""Reusable toolbar-bounded document & PDF viewer text extraction (from Included Health)."""

from __future__ import annotations

from collections.abc import Sequence

from rocky_core.device import UiNode
from rocky_core.viewport import app_nodes, content_bottom_y, sort_visual, toolbar_bottom_y

DEFAULT_PDF_TOOLBAR_IDS = frozenset(
    {
        "toolbar",
        "pdf_toolbar",
        "action_bar",
        "close_button",
        "share_button",
        "download_button",
        "print_button",
    }
)
DEFAULT_PDF_TOOLBAR_TEXTS = frozenset({"close", "share", "download", "print", "done", "back"})


def extract_document_body_lines(
    nodes: Sequence[UiNode],
    *,
    package_name: str,
    toolbar_ids: frozenset[str] = DEFAULT_PDF_TOOLBAR_IDS,
    toolbar_texts: frozenset[str] = DEFAULT_PDF_TOOLBAR_TEXTS,
) -> list[str]:
    """Extract readable text lines between the document/PDF toolbar and viewport bottom.

    Adapts cleanly across 800x1280 Android 16 tablets and phones while stripping launcher taskbar nodes.
    """
    anodes = app_nodes(nodes, package_name)
    toolbar_bottoms = [
        n.bounds[3]
        for n in anodes
        if n.short_id.lower() in toolbar_ids and 0 < n.bounds[3] <= 360
    ]
    min_y = max(toolbar_bottoms) + 4 if toolbar_bottoms else toolbar_bottom_y(
        anodes,
        package_name=package_name,
        default=100,
    )
    max_y = content_bottom_y(anodes, package_name=package_name)

    lines: list[str] = []
    seen: set[str] = set()
    for n in sort_visual(anodes):
        if n.short_id.lower() in toolbar_ids:
            continue
        txt = " ".join(n.text.strip().split())
        if not txt or txt.lower() in toolbar_texts:
            continue
        if n.bounds[1] < min_y or n.bounds[1] > max_y:
            continue
        if txt not in seen:
            seen.add(txt)
            lines.append(txt)
    return lines
