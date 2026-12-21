"""Phase A — Tier 1 Safe Autonomous Flows for Included Health (`com.grandroundshealth.m`).

Includes read-only status/data extractors (`tier1_read`) and reversible staging flows (`tier1_stage`).
Zero hardcoded pixel coordinates; all screen parsing filters out Android 16 launcher taskbars.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from rocky_core.device import AndroidDevice, UiNode
from rocky_core.navigation import scroll_down
from rocky_core.viewport import app_nodes, sort_visual

from ..selectors import (
    FEATURE_SELECTORS,
    PACKAGE_NAME,
    detect_screen,
    make_nav_chain,
)

logger = logging.getLogger("rocky.bridge.included_health")


def extract_visible_records(nodes: Sequence[UiNode], *, limit: int = 25) -> list[dict[str, Any]]:
    """Extract clean, deduplicated visible content rows from the current app viewport."""
    pool = sort_visual(app_nodes(nodes, PACKAGE_NAME))
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for n in pool:
        if n.password:
            continue
        label = (n.text or n.content_desc or "").strip()
        if not label or len(label) < 2:
            continue
        if label in seen:
            continue
        seen.add(label)
        entry: dict[str, Any] = {"text": label}
        if n.short_id:
            entry["id"] = n.short_id
        if n.clickable:
            entry["clickable"] = True
        records.append(entry)
        if len(records) >= limit:
            break
    return records


def collect_scrolled_records(
    device: AndroidDevice,
    *,
    initial_nodes: Sequence[UiNode],
    limit: int = 25,
    max_scrolls: int = 2,
) -> list[dict[str, Any]]:
    """Collect deduplicated items across bounded vertical scrolls (viewport-relative, zero hardcoded pixels)."""
    collected = extract_visible_records(initial_nodes, limit=limit)
    seen = {r["text"] for r in collected}
    if len(collected) >= limit or max_scrolls <= 0:
        return collected

    for _ in range(max_scrolls):
        if len(collected) >= limit:
            break
        try:
            scroll_down(device, package_name=PACKAGE_NAME)
            more_nodes = device.dump_nodes()
        except Exception:
            break
        added = 0
        for rec in extract_visible_records(more_nodes, limit=limit):
            if rec["text"] not in seen:
                seen.add(rec["text"])
                collected.append(rec)
                added += 1
                if len(collected) >= limit:
                    break
        if added == 0:
            break
    return collected


def navigate_to_feature(
    device: AndroidDevice,
    *,
    nav_path: Sequence[str],
    anchor_ids: Sequence[str] = (),
) -> list[UiNode]:
    """Ensure target app is foreground and follow the grounded navigation path."""
    device.wake_screen()
    cur_pkg, _ = device.current_app()
    if cur_pkg != PACKAGE_NAME:
        device.launch_app(PACKAGE_NAME, stop_first=False, wait=1.8)

    nodes = device.dump_nodes()
    # Try returning to Home tab first if we are deep in another section
    home_chain = make_nav_chain("Home", ("tab-home", "tab_home", "tab_view_home"))
    if nav_path:
        home_node = home_chain.resolve(nodes, package=PACKAGE_NAME)
        if home_node is not None:
            device.tap_node(home_node, pause=0.8)
            nodes = device.dump_nodes()

    for step in nav_path:
        chain = make_nav_chain(step, anchor_ids)
        target = chain.resolve(nodes, package=PACKAGE_NAME)
        if target is not None:
            device.tap_node(target, pause=1.2)
            nodes = device.dump_nodes()
        else:
            logger.debug("Nav step %r not found directly on current screen; continuing.", step)
    return nodes

def get_documents(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """List medical documents and uploaded records in Included Health."""
    meta = FEATURE_SELECTORS.get('get_documents', {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": 'get_documents',
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }

def read_document(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """Open and extract text from an Included Health document."""
    meta = FEATURE_SELECTORS.get('read_document', {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": 'read_document',
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }

def get_labs_and_imaging(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """List laboratory results and imaging reports."""
    meta = FEATURE_SELECTORS.get('get_labs_and_imaging', {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": 'get_labs_and_imaging',
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }

def get_prescriptions(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """List current and historical prescriptions in Included Health."""
    meta = FEATURE_SELECTORS.get('get_prescriptions', {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": 'get_prescriptions',
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }

def get_cases(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """List active and closed care coordination cases."""
    meta = FEATURE_SELECTORS.get('get_cases', {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": 'get_cases',
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }

def get_doctor_recommendations(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """Read provider recommendations prepared by Included Health."""
    meta = FEATURE_SELECTORS.get('get_doctor_recommendations', {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": 'get_doctor_recommendations',
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }

def get_claims_history(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """Read insurance claims history and benefit breakdowns."""
    meta = FEATURE_SELECTORS.get('get_claims_history', {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": 'get_claims_history',
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }

def list_messages(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """List Included Health care team message threads."""
    meta = FEATURE_SELECTORS.get('list_messages', {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": 'list_messages',
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }

def read_message(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """Open a care team thread and read message contents."""
    meta = FEATURE_SELECTORS.get('read_message', {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": 'read_message',
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }

