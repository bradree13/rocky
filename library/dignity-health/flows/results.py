"""Extract lab results and vital signs for a specified date range."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from rocky_core.device import AndroidDevice, UiNode
from rocky_core.viewport import ViewportMetrics, filter_non_system_nodes
from ..models import LabResult, ResultsResponse
from ..selectors import find_by_label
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
    wait_not_loading,
)

RESULT_STATIC_HEADERS = {
    "lab results / vital signs",
    "most recent results",
    "filter by date range",
    "start date",
    "end date",
    "show all results",
    "show most recent results",
    "learn more",
    "submit",
    "my portal.",
    "skip to content",
    "viewing health record for",
    "enter date in mm/dd/yyyy format.",
}


def parse_results_from_nodes(
    nodes: Sequence[UiNode],
    initial_category: str | None = None,
) -> tuple[list[LabResult], str | None]:
    """Parse lab result / vital sign cards visible in a single UI hierarchy snapshot."""
    vp = ViewportMetrics.from_nodes(nodes)
    content = [
        n
        for n in filter_non_system_nodes(nodes)
        if n.bounds[1] >= vp.top_y
    ]

    # Locate each result card via its "Date:" label
    date_indices = [
        i for i, n in enumerate(content) if n.text.strip().lower() == "date:"
    ]
    current_category = initial_category
    results: list[LabResult] = []

    # Track potential category headers (full-width TextViews right above a test card)
    header_positions: list[tuple[int, str]] = []
    for idx, n in enumerate(content):
        txt = n.text.strip()
        if not txt or len(txt) > 80:
            continue
        low = txt.lower()
        if low in RESULT_STATIC_HEADERS or low.startswith(("the information", "covid-19", "the most recent", "if you believe")):
            continue
        width = n.bounds[2] - n.bounds[0]
        if (
            n.short_class == "TextView"
            and n.bounds[0] <= max(80, vp.x_ratio(0.10))
            and width >= vp.x_ratio(0.55)
            and not txt.endswith(":")
            and "learn more" not in low
            and "date:" not in low
            and "reference range" not in low
            and not _looks_like_value(txt)
        ):
            header_positions.append((idx, txt))

    for pos, d_idx in enumerate(date_indices):
        prev_bound = date_indices[pos - 1] if pos > 0 else -1
        next_bound = date_indices[pos + 1] if pos + 1 < len(date_indices) else len(content)

        # Update category from any full-width heading between prev_bound and d_idx
        for h_idx, h_txt in header_positions:
            if prev_bound < h_idx < d_idx:
                current_category = h_txt

        # Look backwards from "Date:" for value and test name
        name: str | None = None
        value: str | None = None

        # First locate the "Learn more about this" anchor right after the test name
        learn_idx: int | None = None
        for j in range(d_idx - 1, max(prev_bound, d_idx - 16) - 1, -1):
            if "learn more about this" in (content[j].content_desc or content[j].text).lower():
                learn_idx = j
                break

        if learn_idx is not None:
            # Test name is just before learn_idx
            for j in range(learn_idx - 1, max(prev_bound, learn_idx - 6) - 1, -1):
                txt = content[j].text.strip()
                if txt and not all(ord(c) >= 0xE000 for c in txt) and txt != current_category:
                    name = txt
                    break
            # Value is a TextView between learn_idx and d_idx (wide left-aligned value like '7.6 K/uL')
            for j in range(learn_idx + 1, d_idx):
                n = content[j]
                txt = n.text.strip()
                if not txt or all(ord(c) >= 0xE000 for c in txt):
                    continue
                if "learn more about this" in txt.lower():
                    continue
                if name and txt == name:
                    continue
                if n.bounds[0] < vp.x_ratio(0.85):
                    value = txt
                    break
        else:
            # Fallback for vital signs or results without a "Learn more about this" link
            candidates = [
                content[j].text.strip()
                for j in range(max(prev_bound + 1, d_idx - 8), d_idx)
                if content[j].text.strip()
                and not all(ord(c) >= 0xE000 for c in content[j].text.strip())
                and not content[j].text.strip().endswith(":")
                and content[j].text.strip().lower() not in RESULT_STATIC_HEADERS
                and content[j].text.strip() != current_category
            ]
            # Deduplicate consecutive identical strings (View + TextView pair)
            deduped: list[str] = []
            for c in candidates:
                if not deduped or deduped[-1] != c:
                    deduped.append(c)
            if len(deduped) >= 2:
                name, value = deduped[-2], deduped[-1]
                # On cards like Blood Pressure (or partially scrolled top cards), the measurement
                # value can appear before the right-hand chevron label; normalize (name, value).
                if _looks_like_measurement(name) and not _looks_like_measurement(value):
                    name, value = value, name
            elif len(deduped) == 1:
                name = deduped[0]

        if not name:
            continue

        result_date = _next_text(content, d_idx + 1, min(next_bound, d_idx + 5))
        ref_range: str | None = None
        for k in range(d_idx + 1, min(next_bound, d_idx + 10)):
            if content[k].text.strip().lower() == "reference range:":
                ref_range = _next_text(content, k + 1, min(next_bound, k + 4))
                break

        results.append(
            LabResult(
                name=name,
                category=current_category,
                value=value,
                date=result_date,
                reference_range=ref_range,
            )
        )

    return results, current_category


def _looks_like_value(text: str) -> bool:
    """Heuristic to distinguish result values ('7.6 K/uL', '16.9 gm/dL (High)') from section headers."""
    return any(ch.isdigit() for ch in text) and (
        "/" in text or "%" in text or "(high)" in text.lower() or "(low)" in text.lower()
    )


def _looks_like_measurement(text: str) -> bool:
    """True when text starts with a numeric measurement like '5 ft 10.0 in' or '134 / 91 mm Hg'."""
    stripped = text.strip()
    return bool(stripped) and stripped[0].isdigit()


def _next_text(nodes: Sequence[UiNode], start: int, end: int) -> str | None:
    for k in range(start, end):
        txt = nodes[k].text.strip()
        if not txt or txt.endswith(":"):
            continue
        if all(ord(ch) >= 0xE000 for ch in txt):
            continue
        return txt
    return None


def get_results_flow(
    device: AndroidDevice,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    show_all: bool = False,
    max_scrolls: int = 20,
) -> ResultsResponse:
    """Navigate to Results, apply optional date range filter, and collect all lab/vital results."""
    parsed_start: date | None = None
    parsed_end: date | None = None
    try:
        if start_date:
            parsed_start = parse_user_date(start_date)
        if end_date:
            parsed_end = parse_user_date(end_date)
    except ValueError as exc:
        return ResultsResponse(status="error", message=str(exc))

    try:
        nodes = navigate_to_tile(device, "Results", "results")
    except DeviceLockedError as exc:
        return ResultsResponse(status="device_locked", message=str(exc))
    except SessionRequiredError as exc:
        return ResultsResponse(status="not_logged_in", message=str(exc))
    except Exception as exc:
        return ResultsResponse(status="error", message=f"Failed to open Results: {exc}")

    patient_name = extract_patient_name(nodes)

    if parsed_start is not None or parsed_end is not None:
        nodes = apply_date_range_filter(device, parsed_start, parsed_end)
    elif show_all:
        show_all_btn = find_by_label(nodes, ("show all results",), clickable_only=True, exact=True)
        if show_all_btn is not None:
            device.tap_node(show_all_btn, pause=2.0)
            nodes = wait_not_loading(device, timeout=15.0)

    collected: dict[tuple[str, str | None, str | None], LabResult] = {}
    order: list[tuple[str, str | None, str | None]] = []
    current_category: str | None = None

    prev_fp: tuple[str, ...] | None = None
    stagnant = 0

    for _ in range(max_scrolls + 1):
        frame_results, current_category = parse_results_from_nodes(
            nodes, initial_category=current_category
        )
        for item in frame_results:
            item_date = parse_portal_date(item.date)
            if parsed_start and item_date and item_date < parsed_start:
                continue
            if parsed_end and item_date and item_date > parsed_end:
                continue

            key = (item.name.lower(), item.date, item.value)
            if key not in collected:
                collected[key] = item
                order.append(key)
            else:
                existing = collected[key]
                collected[key] = LabResult(
                    name=existing.name,
                    category=existing.category or item.category,
                    value=existing.value or item.value,
                    date=existing.date or item.date,
                    reference_range=existing.reference_range or item.reference_range,
                )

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

    result_list = [collected[k] for k in order]
    return ResultsResponse(
        status="ok",
        message=f"Found {len(result_list)} result(s).",
        patient_name=patient_name,
        start_date=format_portal_date(parsed_start) if parsed_start else None,
        end_date=format_portal_date(parsed_end) if parsed_end else None,
        results=result_list,
    )
