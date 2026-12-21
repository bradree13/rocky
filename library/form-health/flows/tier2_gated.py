"""Phase B — Tier 2 Human-Gated / Pre-Approved Flows for Form Health (Legacy Surface) (`co.formhealth`).

Every Tier 2 workflow is strictly split into:
  1. `prepare_*`: navigates up to (and NEVER taps) the final commitment button, returning live preview + SHA-256 screen digest.
  2. `commit_*`: invoked ONLY by server-side `ApprovalEngine` after human confirmation or verified pre-approval limits.
"""

from __future__ import annotations

from typing import Any

from rocky_core.approval import PendingApproval, compute_screen_digest, extract_order_total_usd
from rocky_core.device import AndroidDevice
from rocky_core.viewport import app_nodes

from ..selectors import FEATURE_SELECTORS, PACKAGE_NAME, detect_screen, make_nav_chain
from .tier1_safe import extract_visible_records, navigate_to_feature

def prepare_schedule_appointment(
    device: AndroidDevice,
    *,
    payload: str = "",
    recipient: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Prepare Schedule or reschedule a Form Health provider appointment (server-side gated). — navigates up to and strictly stops BEFORE the final commit button."""
    meta = FEATURE_SELECTORS.get('schedule_appointment', {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    text_to_enter = payload or note
    filled_field = False
    if text_to_enter:
        for n in app_nodes(nodes, PACKAGE_NAME):
            if "EditText" in (n.class_name or "") and not n.password and n.enabled:
                device.tap_node(n, pause=0.4)
                device.type_text(text_to_enter)
                nodes = device.dump_nodes()
                filled_field = True
                break
    boundary = meta.get("boundary_label") or ""
    boundary_visible = False
    if boundary:
        chain = make_nav_chain(boundary, meta.get("anchor_ids", []))
        boundary_visible = chain.resolve(nodes, package=PACKAGE_NAME) is not None
    digest = compute_screen_digest(nodes, PACKAGE_NAME)
    live_total = extract_order_total_usd(nodes, PACKAGE_NAME)
    return {
        "screen_digest": digest,
        "order_total_usd": live_total,
        "recipient": recipient or None,
        "preview": {
            "feature": 'schedule_appointment',
            "detected_screen": detect_screen(nodes, PACKAGE_NAME),
            "boundary_label": boundary or None,
            "boundary_visible": boundary_visible,
            "filled_field": filled_field,
            "payload_preview": text_to_enter[:160] if text_to_enter else "",
            "recipient": recipient or None,
            "order_total_usd": live_total,
            "visible_items": extract_visible_records(nodes, limit=15),
        },
    }


def commit_schedule_appointment(
    device: AndroidDevice,
    pending: PendingApproval,
) -> dict[str, Any]:
    """Commit Schedule or reschedule a Form Health provider appointment (server-side gated). ONLY after server-side ApprovalEngine verification."""
    meta = FEATURE_SELECTORS.get('schedule_appointment', {})
    nodes = device.dump_nodes()
    boundary = pending.boundary_label or meta.get("boundary_label") or ""
    tapped_label = ""
    if boundary:
        chain = make_nav_chain(boundary, meta.get("anchor_ids", []))
        btn = chain.resolve(nodes, package=PACKAGE_NAME)
        if btn is not None:
            device.tap_node(btn, pause=1.5)
            tapped_label = boundary
            nodes = device.dump_nodes()
    return {
        "status": "executed",
        "feature": 'schedule_appointment',
        "boundary_tapped": tapped_label or None,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "confirmation_items": extract_visible_records(nodes, limit=12),
    }

def prepare_request_refill(
    device: AndroidDevice,
    *,
    payload: str = "",
    recipient: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Prepare Submit a Form Health medication refill request (server-side gated). — navigates up to and strictly stops BEFORE the final commit button."""
    meta = FEATURE_SELECTORS.get('request_refill', {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    text_to_enter = payload or note
    filled_field = False
    if text_to_enter:
        for n in app_nodes(nodes, PACKAGE_NAME):
            if "EditText" in (n.class_name or "") and not n.password and n.enabled:
                device.tap_node(n, pause=0.4)
                device.type_text(text_to_enter)
                nodes = device.dump_nodes()
                filled_field = True
                break
    boundary = meta.get("boundary_label") or ""
    boundary_visible = False
    if boundary:
        chain = make_nav_chain(boundary, meta.get("anchor_ids", []))
        boundary_visible = chain.resolve(nodes, package=PACKAGE_NAME) is not None
    digest = compute_screen_digest(nodes, PACKAGE_NAME)
    live_total = extract_order_total_usd(nodes, PACKAGE_NAME)
    return {
        "screen_digest": digest,
        "order_total_usd": live_total,
        "recipient": recipient or None,
        "preview": {
            "feature": 'request_refill',
            "detected_screen": detect_screen(nodes, PACKAGE_NAME),
            "boundary_label": boundary or None,
            "boundary_visible": boundary_visible,
            "filled_field": filled_field,
            "payload_preview": text_to_enter[:160] if text_to_enter else "",
            "recipient": recipient or None,
            "order_total_usd": live_total,
            "visible_items": extract_visible_records(nodes, limit=15),
        },
    }


def commit_request_refill(
    device: AndroidDevice,
    pending: PendingApproval,
) -> dict[str, Any]:
    """Commit Submit a Form Health medication refill request (server-side gated). ONLY after server-side ApprovalEngine verification."""
    meta = FEATURE_SELECTORS.get('request_refill', {})
    nodes = device.dump_nodes()
    boundary = pending.boundary_label or meta.get("boundary_label") or ""
    tapped_label = ""
    if boundary:
        chain = make_nav_chain(boundary, meta.get("anchor_ids", []))
        btn = chain.resolve(nodes, package=PACKAGE_NAME)
        if btn is not None:
            device.tap_node(btn, pause=1.5)
            tapped_label = boundary
            nodes = device.dump_nodes()
    return {
        "status": "executed",
        "feature": 'request_refill',
        "boundary_tapped": tapped_label or None,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "confirmation_items": extract_visible_records(nodes, limit=12),
    }

def prepare_send_message(
    device: AndroidDevice,
    *,
    payload: str = "",
    recipient: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Prepare Send a message in a Form Health care channel (server-side gated). — navigates up to and strictly stops BEFORE the final commit button."""
    meta = FEATURE_SELECTORS.get('send_message', {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    text_to_enter = payload or note
    filled_field = False
    if text_to_enter:
        for n in app_nodes(nodes, PACKAGE_NAME):
            if "EditText" in (n.class_name or "") and not n.password and n.enabled:
                device.tap_node(n, pause=0.4)
                device.type_text(text_to_enter)
                nodes = device.dump_nodes()
                filled_field = True
                break
    boundary = meta.get("boundary_label") or ""
    boundary_visible = False
    if boundary:
        chain = make_nav_chain(boundary, meta.get("anchor_ids", []))
        boundary_visible = chain.resolve(nodes, package=PACKAGE_NAME) is not None
    digest = compute_screen_digest(nodes, PACKAGE_NAME)
    live_total = extract_order_total_usd(nodes, PACKAGE_NAME)
    return {
        "screen_digest": digest,
        "order_total_usd": live_total,
        "recipient": recipient or None,
        "preview": {
            "feature": 'send_message',
            "detected_screen": detect_screen(nodes, PACKAGE_NAME),
            "boundary_label": boundary or None,
            "boundary_visible": boundary_visible,
            "filled_field": filled_field,
            "payload_preview": text_to_enter[:160] if text_to_enter else "",
            "recipient": recipient or None,
            "order_total_usd": live_total,
            "visible_items": extract_visible_records(nodes, limit=15),
        },
    }


def commit_send_message(
    device: AndroidDevice,
    pending: PendingApproval,
) -> dict[str, Any]:
    """Commit Send a message in a Form Health care channel (server-side gated). ONLY after server-side ApprovalEngine verification."""
    meta = FEATURE_SELECTORS.get('send_message', {})
    nodes = device.dump_nodes()
    boundary = pending.boundary_label or meta.get("boundary_label") or ""
    tapped_label = ""
    if boundary:
        chain = make_nav_chain(boundary, meta.get("anchor_ids", []))
        btn = chain.resolve(nodes, package=PACKAGE_NAME)
        if btn is not None:
            device.tap_node(btn, pause=1.5)
            tapped_label = boundary
            nodes = device.dump_nodes()
    return {
        "status": "executed",
        "feature": 'send_message',
        "boundary_tapped": tapped_label or None,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "confirmation_items": extract_visible_records(nodes, limit=12),
    }

