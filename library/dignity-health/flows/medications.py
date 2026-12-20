"""Extract current medications from the Dignity Health Medications screen."""

from __future__ import annotations

import time
from collections.abc import Sequence

from rocky_core.device import AndroidDevice, UiNode
from rocky_core.viewport import ViewportMetrics, filter_non_system_nodes
from ..models import Medication, MedicationsResult
from .common import (
    DeviceLockedError,
    SessionRequiredError,
    extract_patient_name,
    navigate_to_tile,
    page_fingerprint,
    scroll_page_down,
)

MED_IGNORE_PREFIXES = (
    "learn more",
    "show more info",
    "show less info",
    "the dose, frequency",
    "please contact",
    "the information provided",
    "your pharmacy may",
    "viewing health record",
    "my portal.",
    "skip to content",
)


def parse_medications_from_nodes(nodes: Sequence[UiNode]) -> list[Medication]:
    """Parse medication cards visible in a single UI hierarchy snapshot."""
    content = [
        n
        for n in filter_non_system_nodes(nodes)
        if n.bounds[1] >= ViewportMetrics.from_nodes(nodes).top_y
    ]

    # Each medication card has a "Date Started On:" label; use that as a reliable anchor.
    date_indices = [
        i for i, n in enumerate(content) if n.text.strip().lower() == "date started on:"
    ]
    meds: list[Medication] = []

    for pos, d_idx in enumerate(date_indices):
        prev_bound = date_indices[pos - 1] if pos > 0 else 0
        next_bound = date_indices[pos + 1] if pos + 1 < len(date_indices) else len(content)

        # Look backwards from "Date Started On:" for the medication title
        name: str | None = None
        for j in range(d_idx - 1, max(prev_bound, d_idx - 15) - 1, -1):
            txt = content[j].text.strip()
            if not txt or len(txt) < 3:
                continue
            low = txt.lower()
            if any(low.startswith(p) for p in MED_IGNORE_PREFIXES):
                continue
            if txt.endswith(":") or low in {"medications", "more options", "toggle menu", "logo"}:
                continue
            # Icon glyphs (Private Use Area)
            if all(ord(ch) >= 0xE000 for ch in txt):
                continue
            name = txt
            break

        if not name:
            continue

        # Scan forward from "Date Started On:" up to the next medication card
        date_started: str | None = None
        ordered_by: str | None = None
        dose: str | None = None
        frequency: str | None = None
        route: str | None = None
        extra: dict[str, str] = {}

        # Stop before the next medication's title (usually 2-6 nodes before next "Date Started On:")
        card_end = next_bound
        if pos + 1 < len(date_indices):
            for k in range(d_idx + 1, next_bound):
                if "learn more about this" in content[k].content_desc.lower():
                    card_end = max(d_idx + 1, k - 2)
                    break

        i = d_idx
        while i < card_end:
            txt = content[i].text.strip()
            low = txt.lower()
            if txt.endswith(":") and i + 1 < card_end:
                # Find the next non-empty text node on roughly the same row or immediately following
                val = _next_value(content, i + 1, card_end)
                if val:
                    if low == "date started on:":
                        date_started = val
                    elif low == "ordered by:":
                        ordered_by = val
                    elif low == "dose:":
                        dose = val
                    elif low == "frequency:":
                        frequency = val
                    elif low == "route:":
                        route = val
                    elif low not in {"note:"}:
                        extra[txt.rstrip(":")] = val
            i += 1

        meds.append(
            Medication(
                name=name,
                date_started=date_started,
                ordered_by=ordered_by,
                dose=dose,
                frequency=frequency,
                route=route,
                extra_details=extra,
            )
        )

    return meds


def _next_value(nodes: Sequence[UiNode], start: int, end: int) -> str | None:
    for k in range(start, min(end, start + 4)):
        txt = nodes[k].text.strip()
        if not txt or txt.endswith(":"):
            continue
        if all(ord(ch) >= 0xE000 for ch in txt):
            continue
        return txt
    return None


def _expand_visible_details(device: AndroidDevice) -> list[UiNode]:
    """Tap any visible 'Show more info' buttons on the current viewport."""
    nodes = device.dump_nodes()
    for _ in range(8):
        expand_btn = next(
            (
                n
                for n in nodes
                if n.clickable
                and "show more info" in (n.content_desc or n.text).lower()
                and ViewportMetrics.from_nodes(nodes).in_content_y(n, bottom_pad=8)
            ),
            None,
        )
        if expand_btn is None:
            break
        device.tap_node(expand_btn, pause=0.8)
        nodes = device.dump_nodes()
    return nodes


def get_medications_flow(
    device: AndroidDevice,
    *,
    include_details: bool = True,
    max_scrolls: int = 12,
) -> MedicationsResult:
    """Navigate to Medications and return all current medications."""
    try:
        nodes = navigate_to_tile(device, "Medications", "medications")
    except DeviceLockedError as exc:
        return MedicationsResult(status="device_locked", message=str(exc))
    except SessionRequiredError as exc:
        return MedicationsResult(status="not_logged_in", message=str(exc))
    except Exception as exc:
        return MedicationsResult(status="error", message=f"Failed to open Medications: {exc}")

    patient_name = extract_patient_name(nodes)
    collected: dict[tuple[str, str | None, str | None], Medication] = {}
    order: list[tuple[str, str | None, str | None]] = []

    prev_fp: tuple[str, ...] | None = None
    stagnant = 0

    for _ in range(max_scrolls + 1):
        if include_details:
            nodes = _expand_visible_details(device)

        for med in parse_medications_from_nodes(nodes):
            key = (med.name.lower(), med.date_started, med.ordered_by)
            if key not in collected:
                collected[key] = med
                order.append(key)
            else:
                # Merge richer details if an earlier frame saw it collapsed/partially cut off
                existing = collected[key]
                collected[key] = Medication(
                    name=existing.name,
                    date_started=existing.date_started or med.date_started,
                    ordered_by=existing.ordered_by or med.ordered_by,
                    dose=existing.dose or med.dose,
                    frequency=existing.frequency or med.frequency,
                    route=existing.route or med.route,
                    extra_details={**existing.extra_details, **med.extra_details},
                )

        fp = page_fingerprint(nodes)
        if fp == prev_fp:
            stagnant += 1
            if stagnant >= 2:
                break
        else:
            stagnant = 0
        prev_fp = fp

        scroll_page_down(device, scale=0.6, pause=0.9)
        nodes = device.dump_nodes()
        time.sleep(0.2)

    meds_list = [collected[k] for k in order]
    return MedicationsResult(
        status="ok",
        message=f"Found {len(meds_list)} medication(s).",
        patient_name=patient_name,
        medications=meds_list,
    )
