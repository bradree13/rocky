"""Google Voice messaging flows: list threads, read conversations, send/reply messages."""

from __future__ import annotations

import re
import time
from collections.abc import Sequence

from rocky_core.device import AndroidDevice, UiNode
from ..models import (
    ChatMessage,
    MessagesListResult,
    MessageThreadSummary,
    ReadMessageResult,
    SendMessageResult,
)
from ..selectors import (
    GOOGLE_VOICE_PACKAGE,
    RID_FAB,
    RID_MSG_AVATAR,
    RID_MSG_NAME,
    RID_MSG_PREVIEW,
    RID_MSG_TIME,
    find_all_by_short_id,
    find_by_label,
    find_by_short_id,
    find_clickable_ancestor,
    find_edit_texts,
)
from .common import (
    DeviceLockedError,
    SessionRequiredError,
    navigate_to_messages,
    page_fingerprint,
    scroll_page_down,
    scroll_page_up,
    wait_settled,
)

MESSAGES_EMPTY_PHRASES = (
    "no messages",
    "you have no messages",
    "start a conversation",
)

CHAT_PLACEHOLDER_TEXTS = {
    "text message",
    "send a message",
    "sms",
    "mms",
}

TIMESTAMP_RE = re.compile(
    r"^(?:"
    r"(?:Today|Yesterday|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|"
    r"Mon|Tue|Wed|Thu|Fri|Sat|Sun|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:,\s*\d{4})?)"
    r"(?:\s*[•·,]\s*(?:[01]?\d|2[0-3]):[0-5]\d(?:\s*(?:AM|PM))?)?"
    r"|(?:[01]?\d|2[0-3]):[0-5]\d(?:\s*(?:AM|PM))?"
    r")$",
    re.IGNORECASE,
)


def _normalize_digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _is_empty_messages(nodes: Sequence[UiNode]) -> bool:
    return any(
        any(p in n.label.lower() for p in MESSAGES_EMPTY_PHRASES)
        for n in nodes
        if n.package == GOOGLE_VOICE_PACKAGE and n.label
    )


def parse_message_threads_from_nodes(
    nodes: Sequence[UiNode],
) -> list[tuple[MessageThreadSummary, UiNode]]:
    """Parse conversation rows from the Google Voice Messages tab.

    Supports both Google Voice's classic RecyclerView layout (with `conversationlist_item_*`
    resource IDs) and its newer Jetpack Compose layout (clickable `View` rows without resource IDs).
    """
    name_nodes = find_all_by_short_id(nodes, RID_MSG_NAME)
    if name_nodes:
        return _parse_classic_message_threads(nodes, name_nodes)
    return _parse_compose_message_threads(nodes)


def _parse_classic_message_threads(
    nodes: Sequence[UiNode],
    name_nodes: list[UiNode],
) -> list[tuple[MessageThreadSummary, UiNode]]:
    time_nodes = find_all_by_short_id(nodes, RID_MSG_TIME)
    preview_nodes = find_all_by_short_id(nodes, RID_MSG_PREVIEW)
    avatar_nodes = find_all_by_short_id(nodes, RID_MSG_AVATAR)

    row_containers = [
        n
        for n in nodes
        if n.package == GOOGLE_VOICE_PACKAGE
        and n.clickable
        and n.short_class in {"RelativeLayout", "FrameLayout", "LinearLayout", "ViewGroup", "View"}
        and (n.bounds[2] - n.bounds[0]) >= 500
        and 60 <= (n.bounds[3] - n.bounds[1]) <= 260
    ]

    name_nodes.sort(key=lambda n: n.bounds[1])

    results: list[tuple[MessageThreadSummary, UiNode]] = []
    for name_node in name_nodes:
        name = name_node.text.strip()
        if not name:
            continue

        nx, ny = name_node.center
        row_node: UiNode | None = None
        for c in row_containers:
            if c.bounds[0] <= nx <= c.bounds[2] and c.bounds[1] <= ny <= c.bounds[3]:
                row_node = c
                break

        if row_node is not None:
            ry1, ry2 = row_node.bounds[1] - 6, row_node.bounds[3] + 6
        else:
            ry1, ry2 = name_node.bounds[1] - 30, name_node.bounds[3] + 90
            row_node = name_node

        ts = next(
            (t.text.strip() for t in time_nodes if ry1 <= t.center[1] <= ry2 and t.text.strip()),
            None,
        )
        preview = next(
            (p.text.strip() for p in preview_nodes if ry1 <= p.center[1] <= ry2 and p.text.strip()),
            None,
        )
        avatar = next(
            (a for a in avatar_nodes if ry1 <= a.center[1] <= ry2),
            None,
        )

        unread = name_node.content_desc.strip().lower().startswith("unread:")
        is_group = bool(
            avatar and "people in this conversation" in avatar.content_desc.lower()
        )

        results.append(
            (
                MessageThreadSummary(
                    index=len(results),
                    name=name,
                    preview=preview,
                    timestamp=ts,
                    unread=unread,
                    is_group=is_group,
                ),
                row_node,
            )
        )

    return results


def _parse_compose_message_threads(
    nodes: Sequence[UiNode],
) -> list[tuple[MessageThreadSummary, UiNode]]:
    """Parse Jetpack Compose conversation rows (no resource IDs) on the Messages tab."""
    gv_nodes = [n for n in nodes if n.package == GOOGLE_VOICE_PACKAGE]

    # Identify bottom nav bar y-coordinate so we exclude bottom tabs
    nav_y = min(
        (n.bounds[1] for n in gv_nodes if n.short_id in {"navigation_bar_item_large_label_view", "navigation_bar_item_small_label_view"}),
        default=1770,
    ) - 80

    row_containers = [
        n
        for n in gv_nodes
        if n.clickable
        and n.short_class in {"View", "ViewGroup", "RelativeLayout", "FrameLayout", "LinearLayout"}
        and 130 <= n.bounds[1] <= nav_y
        and (n.bounds[2] - n.bounds[0]) >= 500
        and 70 <= (n.bounds[3] - n.bounds[1]) <= 220
    ]
    row_containers.sort(key=lambda n: n.bounds[1])

    text_nodes = [
        n for n in gv_nodes if "TextView" in n.class_name and n.text.strip()
    ]
    button_nodes = [
        n for n in gv_nodes if "Button" in n.class_name and n.content_desc
    ]

    results: list[tuple[MessageThreadSummary, UiNode]] = []
    for row in row_containers:
        rx1, ry1, rx2, ry2 = row.bounds
        row_width = rx2 - rx1

        row_texts = [
            tn
            for tn in text_nodes
            if rx1 - 6 <= tn.center[0] <= rx2 + 6 and ry1 - 6 <= tn.center[1] <= ry2 + 6
        ]
        if not row_texts:
            continue

        avatar_btn = next(
            (
                b
                for b in button_nodes
                if rx1 - 6 <= b.center[0] <= rx2 + 6
                and ry1 - 6 <= b.center[1] <= ry2 + 6
                and (
                    "view profile for" in b.content_desc.lower()
                    or "people in this conversation" in b.content_desc.lower()
                )
            ),
            None,
        )
        # Require an avatar button so we don't accidentally match non-thread banners
        if avatar_btn is None:
            continue

        # Partition TextViews: timestamp sits on the right side (x1 > 65% of row), name is top-left, preview is bottom-left
        right_texts = [t for t in row_texts if (t.bounds[0] - rx1) >= row_width * 0.65]
        left_texts = [t for t in row_texts if t not in right_texts]
        left_texts.sort(key=lambda t: (t.bounds[1], t.bounds[0]))

        if not left_texts:
            continue

        name_node = left_texts[0]
        name = name_node.text.strip()
        preview = left_texts[1].text.strip() if len(left_texts) >= 2 else None
        ts = right_texts[0].text.strip() if right_texts else None

        unread = name_node.content_desc.strip().lower().startswith("unread:")
        is_group = "people in this conversation" in avatar_btn.content_desc.lower()

        results.append(
            (
                MessageThreadSummary(
                    index=len(results),
                    name=name,
                    preview=preview,
                    timestamp=ts,
                    unread=unread,
                    is_group=is_group,
                ),
                row,
            )
        )

    return results


