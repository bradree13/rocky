"""Messaging flows: list inbox/sent/trash, read threads, compose & send (manual or auto)."""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from typing import Literal

from ..config import AppConfig
from rocky_core.device import AndroidDevice, UiNode
from rocky_core.viewport import ViewportMetrics, filter_non_system_nodes
from ..models import (
    MessageDetail,
    MessagesListResult,
    MessageSummary,
    ReadMessageResult,
    SendMessageResult,
)
from ..selectors import find_by_label, find_by_resource_id, find_edit_texts
from .common import (
    DeviceLockedError,
    SessionRequiredError,
    navigate_to_tile,
    page_fingerprint,
    parse_portal_date,
    scroll_page_down,
    wait_not_loading,
)

SUBJECT_FIELD_IDS = ("id_subject",)
MESSAGE_BODY_IDS = ("id_message",)
SEND_BUTTON_IDS = ("sendMessageButton",)

MESSAGING_STATIC_TEXTS = {
    "inbox",
    "sent",
    "trash",
    "send a message",
    "new message",
    "back to inbox",
    "my portal.",
    "skip to content",
    "more options",
    "toggle menu",
    "logo",
}

EMPTY_FOLDER_PHRASES = (
    "no messages received",
    "no messages sent",
    "no messages in trash",
    "no messages found",
    "no messages",
)


def select_recipient(
    device: AndroidDevice,
    doctor_name: str,
    doctor_office: str | None = None,
) -> str:
    """Type into the Terra Select recipient autocomplete and tap the best matching provider."""
    nodes = device.dump_nodes()
    recip_input = next(
        (
            n
            for n in nodes
            if "EditText" in n.class_name
            and (
                "select a recipient" in n.hint.lower()
                or "navigate to options" in n.hint.lower()
            )
        ),
        None,
    )
    if recip_input is None:
        # Fallback: EditText located below "To" or "Send request to:" (and not id_readOnlyField)
        recip_input = next(
            (
                n
                for n in find_edit_texts(nodes)
                if n.resource_id not in {"id_readOnlyField", "id_subject", "id_message", "id_time", "id_reason", "id_phone"}
                and n.bounds[1] < ViewportMetrics.from_nodes(nodes).y_ratio(0.55)
            ),
            None,
        )
    if recip_input is None:
        raise RuntimeError("Could not locate the recipient input field.")

    # Choose a clean single search token (prefer last name, e.g. 'Novacek' from 'Joan Novacek')
    tokens = [t for t in re.findall(r"[A-Za-z]+", doctor_name) if len(t) >= 2]
    search_token = tokens[-1] if tokens else doctor_name.strip()

    device.tap_node(recip_input, pause=0.45)
    device.dismiss_autofill_dialog()
    # Clear any existing text and type the search token using input text so JS typeahead fires
    dels = " ".join(["KEYCODE_DEL"] * 20)
    device.shell(f"input keyevent KEYCODE_MOVE_END {dels}")
    device.shell(f"input text {search_token}")

    # Poll briefly for terra-select-option-* dropdown items to appear
    options: list[UiNode] = []
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        time.sleep(0.7)
        cur = device.dump_nodes()
        options = [
            n
            for n in cur
            if n.resource_id.startswith("terra-select-option-") and n.text.strip()
        ]
        if options:
            break

    if not options:
        raise RuntimeError(
            f"No recipient options appeared when searching for {doctor_name!r} (token={search_token!r})."
        )

    best = _pick_best_recipient(options, doctor_name, doctor_office)
    selected_text = best.text.strip()
    device.tap_node(best, pause=0.8)
    return selected_text


def _pick_best_recipient(
    options: Sequence[UiNode],
    doctor_name: str,
    doctor_office: str | None,
) -> UiNode:
    name_tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9]+", doctor_name) if len(t) >= 2]
    office_tokens = (
        [t.lower() for t in re.findall(r"[A-Za-z0-9]+", doctor_office) if len(t) >= 2]
        if doctor_office
        else []
    )

    def score(node: UiNode) -> tuple[int, int]:
        low = node.text.lower()
        name_hits = sum(1 for t in name_tokens if t in low)
        office_hits = sum(1 for t in office_tokens if t in low)
        return (name_hits, office_hits)

    return max(options, key=score)


