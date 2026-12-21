"""Phase B — Tier 2 Human-Gated / Pre-Approved Flows for Formhealth (`co.formhealth`).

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

def prepare_log_blood_pressure(
    device: AndroidDevice,
    *,
    payload: str = "",
    recipient: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Prepare Record a new blood pressure reading in the Vitals section. — navigates up to and strictly stops BEFORE the final commit button."""
    meta = FEATURE_SELECTORS.get('log_blood_pressure', {})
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
            "feature": 'log_blood_pressure',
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


def commit_log_blood_pressure(
    device: AndroidDevice,
    pending: PendingApproval,
) -> dict[str, Any]:
    """Commit Record a new blood pressure reading in the Vitals section. ONLY after server-side ApprovalEngine verification."""
    meta = FEATURE_SELECTORS.get('log_blood_pressure', {})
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
        "feature": 'log_blood_pressure',
        "boundary_tapped": tapped_label or None,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "confirmation_items": extract_visible_records(nodes, limit=12),
    }

def prepare_modify_appointment(
    device: AndroidDevice,
    *,
    payload: str = "",
    recipient: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Prepare Modify or reschedule an upcoming appointment with your care provider. — navigates up to and strictly stops BEFORE the final commit button."""
    meta = FEATURE_SELECTORS.get('modify_appointment', {})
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
            "feature": 'modify_appointment',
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


def commit_modify_appointment(
    device: AndroidDevice,
    pending: PendingApproval,
) -> dict[str, Any]:
    """Commit Modify or reschedule an upcoming appointment with your care provider. ONLY after server-side ApprovalEngine verification."""
    meta = FEATURE_SELECTORS.get('modify_appointment', {})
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
        "feature": 'modify_appointment',
        "boundary_tapped": tapped_label or None,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "confirmation_items": extract_visible_records(nodes, limit=12),
    }

def prepare_request_medication_refill(
    device: AndroidDevice,
    *,
    payload: str = "",
    recipient: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Prepare Submit a prescription refill request for a current or other medication. — navigates up to and strictly stops BEFORE the final commit button."""
    meta = FEATURE_SELECTORS.get('request_medication_refill', {})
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
            "feature": 'request_medication_refill',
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


def commit_request_medication_refill(
    device: AndroidDevice,
    pending: PendingApproval,
) -> dict[str, Any]:
    """Commit Submit a prescription refill request for a current or other medication. ONLY after server-side ApprovalEngine verification."""
    meta = FEATURE_SELECTORS.get('request_medication_refill', {})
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
        "feature": 'request_medication_refill',
        "boundary_tapped": tapped_label or None,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "confirmation_items": extract_visible_records(nodes, limit=12),
    }

def prepare_log_weight_entry(
    device: AndroidDevice,
    *,
    payload: str = "",
    recipient: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Prepare Add a new weight measurement to your Vitals weight history. — navigates up to and strictly stops BEFORE the final commit button."""
    meta = FEATURE_SELECTORS.get('log_weight_entry', {})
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
            "feature": 'log_weight_entry',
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


def commit_log_weight_entry(
    device: AndroidDevice,
    pending: PendingApproval,
) -> dict[str, Any]:
    """Commit Add a new weight measurement to your Vitals weight history. ONLY after server-side ApprovalEngine verification."""
    meta = FEATURE_SELECTORS.get('log_weight_entry', {})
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
        "feature": 'log_weight_entry',
        "boundary_tapped": tapped_label or None,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "confirmation_items": extract_visible_records(nodes, limit=12),
    }

def prepare_add_food_log_entry(
    device: AndroidDevice,
    *,
    payload: str = "",
    recipient: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Prepare Log a meal to your Food Log using text entry with optional meal type, date, and time. — navigates up to and strictly stops BEFORE the final commit button."""
    meta = FEATURE_SELECTORS.get('add_food_log_entry', {})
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
            "feature": 'add_food_log_entry',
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


def commit_add_food_log_entry(
    device: AndroidDevice,
    pending: PendingApproval,
) -> dict[str, Any]:
    """Commit Log a meal to your Food Log using text entry with optional meal type, date, and time. ONLY after server-side ApprovalEngine verification."""
    meta = FEATURE_SELECTORS.get('add_food_log_entry', {})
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
        "feature": 'add_food_log_entry',
        "boundary_tapped": tapped_label or None,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "confirmation_items": extract_visible_records(nodes, limit=12),
    }

def prepare_send_care_team_message(
    device: AndroidDevice,
    *,
    payload: str = "",
    recipient: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Prepare Send a message to the Support, Dietitian, or Medical team channel. — navigates up to and strictly stops BEFORE the final commit button."""
    meta = FEATURE_SELECTORS.get('send_care_team_message', {})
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
            "feature": 'send_care_team_message',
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


def commit_send_care_team_message(
    device: AndroidDevice,
    pending: PendingApproval,
) -> dict[str, Any]:
    """Commit Send a message to the Support, Dietitian, or Medical team channel. ONLY after server-side ApprovalEngine verification."""
    meta = FEATURE_SELECTORS.get('send_care_team_message', {})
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
        "feature": 'send_care_team_message',
        "boundary_tapped": tapped_label or None,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "confirmation_items": extract_visible_records(nodes, limit=12),
    }

def prepare_request_prescription_refill(
    device: AndroidDevice,
    *,
    payload: str = "",
    recipient: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Prepare Submits a prescription refill request for a current or other medication. — navigates up to and strictly stops BEFORE the final commit button."""
    meta = FEATURE_SELECTORS.get('request_prescription_refill', {})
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
            "feature": 'request_prescription_refill',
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


def commit_request_prescription_refill(
    device: AndroidDevice,
    pending: PendingApproval,
) -> dict[str, Any]:
    """Commit Submits a prescription refill request for a current or other medication. ONLY after server-side ApprovalEngine verification."""
    meta = FEATURE_SELECTORS.get('request_prescription_refill', {})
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
        "feature": 'request_prescription_refill',
        "boundary_tapped": tapped_label or None,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "confirmation_items": extract_visible_records(nodes, limit=12),
    }