def parse_chat_messages_from_nodes(
    nodes: Sequence[UiNode],
    *,
    screen_width: int = 1200,
    default_sender: str | None = None,
) -> tuple[str | None, list[ChatMessage]]:
    """Parse chronological chat messages from an open Google Voice conversation screen."""
    gv_nodes = [n for n in nodes if n.package == GOOGLE_VOICE_PACKAGE]

    # Top bar header title: Google Voice Compose emits chat bubbles before the top bar in XML,
    # so anchor to the 'Go back'/'Navigate up' icon (or pick the topmost TextView in the top bar).
    back_node = next(
        (
            n
            for n in gv_nodes
            if n.content_desc.strip().lower() in {"go back", "navigate up"}
            and n.bounds[1] <= 160
        ),
        None,
    )
    if back_node is not None:
        hdr_candidates = [
            n
            for n in gv_nodes
            if "TextView" in n.class_name
            and n.text.strip()
            and back_node.bounds[1] - 12 <= n.bounds[1] <= back_node.bounds[3] + 12
        ]
    else:
        hdr_candidates = [
            n
            for n in gv_nodes
            if "TextView" in n.class_name and n.text.strip() and 24 <= n.bounds[1] <= 145
        ]
    hdr_candidates.sort(key=lambda n: (n.bounds[1], n.bounds[0]))
    header_node = hdr_candidates[0] if hdr_candidates else None
    header_title: str | None = header_node.text.strip() if header_node is not None else None
    header_bottom = max(
        header_node.bounds[3] if header_node is not None else 0,
        back_node.bounds[3] if back_node is not None else 0,
    )
    chat_min_y = max(header_bottom + 8, 76) if header_bottom > 0 else 145

    # Find composer top edge (EditText or bottom composer icons like 'Add image' / 'Send message')
    edit_texts = find_edit_texts(gv_nodes)
    composer_anchors = [e.bounds[1] for e in edit_texts] + [
        n.bounds[1]
        for n in gv_nodes
        if n.content_desc.strip().lower() in {"add image", "take picture", "send message"}
        and n.bounds[1] > chat_min_y + 100
    ]
    input_top_y = min(composer_anchors) if composer_anchors else 1780

    # All TextViews inside the scrollable message viewport
    text_nodes = [
        n
        for n in gv_nodes
        if "TextView" in n.class_name
        and n.text.strip()
        and n is not header_node
        and chat_min_y <= n.bounds[1] < input_top_y - 8
    ]

    # Google Voice Compose layouts chat items bottom-to-top in XML; sort top-to-bottom
    text_nodes.sort(key=lambda n: (n.bounds[1], n.bounds[0]))

    # Track clickable bubble containers to distinguish sender labels from message bubbles
    bubble_containers = [
        n
        for n in gv_nodes
        if n.clickable
        and chat_min_y <= n.bounds[1] < input_top_y - 8
        and (n.bounds[2] - n.bounds[0]) >= 40
        and (n.bounds[3] - n.bounds[1]) >= 40
    ]

    def _enclosing_bubble(tn: UiNode) -> UiNode | None:
        cx, cy = tn.center
        matches = [
            b
            for b in bubble_containers
            if b.bounds[0] - 4 <= cx <= b.bounds[2] + 4
            and b.bounds[1] - 4 <= cy <= b.bounds[3] + 4
        ]
        if not matches:
            return None
        return min(matches, key=lambda b: (b.bounds[2] - b.bounds[0]) * (b.bounds[3] - b.bounds[1]))

    peer_name = header_title or default_sender
    messages: list[ChatMessage] = []
    current_timestamp: str | None = None
    pending_sender: str | None = None

    for tn in text_nodes:
        txt = tn.text.strip()
        if not txt or txt.lower() in CHAT_PLACEHOLDER_TEXTS:
            continue

        # Centered timestamp / date divider
        center_x = tn.center[0]
        is_centered = abs(center_x - screen_width / 2) <= screen_width * 0.14
        if TIMESTAMP_RE.match(txt) or (is_centered and "•" in txt and len(txt) <= 45):
            current_timestamp = txt
            continue

        bubble = _enclosing_bubble(tn)
        ref_bounds = bubble.bounds if bubble is not None else tn.bounds
        x1, _, x2, _ = ref_bounds

        # Small non-bubble label immediately above a left-aligned bubble in group chats = sender name
        if bubble is None and x1 <= screen_width * 0.2 and len(txt) <= 35 and (x2 - x1) < screen_width * 0.4:
            # Skip delivery status lines like "Sent" / "Delivered" / "Sending..."
            if txt.lower() in {"sent", "delivered", "sending...", "not sent", "mms", "sms"}:
                continue
            pending_sender = txt
            continue

        # Skip small delivery-status text flush-right outside a bubble
        if bubble is None and txt.lower() in {"sent", "delivered", "sending...", "not sent"}:
            continue

        # Determine direction from horizontal alignment
        dist_left = x1
        dist_right = max(0, screen_width - x2)
        if dist_right <= screen_width * 0.12 and dist_left > screen_width * 0.12:
            direction = "outgoing"
            sender = "You"
            pending_sender = None
        elif dist_left <= screen_width * 0.15:
            direction = "incoming"
            sender = pending_sender or peer_name
            pending_sender = None
        else:
            direction = "unknown"
            sender = pending_sender or peer_name
            pending_sender = None

        messages.append(
            ChatMessage(
                sender=sender,
                direction=direction,
                timestamp=current_timestamp,
                body=txt,
            )
        )

    return header_title, messages


