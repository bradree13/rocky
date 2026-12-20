"""Centralized UI selectors and screen fingerprinting for Dignity Health (my portal.)."""

from __future__ import annotations

from collections.abc import Sequence

from rocky_core.device import UiNode
from rocky_core.viewport import ViewportMetrics, filter_non_system_nodes

# Verified resource IDs from Dignity Health welcome & CommonSpirit login CustomTabActivity
WELCOME_SIGN_IN_IDS = ("login_button_id",)
WELCOME_SIGN_IN_LABELS = ("sign in to your account", "sign in", "log in")
LOGIN_TITLE_IDS = ("loginTitle",)
EMAIL_FIELD_IDS = ("txtEmailID", "username", "email")
PASSWORD_FIELD_IDS = ("password", "txtPassword")
REMEMBER_ME_IDS = ("rememberMe",)
SIGN_IN_BUTTON_IDS = ("signIn", "btnSignIn", "loginButton")

# Common 2FA / verification code selectors (verified and refined during live flow)
OTP_FIELD_IDS = (
    "verificationCode",
    "code",
    "otp",
    "txtCode",
    "passcode",
    "pin",
    "token",
)
OTP_SUBMIT_IDS = (
    "verify",
    "btnVerify",
    "submit",
    "continue",
    "confirm",
    "next",
)

# Known main menu clickable tiles verified on the live Dignity Health home screen
MAIN_MENU_TILES = (
    "messaging",
    "visit summary",
    "appointments",
    "medications",
    "results",
    "imaging",
    "pay my bill",
    "find a doctor & schedule",
    "locations",
)


def find_by_resource_id(
    nodes: Sequence[UiNode],
    ids: Sequence[str],
    *,
    class_contains: str | None = None,
) -> UiNode | None:
    id_set = {i.lower() for i in ids}
    for node in nodes:
        if class_contains and class_contains not in node.class_name:
            continue
        if not node.resource_id:
            continue
        rid = node.resource_id.lower()
        short_rid = rid.rsplit("/", 1)[-1]
        if rid in id_set or short_rid in id_set:
            return node
    return None


def find_by_label(
    nodes: Sequence[UiNode],
    candidates: Sequence[str],
    *,
    clickable_only: bool = False,
    exact: bool = False,
) -> UiNode | None:
    lowered = [c.lower() for c in candidates]
    for node in nodes:
        if clickable_only and not node.clickable:
            continue
        text = node.text.strip().lower()
        desc = node.content_desc.strip().lower()
        for target in lowered:
            if exact:
                if text == target or desc == target:
                    return node
            else:
                if target in text or target in desc:
                    return node
    return None


def find_edit_texts(nodes: Sequence[UiNode]) -> list[UiNode]:
    return [n for n in nodes if "EditText" in n.class_name]


def detect_screen(nodes: Sequence[UiNode], current_package: str | None = None) -> str:
    """Classify the currently visible screen from its accessibility nodes."""
    labels_lower = " | ".join(n.label.lower() for n in nodes if n.label)

    # Lock screen
    if any(
        n.resource_id == "com.android.systemui:id/device_entry_icon_fg"
        or "device locked" in n.content_desc.lower()
        for n in nodes
    ):
        return "device_locked"

    # Login form (CommonSpirit / Dignity Health CustomTab)
    has_email = find_by_resource_id(nodes, EMAIL_FIELD_IDS) is not None
    has_pwd = find_by_resource_id(nodes, PASSWORD_FIELD_IDS) is not None or any(
        n.password for n in nodes
    )
    if has_email and has_pwd:
        return "login_form"

    # 2FA / Verification code screen
    otp_keywords = (
        "verification code",
        "verify your account",
        "enter the code",
        "security code",
        "one-time",
        "confirm your account",
        "activation code",
        "check your email",
    )
    if any(k in labels_lower for k in otp_keywords):
        if find_edit_texts(nodes):
            return "otp_entry"
        if any(
            k in labels_lower
            for k in ("send code", "email", "text message", "verify via", "choose how")
        ):
            return "otp_method_select"
        return "otp_screen"

    # Welcome / pre-login landing screen (verified: login_button_id / "Sign in to your account")
    if (
        find_by_resource_id(nodes, WELCOME_SIGN_IN_IDS) is not None
        or find_by_label(nodes, ("sign in to your account",), clickable_only=True) is not None
    ):
        return "welcome"

    welcome_buttons = ("sign in", "log in", "get started")
    tile_set = set(MAIN_MENU_TILES)
    clickable_tiles = {
        n.label.lower()
        for n in nodes
        if n.clickable and n.label.lower() in tile_set
    }
    if (
        current_package == "org.dignityhealth.healthelife.chw_ca.play"
        and find_by_label(nodes, welcome_buttons, clickable_only=True, exact=True) is not None
        and len(clickable_tiles) < 3
    ):
        return "welcome"

    # Main menu / authenticated dashboard (must show >= 3 clickable home tiles)
    if len(clickable_tiles) >= 3:
        return "main_menu"

    # Sub-screens inside the authenticated portal (identified by top header TextView)
    _non_sys = filter_non_system_nodes(nodes)
    _hdr_limit = max(int(ViewportMetrics.from_nodes(_non_sys).screen_height * 0.25), 220)
    header_texts = [
        n.text.strip().lower()
        for n in _non_sys
        if n.text and n.bounds[1] < _hdr_limit
    ]
    if "medications" in header_texts:
        return "medications"
    if any("results" in h or "vital signs" in h for h in header_texts):
        return "results"
    if any("visit summar" in h for h in header_texts):
        return "visit_summary"
    if any("request an appointment" in h for h in header_texts):
        return "request_appointment"
    if any(
        h in {"inbox", "sent", "trash", "drafts"}
        or "messag" in h
        or "send a message" in h
        or "new message" in h
        for h in header_texts
    ):
        return "messaging"
    if any("appointment" in h for h in header_texts) or any(
        k in labels_lower
        for k in (
            "past appointments",
            "upcoming appointments",
            "past 3 months",
            "past 6 months",
            "filter sorting",
        )
    ):
        return "appointments"

    # Loading spinner / splash
    if not [n for n in filter_non_system_nodes(nodes) if n.label]:
        return "loading"

    return "unknown"


def extract_menu_items(nodes: Sequence[UiNode]) -> list[str]:
    """Return distinct visible clickable/text labels (excluding system UI status bar)."""
    seen: set[str] = set()
    items: list[str] = []
    for node in filter_non_system_nodes(nodes):
        label = node.label
        if not label or len(label) > 60:
            continue
        key = label.lower()
        if key not in seen:
            seen.add(key)
            items.append(label)
    return items
