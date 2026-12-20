"""Extract visit summaries for a specified date range."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from rocky_core.device import AndroidDevice, UiNode
from rocky_core.viewport import ViewportMetrics, filter_non_system_nodes
from ..models import VisitSummariesResponse, VisitSummaryItem
from .common import (
    DeviceLockedError,
    SessionRequiredError,
    apply_date_range_filter,
    extract_patient_name,
    format_portal_date,
    navigate_to_tile,
    page_fingerprint,
    parse_portal_date,
    parse_user_date,
    scroll_page_down,
)

VISIT_IGNORE_LABELS = {
    "visit summaries",
    "visit care summaries",
    "download",
    "send",
    "submit",
    "filter by date range",
    "start date",
    "end date",
    "my portal.",
    "skip to content",
    "viewing health record for",
}


def parse_visit_summaries_from_nodes(nodes: Sequence[UiNode]) -> list[VisitSummaryItem]:
    """Parse visit summary cards visible in a single UI hierarchy snapshot."""
    content = [
        n
        for n in filter_non_system_nodes(nodes)
        if n.bounds[1] >= ViewportMetrics.from_nodes(nodes).top_y
    ]

    date_indices = [
        i for i, n in enumerate(content) if n.text.strip().lower() == "visit date:"
    ]
    items: list[VisitSummaryItem] = []

    for pos, d_idx in enumerate(date_indices):
        prev_bound = date_indices[pos - 1] if pos > 0 else 0
        next_bound = date_indices[pos + 1] if pos + 1 < len(date_indices) else len(content)

        # Look backwards from "Visit Date:" for the visit title (e.g., "Phone Contact PCA", "Ambulatory PCA")
        title: str | None = None
        for j in range(d_idx - 1, max(prev_bound, d_idx - 10) - 1, -1):
            txt = (content[j].text or content[j].content_desc).strip()
            if not txt:
                continue
            low = txt.lower()
            if low in VISIT_IGNORE_LABELS or txt.endswith(":"):
                continue
            if low.startswith(("download and share", "the visit summaries", "when the summary", "if you believe")):
                continue
            title = txt
            break

        if not title:
            continue

        visit_date: str | None = None
        for k in range(d_idx + 1, min(next_bound, d_idx + 4)):
            txt = content[k].text.strip()
            if txt and not txt.endswith(":"):
                visit_date = txt
                break

        # Capture any additional detail lines between Visit Date value and Download/Send buttons
        details: list[str] = []
        for k in range(d_idx + 2, min(next_bound, d_idx + 12)):
            txt = content[k].text.strip()
            low = txt.lower()
            if not txt or low in {"download", "send"} or txt == visit_date:
                continue
            if txt == title:
                continue
            if low in VISIT_IGNORE_LABELS:
                continue
            # Stop if we hit the next visit card's clickable title
            if content[k].clickable and k > d_idx + 3:
                break
            if txt not in details:
                details.append(txt)

        items.append(
            VisitSummaryItem(
                title=title,
                visit_date=visit_date,
                details=details,
            )
        )

    return items


def get_visit_summaries_flow(
    device: AndroidDevice,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    max_scrolls: int = 15,
) -> VisitSummariesResponse:
    """Navigate to Visit Summaries, apply optional date range filter, and collect all summaries."""
    parsed_start: date | None = None
    parsed_end: date | None = None
    try:
        if start_date:
            parsed_start = parse_user_date(start_date)
        if end_date:
            parsed_end = parse_user_date(end_date)
    except ValueError as exc:
        return VisitSummariesResponse(status="error", message=str(exc))

    try:
        nodes = navigate_to_tile(device, "Visit Summary", "visit_summary")
    except DeviceLockedError as exc:
        return VisitSummariesResponse(status="device_locked", message=str(exc))
    except SessionRequiredError as exc:
        return VisitSummariesResponse(status="not_logged_in", message=str(exc))
    except Exception as exc:
        return VisitSummariesResponse(
            status="error", message=f"Failed to open Visit Summaries: {exc}"
        )

    patient_name = extract_patient_name(nodes)

    if parsed_start is not None or parsed_end is not None:
        nodes = apply_date_range_filter(device, parsed_start, parsed_end)

    collected: dict[tuple[str, str | None, tuple[str, ...]], VisitSummaryItem] = {}
    order: list[tuple[str, str | None, tuple[str, ...]]] = []

    prev_fp: tuple[str, ...] | None = None
    stagnant = 0

    for _ in range(max_scrolls + 1):
        for item in parse_visit_summaries_from_nodes(nodes):
            item_date = parse_portal_date(item.visit_date)
            if parsed_start and item_date and item_date < parsed_start:
                continue
            if parsed_end and item_date and item_date > parsed_end:
                continue

            key = (item.title.lower(), item.visit_date, tuple(item.details))
            if key not in collected:
                collected[key] = item
                order.append(key)

        fp = page_fingerprint(nodes)
        if fp == prev_fp:
            stagnant += 1
            if stagnant >= 2:
                break
        else:
            stagnant = 0
        prev_fp = fp

        scroll_page_down(device, scale=0.65, pause=0.9)
        nodes = device.dump_nodes()

    summaries = [collected[k] for k in order]
    return VisitSummariesResponse(
        status="ok",
        message=f"Found {len(summaries)} visit summary item(s).",
        patient_name=patient_name,
        start_date=format_portal_date(parsed_start) if parsed_start else None,
        end_date=format_portal_date(parsed_end) if parsed_end else None,
        visit_summaries=summaries,
    )