def _matches_thread(thread: MessageThreadSummary, query: str) -> bool:
    q = query.strip().lower()
    if not q:
        return False
    haystack = " ".join(filter(None, [thread.name, thread.preview, thread.timestamp])).lower()
    if q in haystack:
        return True
    # Also allow matching phone numbers regardless of punctuation (e.g. "2092976709" vs "(209) 297-6709")
    q_digits = _normalize_digits(q)
    if len(q_digits) >= 4 and q_digits in _normalize_digits(thread.name):
        return True
    return False


def _open_matching_thread(
    device: AndroidDevice,
    *,
    query: str | None = None,
    index: int | None = None,
    max_scrolls: int = 8,
) -> tuple[MessageThreadSummary | None, list[UiNode]]:
    """Navigate to Messages tab and open a thread matching query or 0-based index."""
    nodes = navigate_to_messages(device)
    seen_keys: set[tuple[str, str | None, str | None]] = set()
    seen_count = 0
    prev_fp: tuple[str, ...] | None = None

    for _ in range(max_scrolls):
        parsed_rows = parse_message_threads_from_nodes(nodes)
        for thread, row_node in parsed_rows:
            key = (thread.name, thread.preview, thread.timestamp)
            if key in seen_keys:
                continue
            seen_keys.add(key)

            cur_idx = seen_count
            seen_count += 1

            matched = False
            if index is not None and cur_idx == index:
                matched = True
            elif query is not None and _matches_thread(thread, query):
                matched = True

            if matched:
                device.tap_node(row_node, pause=1.8)
                return thread.model_copy(update={"index": cur_idx}), wait_settled(device, timeout=10.0)

        if _is_empty_messages(nodes):
            break
        fp = page_fingerprint(nodes)
        if fp == prev_fp:
            break
        prev_fp = fp
        scroll_page_down(device)
        nodes = device.dump_nodes()

    return None, nodes


