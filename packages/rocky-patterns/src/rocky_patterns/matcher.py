"""Automatically matches an explored app's UI signals against reusable rocky-patterns modules."""

from __future__ import annotations

from collections.abc import Sequence


def match_patterns(
    *,
    ui_stack: str,
    package_name: str = "",
    resource_ids: Sequence[str] = (),
    visible_labels: Sequence[str] = (),
) -> list[str]:
    """Recommend rocky-patterns modules applicable to an Android app based on observed signals."""
    matched: list[str] = []
    pkg_low = package_name.lower()
    rids_low = [r.lower() for r in resource_ids]
    labels_low = " ".join(lbl.lower() for lbl in visible_labels)

    if "healthelife" in pkg_low or "cerner" in pkg_low or (
        ui_stack == "webview_hybrid" and "visit summaries" in labels_low and "medications" in labels_low
    ):
        matched.append("cerner_portal")

    if ui_stack == "react_native" or any(r.startswith("tab-") for r in rids_low):
        matched.append("react_native_shell")

    if ui_stack == "webview_hybrid" and any(
        kw in labels_low for kw in ("orders", "medications", "catalog", "products", "prescriptions")
    ):
        matched.append("webview_catalog")

    if ui_stack == "jetpack_compose" and any(
        kw in labels_low for kw in ("messages", "voicemail", "send message", "conversations", "inbox")
    ):
        matched.append("compose_messaging")

    if any("pdf" in r or "document" in r for r in rids_low) or "documents" in labels_low:
        matched.append("pdf_document_viewer")

    return matched