def _open_messaging_folder(
    device: AndroidDevice,
    folder: Literal["inbox", "sent", "trash"] = "inbox",
) -> list[UiNode]:
    nodes = navigate_to_tile(device, "Messaging", "messaging")
    if folder == "inbox":
        return nodes

    target_label = {"sent": "Sent", "trash": "Trash"}[folder]
    toggle = find_by_label(nodes, ("Toggle Menu",), clickable_only=True, exact=True)
    if toggle is None:
        raise RuntimeError("Could not find 'Toggle Menu' button in Messaging.")
    device.tap_node(toggle, pause=1.2)
    menu_nodes = device.dump_nodes()
    folder_item = find_by_label(menu_nodes, (target_label,), clickable_only=True, exact=True)
    if folder_item is None:
        raise RuntimeError(f"Could not find {target_label!r} in Messaging menu.")
    device.tap_node(folder_item, pause=2.0)
    return wait_not_loading(device, timeout=12.0)


def parse_message_list_from_nodes(nodes: Sequence[UiNode]) -> list[MessageSummary]:
    """Parse message rows visible in an Inbox, Sent, or Trash folder snapshot."""
    content = [
        n
        for n in filter_non_system_nodes(nodes)
        if n.bounds[1] >= ViewportMetrics.from_nodes(nodes).top_y
    ]

    for n in content:
        low = n.text.strip().lower()
        if any(phrase in low for phrase in EMPTY_FOLDER_PHRASES):
            return []

    # Message rows in Cerner HealtheLife contain a date string (e.g., 'Aug 03, 2026' or 'MM/DD/YYYY')
    # and clickable subject/thread links below the 'Send a message' button.
    send_btn_y = 700
    for n in content:
        if "send a message" in n.label.lower():
            send_btn_y = max(send_btn_y, n.bounds[3])

    row_nodes = [
        n
        for n in content
        if n.bounds[1] > send_btn_y
        and n.text.strip()
        and n.text.strip().lower() not in MESSAGING_STATIC_TEXTS
        and not all(ord(ch) >= 0xE000 for ch in n.text.strip())
    ]

    # Group contiguous text lines into cards using clickable rows or date markers
    summaries: list[MessageSummary] = []
    i = 0
    while i < len(row_nodes):
        node = row_nodes[i]
        if node.clickable or parse_portal_date(node.text) is None:
            subject = node.text.strip()
            sender: str | None = None
            msg_date: str | None = None
            snippet: str | None = None
            unread = "unread" in node.content_desc.lower()

            j = i + 1
            while j < len(row_nodes) and j < i + 6:
                nxt = row_nodes[j]
                if nxt.bounds[1] - row_nodes[j - 1].bounds[3] > 140:
                    break
                txt = nxt.text.strip()
                if txt == subject:
                    j += 1
                    continue
                if msg_date is None and (parse_portal_date(txt) is not None or re.search(r"\d{1,2}:\d{2}", txt)):
                    msg_date = txt
                elif sender is None:
                    sender = txt
                elif snippet is None:
                    snippet = txt
                j += 1

            summaries.append(
                MessageSummary(
                    subject=subject,
                    sender_or_recipient=sender,
                    date=msg_date,
                    snippet=snippet,
                    unread=unread,
                )
            )
            i = j
        else:
            i += 1

    return summaries


def list_messages_flow(
    device: AndroidDevice,
    *,
    folder: Literal["inbox", "sent", "trash"] = "inbox",
    limit: int = 20,
    max_scrolls: int = 8,
) -> MessagesListResult:
    """List messages from Inbox, Sent, or Trash in the Dignity Health Messaging section."""
    try:
        nodes = _open_messaging_folder(device, folder=folder)
    except DeviceLockedError as exc:
        return MessagesListResult(status="device_locked", message=str(exc), folder=folder)
    except SessionRequiredError as exc:
        return MessagesListResult(status="not_logged_in", message=str(exc), folder=folder)
    except Exception as exc:
        return MessagesListResult(status="error", message=f"Failed to open Messaging ({folder}): {exc}", folder=folder)

    collected: dict[tuple[str, str | None, str | None], MessageSummary] = {}
    order: list[tuple[str, str | None, str | None]] = []
    prev_fp: tuple[str, ...] | None = None
    stagnant = 0

    for _ in range(max_scrolls + 1):
        items = parse_message_list_from_nodes(nodes)
        for item in items:
            key = (item.subject.lower(), item.sender_or_recipient, item.date)
            if key not in collected:
                collected[key] = item
                order.append(key)
                if len(order) >= limit:
                    break
        if len(order) >= limit:
            break

        # If folder explicitly shows empty message banner, stop immediately
        if any(any(p in n.text.lower() for p in EMPTY_FOLDER_PHRASES) for n in nodes):
            break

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

    messages = [collected[k] for k in order[:limit]]
    return MessagesListResult(
        status="ok",
        message=f"Found {len(messages)} message(s) in {folder}.",
        folder=folder,
        messages=messages,
    )