def list_messages_flow(
    device: AndroidDevice,
    *,
    limit: int = 20,
    unread_only: bool = False,
    max_scrolls: int = 8,
) -> MessagesListResult:
    """List conversation threads in Google Voice Messages."""
    try:
        nodes = navigate_to_messages(device)
    except DeviceLockedError as exc:
        return MessagesListResult(status="device_locked", message=str(exc))
    except SessionRequiredError as exc:
        return MessagesListResult(status="not_logged_in", message=str(exc))
    except Exception as exc:
        return MessagesListResult(status="error", message=f"Failed to open Messages: {exc}")

    collected: list[MessageThreadSummary] = []
    seen_keys: set[tuple[str, str | None, str | None]] = set()
    seen_total = 0
    prev_fp: tuple[str, ...] | None = None

    for _ in range(max_scrolls):
        if _is_empty_messages(nodes) and not parse_message_threads_from_nodes(nodes):
            break
        for thread, _ in parse_message_threads_from_nodes(nodes):
            key = (thread.name, thread.preview, thread.timestamp)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            idx = seen_total
            seen_total += 1
            if unread_only and not thread.unread:
                continue
            collected.append(thread.model_copy(update={"index": idx}))
            if len(collected) >= limit:
                break
        if len(collected) >= limit:
            break
        fp = page_fingerprint(nodes)
        if fp == prev_fp:
            break
        prev_fp = fp
        scroll_page_down(device)
        nodes = device.dump_nodes()

    return MessagesListResult(
        status="ok",
        message=(
            f"Found {len(collected)} {'unread ' if unread_only else ''}message thread(s)."
            if collected
            else f"No {'unread ' if unread_only else ''}message threads found."
        ),
        threads=collected,
    )


def read_message_flow(
    device: AndroidDevice,
    *,
    query: str | None = None,
    index: int | None = None,
    limit: int = 30,
    max_scrolls: int = 5,
) -> ReadMessageResult:
    """Open a Google Voice conversation thread and extract its chronological messages."""
    try:
        thread, nodes = _open_matching_thread(device, query=query, index=index)
    except DeviceLockedError as exc:
        return ReadMessageResult(status="device_locked", message=str(exc))
    except SessionRequiredError as exc:
        return ReadMessageResult(status="not_logged_in", message=str(exc))
    except Exception as exc:
        return ReadMessageResult(status="error", message=f"Failed to open message thread: {exc}")

    if thread is None:
        return ReadMessageResult(
            status="not_found",
            message=f"No message thread matched query={query!r}, index={index!r}.",
        )

    screen_width, _ = device.screen_size()
    header_title, latest_msgs = parse_chat_messages_from_nodes(
        nodes,
        screen_width=screen_width,
        default_sender=thread.name,
    )

    all_msgs: list[ChatMessage] = list(latest_msgs)
    seen = {(m.sender, m.direction, m.timestamp, m.body) for m in all_msgs}
    prev_fp = page_fingerprint(nodes)

    for _ in range(max_scrolls):
        if len(all_msgs) >= limit:
            break
        scroll_page_up(device, scale=0.6, pause=0.8)
        older_nodes = device.dump_nodes()
        fp = page_fingerprint(older_nodes)
        if fp == prev_fp:
            break
        prev_fp = fp
        _, older_msgs = parse_chat_messages_from_nodes(
            older_nodes,
            screen_width=screen_width,
            default_sender=thread.name,
        )
        prepended: list[ChatMessage] = []
        for m in older_msgs:
            key = (m.sender, m.direction, m.timestamp, m.body)
            if key not in seen:
                seen.add(key)
                prepended.append(m)
        if not prepended:
            break
        all_msgs = prepended + all_msgs

    if len(all_msgs) > limit:
        all_msgs = all_msgs[-limit:]

    return ReadMessageResult(
        status="ok",
        message=f"Read {len(all_msgs)} message(s) in thread {header_title or thread.name!r}.",
        thread_title=header_title or thread.name,
        messages=all_msgs,
    )


