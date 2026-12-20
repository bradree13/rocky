"""Google Voice screen detection and resource ID constants (backed by rocky-core)."""

from __future__ import annotations

from collections.abc import Sequence

from rocky_core.device import UiNode
from rocky_core.selectors import (
    find_all_by_short_id as _core_find_all_by_short_id,
    find_by_label as _core_find_by_label,
    find_by_resource_id as _core_find_by_resource_id,
    find_clickable_ancestor as _core_find_clickable_ancestor,
    find_edit_texts as _core_find_edit_texts,
)

GOOGLE_VOICE_PACKAGE = "com.google.android.apps.googlevoice"

RID_TOOLBAR = "toolbar"
RID_ACCOUNT_DISC = "selected_account_disc"
RID_FAB = "fab"
RID_NAV_SELECTED_LABEL = "navigation_bar_item_large_label_view"
RID_NAV_UNSELECTED_LABEL = "navigation_bar_item_small_label_view"

RID_MSG_AVATAR = "conversationlist_item_avatar"
RID_MSG_NAME = "conversationlist_item_conversation_name"
RID_MSG_TIME = "conversationlist_item_time"
RID_MSG_PREVIEW = "conversationlist_item_last_message_text"

RID_VM_AVATAR = "voicemail_avatar"
RID_VM_NAME = "voicemail_unexpanded_name"
RID_VM_WHEN = "voicemail_unexpanded_when"
RID_VM_SNIPPET = "voicemail_unexpanded_snippet"
RID_VM_DURATION = "voicemail_unexpanded_duration"
RID_CALL_NAME = "call_unexpanded_name"


def is_in_google_voice(nodes: Sequence[UiNode], current_package: str | None = None) -> bool:
    return current_package == GOOGLE_VOICE_PACKAGE or any(
        n.package == GOOGLE_VOICE_PACKAGE for n in nodes
    )


def is_authenticated_shell(nodes: Sequence[UiNode]) -> bool:
    gv_labels = {
        n.text.strip()
        for n in nodes
        if n.package == GOOGLE_VOICE_PACKAGE
        and n.short_id in {RID_NAV_SELECTED_LABEL, RID_NAV_UNSELECTED_LABEL}
    }
    return "Messages" in gv_labels and "Voicemail" in gv_labels


def extract_signed_in_account(nodes: Sequence[UiNode]) -> str | None:
    for n in nodes:
        if n.package == GOOGLE_VOICE_PACKAGE and n.short_id == RID_ACCOUNT_DISC and n.content_desc:
            first_line = n.content_desc.splitlines()[0].strip()
            if first_line.lower().startswith("signed in as "):
                return first_line[len("signed in as ") :].strip()
            return first_line
    return None


def detect_screen(nodes: Sequence[UiNode], current_package: str | None = None) -> str:
    if not is_in_google_voice(nodes, current_package):
        return "other_app"
    gv_nodes = [n for n in nodes if n.package == GOOGLE_VOICE_PACKAGE]
    labels_lower = {n.label.lower() for n in gv_nodes if n.label}
    short_ids = {n.short_id for n in gv_nodes if n.short_id}

    if is_authenticated_shell(gv_nodes):
        for n in gv_nodes:
            if n.short_id == RID_NAV_SELECTED_LABEL:
                tab = n.text.strip().lower()
                if tab in {"calls", "contacts", "messages", "voicemail"}:
                    return f"{tab}_tab"
        if RID_MSG_NAME in short_ids:
            return "messages_tab"
        if RID_VM_NAME in short_ids:
            return "voicemail_tab"
        if RID_CALL_NAME in short_ids:
            return "calls_tab"
        return "home_shell"

    if "new message" in labels_lower and ("to:" in labels_lower or "type a name or number" in labels_lower):
        return "new_message"
    if "send message" in labels_lower or "text message" in labels_lower:
        return "message_thread"
    if "voicemail" in labels_lower and (
        "play" in labels_lower or "speaker on" in labels_lower or "pause" in labels_lower
    ):
        return "voicemail_detail"
    if any(
        phrase in lbl
        for lbl in labels_lower
        for phrase in ("sign in", "choose an account", "welcome to google voice", "get started")
    ):
        return "sign_in"
    return "google_voice_other"


def find_by_short_id(nodes: Sequence[UiNode], short_ids: Sequence[str]) -> UiNode | None:
    return _core_find_by_resource_id(nodes, short_ids, package=GOOGLE_VOICE_PACKAGE)


def find_all_by_short_id(nodes: Sequence[UiNode], short_id: str) -> list[UiNode]:
    return _core_find_all_by_short_id(nodes, short_id, package=GOOGLE_VOICE_PACKAGE)


def find_by_label(
    nodes: Sequence[UiNode],
    labels: Sequence[str],
    *,
    clickable_only: bool = False,
    exact: bool = False,
) -> UiNode | None:
    return _core_find_by_label(
        nodes,
        labels,
        clickable_only=clickable_only,
        exact=exact,
        package=GOOGLE_VOICE_PACKAGE,
    )


def find_clickable_ancestor(nodes: Sequence[UiNode], target: UiNode, max_height: int = 240) -> UiNode:
    return _core_find_clickable_ancestor(nodes, target, max_height=max_height, package=GOOGLE_VOICE_PACKAGE)


def find_edit_texts(nodes: Sequence[UiNode]) -> list[UiNode]:
    return _core_find_edit_texts(nodes, package=GOOGLE_VOICE_PACKAGE)