def read_message_flow(
    device: AndroidDevice,
    subject_or_query: str,
    *,
    folder: Literal["inbox", "sent", "trash"] = "inbox",
    max_scrolls: int = 8,
) -> ReadMessageResult:
    """Open a message thread matching subject_or_query in the given folder and extract its text."""
    try:
        nodes = _open_messaging_folder(device, folder=folder)
    except DeviceLockedError as exc:
        return ReadMessageResult(status="device_locked", message=str(exc), folder=folder)
    except SessionRequiredError as exc:
        return ReadMessageResult(status="not_logged_in", message=str(exc), folder=folder)
    except Exception as exc:
        return ReadMessageResult(status="error", message=f"Failed to open Messaging ({folder}): {exc}", folder=folder)

    query_low = subject_or_query.strip().lower()
    target: UiNode | None = None
    prev_fp: tuple[str, ...] | None = None

    for _ in range(max_scrolls + 1):
        for n in nodes:
            if n.package == "com.android.systemui" or n.bounds[1] < 650:
                continue
            lbl = n.label.lower()
            if query_low and query_low in lbl:
                target = n
                break
        if target is not None:
            break
        if any(any(p in n.text.lower() for p in EMPTY_FOLDER_PHRASES) for n in nodes):
            break
        fp = page_fingerprint(nodes)
        if fp == prev_fp:
            break
        prev_fp = fp
        scroll_page_down(device, scale=0.65, pause=0.9)
        nodes = device.dump_nodes()

    if target is None:
        return ReadMessageResult(
            status="not_found",
            message=f"No message matching {subject_or_query!r} found in {folder}.",
            folder=folder,
        )

    device.tap_node(target, pause=2.5)
    detail_nodes = wait_not_loading(device, timeout=12.0)

    # Collect full thread text across scrolls
    lines: list[str] = []
    seen_lines: set[str] = set()
    prev_fp = None
    for _ in range(6):
        for n in detail_nodes:
            if n.package == "com.android.systemui" or n.bounds[1] < 320:
                continue
            txt = n.text.strip()
            if not txt or txt.lower() in MESSAGING_STATIC_TEXTS:
                continue
            if all(ord(ch) >= 0xE000 for ch in txt):
                continue
            if txt not in seen_lines:
                seen_lines.add(txt)
                lines.append(txt)
        fp = page_fingerprint(detail_nodes)
        if fp == prev_fp:
            break
        prev_fp = fp
        scroll_page_down(device, scale=0.65, pause=0.8)
        detail_nodes = device.dump_nodes()

    sender: str | None = None
    recipient: str | None = None
    msg_date: str | None = None
    body_lines: list[str] = []
    subject_line = subject_or_query

    idx = 0
    while idx < len(lines):
        line = lines[idx]
        low = line.lower()
        if low.startswith("from:"):
            sender = line.split(":", 1)[1].strip() or (lines[idx + 1] if idx + 1 < len(lines) else None)
        elif low.startswith("to:"):
            recipient = line.split(":", 1)[1].strip() or (lines[idx + 1] if idx + 1 < len(lines) else None)
        elif low.startswith("date:") or low.startswith("sent:"):
            msg_date = line.split(":", 1)[1].strip() or (lines[idx + 1] if idx + 1 < len(lines) else None)
        elif idx == 0 and len(line) < 120:
            subject_line = line
        else:
            body_lines.append(line)
        idx += 1

    return ReadMessageResult(
        status="ok",
        message=f"Loaded message thread {subject_line!r}.",
        folder=folder,
        detail=MessageDetail(
            subject=subject_line,
            sender=sender,
            recipient=recipient,
            date=msg_date,
            body="\n".join(body_lines),
        ),
    )