def _select_new_message_recipient(
    device: AndroidDevice,
    recipient: str,
) -> tuple[bool, list[UiNode], str]:
    """From Messages tab, tap FAB, enter recipient in To:, and navigate to the message composer."""
    nodes = navigate_to_messages(device)
    fab = find_by_short_id(nodes, (RID_FAB,)) or find_by_label(
        nodes, ("Send a message",), clickable_only=True, exact=False
    )
    if fab is None:
        return False, nodes, "Could not find the 'Send a message' button on the Messages tab."

    device.tap_node(fab, pause=1.5)
    compose_nodes = wait_settled(device, timeout=8.0)

    edit_texts = find_edit_texts(compose_nodes)
    if not edit_texts:
        return False, compose_nodes, "Could not find the 'To:' recipient field on New message screen."

    to_field = min(edit_texts, key=lambda n: n.bounds[1])
    device.set_field_text(to_field, recipient.strip(), clear_first=True)
    time.sleep(1.2)

    after_nodes = device.dump_nodes()
    gv_nodes = [n for n in after_nodes if n.package == GOOGLE_VOICE_PACKAGE]

    # Check if a contact suggestion row appeared below the To: bar (y >= 240)
    suggestion_rows = [
        n
        for n in gv_nodes
        if n.clickable
        and n.bounds[1] >= max(to_field.bounds[3] + 4, 140)
        and (n.bounds[2] - n.bounds[0]) >= 360
        and 48 <= (n.bounds[3] - n.bounds[1]) <= 200
    ]
    suggestion_rows.sort(key=lambda n: n.bounds[1])

    q_lower = recipient.strip().lower()
    q_digits = _normalize_digits(recipient)
    chosen_suggestion: UiNode | None = None
    if suggestion_rows:
        # Prefer a suggestion whose child text matches the recipient name or digits
        for row in suggestion_rows:
            rx1, ry1, rx2, ry2 = row.bounds
            row_texts = [
                t.text.strip()
                for t in gv_nodes
                if "TextView" in t.class_name
                and t.text.strip()
                and rx1 <= t.center[0] <= rx2
                and ry1 <= t.center[1] <= ry2
            ]
            combined = " ".join(row_texts).lower()
            if q_lower in combined or (len(q_digits) >= 4 and q_digits in _normalize_digits(combined)):
                chosen_suggestion = row
                break
        if chosen_suggestion is None:
            chosen_suggestion = suggestion_rows[0]

    if chosen_suggestion is not None:
        device.tap_node(chosen_suggestion, pause=1.2)
        after_nodes = device.dump_nodes()

    # If a 'Next' button is visible in the top bar, tap it to proceed to the message composer
    next_label = find_by_label(after_nodes, ("Next",), clickable_only=False, exact=True)
    if next_label is not None:
        next_btn = find_clickable_ancestor(after_nodes, next_label, max_height=160)
        device.tap_node(next_btn, pause=1.5)
        after_nodes = wait_settled(device, timeout=8.0)

    # Confirm we reached a message composer (not still on New message To: screen)
    composer_edits = [
        e for e in find_edit_texts(after_nodes) if e.bounds[1] >= 400
    ]
    if not composer_edits:
        # Fallback: press Enter on the To: field and re-check
        device.press_enter(pause=1.2)
        after_nodes = device.dump_nodes()
        next_label = find_by_label(after_nodes, ("Next",), clickable_only=False, exact=True)
        if next_label is not None:
            device.tap_node(find_clickable_ancestor(after_nodes, next_label, max_height=160), pause=1.5)
            after_nodes = wait_settled(device, timeout=8.0)

    return True, after_nodes, "ok"