def send_message_flow(
    device: AndroidDevice,
    *,
    subject: str,
    body: str,
    recipient: str | None = None,
    recipient_office: str | None = None,
    auto_send: bool = False,
    config: AppConfig | None = None,
) -> SendMessageResult:
    """Compose a secure message in Dignity Health Messaging.

    When auto_send is False (default), fills out To, Subject, and Message and stops
    with the Send button visible so the user can press Send directly on the tablet.
    When auto_send is True, taps Send automatically.
    """
    cfg = config or AppConfig.from_env()
    target_doctor = (recipient or cfg.default_doctor_name).strip()
    target_office = recipient_office if recipient_office is not None else (
        cfg.default_doctor_office if recipient is None else None
    )

    if not subject.strip():
        return SendMessageResult(status="error", message="Subject cannot be empty.", recipient_query=target_doctor)
    if not body.strip():
        return SendMessageResult(status="error", message="Message body cannot be empty.", recipient_query=target_doctor, subject=subject)
    if len(body) > 1000:
        return SendMessageResult(
            status="error",
            message=f"Message body is {len(body)} characters; Dignity Health allows a maximum of 1000 characters.",
            recipient_query=target_doctor,
            subject=subject,
            body=body,
        )

    try:
        nodes = navigate_to_tile(device, "Messaging", "messaging")
    except DeviceLockedError as exc:
        return SendMessageResult(status="device_locked", message=str(exc), recipient_query=target_doctor, subject=subject, body=body)
    except SessionRequiredError as exc:
        return SendMessageResult(status="not_logged_in", message=str(exc), recipient_query=target_doctor, subject=subject, body=body)
    except Exception as exc:
        return SendMessageResult(status="error", message=f"Failed to open Messaging: {exc}", recipient_query=target_doctor, subject=subject, body=body)

    compose_btn = find_by_label(nodes, ("Send a message",), clickable_only=True, exact=True)
    if compose_btn is None:
        return SendMessageResult(
            status="error",
            message="Could not find 'Send a message' button in Messaging.",
            recipient_query=target_doctor,
            subject=subject,
            body=body,
        )

    device.tap_node(compose_btn, pause=2.0)
    nodes = wait_not_loading(device, timeout=12.0)

    try:
        selected_recipient = select_recipient(device, target_doctor, target_office)
    except Exception as exc:
        return SendMessageResult(
            status="error",
            message=f"Failed to select recipient {target_doctor!r}: {exc}",
            recipient_query=target_doctor,
            subject=subject,
            body=body,
        )

    nodes = device.dump_nodes()
    subject_field = find_by_resource_id(nodes, SUBJECT_FIELD_IDS, class_contains="EditText")
    if subject_field is None:
        return SendMessageResult(
            status="error",
            message="Could not locate the Subject field (id_subject).",
            recipient_query=target_doctor,
            recipient_selected=selected_recipient,
            subject=subject,
            body=body,
        )
    device.set_field_text(subject_field, subject, clear_first=True)

    nodes = device.dump_nodes()
    body_field = find_by_resource_id(nodes, MESSAGE_BODY_IDS, class_contains="EditText")
    if body_field is None:
        return SendMessageResult(
            status="error",
            message="Could not locate the Message field (id_message).",
            recipient_query=target_doctor,
            recipient_selected=selected_recipient,
            subject=subject,
            body=body,
        )
    device.set_field_text(body_field, body, clear_first=True)

    # Dismiss keyboard so the user (or auto_send) has an unobstructed view of the Send button
    device.press_back(pause=0.6)

    if not auto_send:
        return SendMessageResult(
            status="ready_to_send",
            message=(
                f"Message drafted on the tablet to '{selected_recipient}'. "
                "Review it on the tablet and tap 'Send' when ready, or call send_message with auto_send=True."
            ),
            recipient_query=target_doctor,
            recipient_selected=selected_recipient,
            subject=subject,
            body=body,
            sent=False,
        )

    nodes = device.dump_nodes()
    send_btn = find_by_resource_id(nodes, SEND_BUTTON_IDS) or find_by_label(
        nodes, ("Send",), clickable_only=True, exact=True
    )
    if send_btn is None:
        return SendMessageResult(
            status="error",
            message="Draft filled out, but could not locate the 'Send' button (sendMessageButton).",
            recipient_query=target_doctor,
            recipient_selected=selected_recipient,
            subject=subject,
            body=body,
            sent=False,
        )

    device.tap_node(send_btn, pause=2.5)
    wait_not_loading(device, timeout=12.0)
    return SendMessageResult(
        status="sent",
        message=f"Message sent to '{selected_recipient}'.",
        recipient_query=target_doctor,
        recipient_selected=selected_recipient,
        subject=subject,
        body=body,
        sent=True,
    )