def send_message_flow(
    device: AndroidDevice,
    *,
    body: str,
    recipient: str | None = None,
    thread_query: str | None = None,
    thread_index: int | None = None,
    auto_send: bool = False,
) -> SendMessageResult:
    """Compose (and optionally send) a text message in Google Voice.

    Provide either:
      - `recipient` (phone number or contact name) to start/open a message to that recipient, OR
      - `thread_query` / `thread_index` to reply inside an existing conversation thread.

    When `auto_send=False` (default), enters the text into Google Voice's composer on the Android
    device and stops so the user can review and tap Send manually. Set `auto_send=True` to tap
    the Send button automatically.
    """
    cleaned_body = body.strip()
    if not cleaned_body:
        return SendMessageResult(
            status="error",
            message="Message body cannot be empty.",
        )

    if recipient is None and thread_query is None and thread_index is None:
        return SendMessageResult(
            status="error",
            message="Provide 'recipient' (phone number or contact name), 'thread_query', or 'thread_index'.",
            body=cleaned_body,
        )

    try:
        if recipient is not None and thread_query is None and thread_index is None:
            ok, conv_nodes, err_msg = _select_new_message_recipient(device, recipient)
            if not ok:
                return SendMessageResult(
                    status="error",
                    message=err_msg,
                    recipient_or_thread=recipient,
                    body=cleaned_body,
                )
            target_label = recipient.strip()
        else:
            thread, conv_nodes = _open_matching_thread(
                device,
                query=thread_query,
                index=thread_index,
            )
            if thread is None:
                return SendMessageResult(
                    status="not_found",
                    message=(
                        f"No message thread matched thread_query={thread_query!r}, "
                        f"thread_index={thread_index!r}."
                    ),
                    body=cleaned_body,
                )
            target_label = thread.name
    except DeviceLockedError as exc:
        return SendMessageResult(status="device_locked", message=str(exc), body=cleaned_body)
    except SessionRequiredError as exc:
        return SendMessageResult(status="not_logged_in", message=str(exc), body=cleaned_body)
    except Exception as exc:
        return SendMessageResult(
            status="error",
            message=f"Failed to open conversation for sending: {exc}",
            body=cleaned_body,
        )

    edit_texts = find_edit_texts(conv_nodes)
    # Exclude the top "To:" EditText (y < 250) in case recipient selection didn't advance
    composer_candidates = [e for e in edit_texts if e.bounds[1] >= 250]
    if not composer_candidates:
        return SendMessageResult(
            status="error",
            message=(
                f"Could not locate the message composer for {target_label!r}. "
                "The recipient may not have been accepted yet."
            ),
            recipient_or_thread=target_label,
            body=cleaned_body,
        )

    composer = max(composer_candidates, key=lambda n: n.bounds[1])
    device.set_field_text(composer, cleaned_body, clear_first=True)
    time.sleep(0.5)

    if not auto_send:
        return SendMessageResult(
            status="ready_to_send",
            message=(
                f"Message filled into {target_label!r} on the Android device and ready to send. "
                "Review it on the device and tap Send, or re-run with auto_send=True."
            ),
            recipient_or_thread=target_label,
            body=cleaned_body,
            sent=False,
        )

    refreshed = device.dump_nodes()
    send_label = find_by_label(refreshed, ("Send message", "Send"), clickable_only=False, exact=True)
    if send_label is None:
        device.hide_keyboard()
        time.sleep(0.5)
        refreshed = device.dump_nodes()
        send_label = find_by_label(refreshed, ("Send message", "Send"), clickable_only=False, exact=True)

    if send_label is None:
        return SendMessageResult(
            status="error",
            message="Entered message text but could not find the 'Send message' button.",
            recipient_or_thread=target_label,
            body=cleaned_body,
            sent=False,
        )

    send_btn = find_clickable_ancestor(refreshed, send_label, max_height=180)
    device.tap_node(send_btn, pause=1.8)
    return SendMessageResult(
        status="sent",
        message=f"Sent Google Voice message to {target_label!r}.",
        recipient_or_thread=target_label,
        body=cleaned_body,
        sent=True,
    )
