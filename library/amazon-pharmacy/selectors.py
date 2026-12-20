"""Accessibility selectors, screen detection, and extractors for Amazon Pharmacy."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .config import PACKAGE_NAME
from rocky_core.device import UiNode

AMAZON_PACKAGE = PACKAGE_NAME

# Amazon Shopping main app resource IDs
RID_SUBNAV_HOLDER = "subnav_underline_button_holder"
RID_SUBNAV_TEXT = "subnav_button_text"
RID_BOTTOM_TAB_LABEL = "bottom_tab_label"
RID_CHROME_SEARCH_BOX = "chrome_search_box"

# Amazon Pharmacy store mode native chrome IDs
RID_STORE_SEARCH_BAR = "store_search_bar"
RID_STORE_MODES_MODAL_CANCEL = "store_modes_modal_cancel"
RID_STORE_MODES_BACK = "store_modes_back"
RID_PHARMACY_BOTTOM_NAV = "bottom_nav_bar_item_image"

# Amazon Pharmacy WebView IDs
RID_OTP_INPUT = "cvf-input-code"
RID_OTP_RESEND = "cvf-resend-link"
RID_TRANSFER_ACTION = "transfer-action-button"
RID_PRESCRIBER_TRANSFER = "prescriber-transfer-action-button"
RID_ORDERS_ACTION = "orders-action-button"
RID_PRESCRIPTION_BADGE = "prescription-badge"
RID_GENERIC_LINK = "product-main-display-generic"
RID_UPSELL_URL = "product-upsell-url"
RID_INSURANCE_PRICE = "insurance-price-label"
RID_EXTENDED_SUPPLY_PRICE = "extended-supply-price-label"
RID_RETAIL_PRICE = "retail-price-label"
RID_BOTTOM_SHEET_LINK = "pui-bottom-sheet-link"
RID_FORWARD_LINK_TO_ORDER = "forward-link-to-order"

PROFILE_BUTTON_RE = re.compile(r"^[A-Z]\s+([A-Za-z][A-Za-z0-9' -]{0,40})$")
PROFILE_DESC_STRIP_RE = re.compile(
    r"^(?:[A-Z]\s+)?(.+?)(?:\s+Amazon account holder)?$",
    re.IGNORECASE,
)


def _app_nodes(nodes: Sequence[UiNode]) -> list[UiNode]:
    return [n for n in nodes if n.package == AMAZON_PACKAGE]


def _normalize(text: str) -> str:
    return " ".join(text.strip().lower().split())


def find_by_short_id(
    nodes: Sequence[UiNode],
    short_id: str,
    *,
    clickable_only: bool = False,
) -> UiNode | None:
    for node in _app_nodes(nodes):
        if node.short_id != short_id:
            continue
        if clickable_only and not node.clickable:
            continue
        return node
    return None


def find_all_by_short_id(nodes: Sequence[UiNode], short_id: str) -> list[UiNode]:
    return [n for n in _app_nodes(nodes) if n.short_id == short_id]


def find_by_label(
    nodes: Sequence[UiNode],
    candidates: Sequence[str],
    *,
    clickable_only: bool = False,
    exact: bool = False,
) -> UiNode | None:
    wanted = [_normalize(c) for c in candidates]
    for node in _app_nodes(nodes):
        if clickable_only and not node.clickable:
            continue
        for raw in (node.text, node.content_desc, node.hint):
            norm = _normalize(raw)
            if not norm:
                continue
            if exact:
                if norm in wanted:
                    return node
            else:
                if any(w in norm for w in wanted):
                    return node
    return None


def find_edit_texts(nodes: Sequence[UiNode]) -> list[UiNode]:
    return [n for n in _app_nodes(nodes) if "EditText" in n.class_name]


def is_in_pharmacy_chrome(nodes: Sequence[UiNode]) -> bool:
    """True when the Pharmacy store-mode header, search bar, or bottom nav is present."""
    for n in _app_nodes(nodes):
        if n.short_id in {
            RID_STORE_SEARCH_BAR,
            RID_PHARMACY_BOTTOM_NAV,
            RID_STORE_MODES_MODAL_CANCEL,
        }:
            return True
        if _normalize(n.text) == "search amazon pharmacy":
            return True
        if n.short_class == "Button" and _normalize(n.content_desc) == "pharmacy":
            return True
    return False


def screen_width_estimate(nodes: Sequence[UiNode]) -> int:
    """Estimate the active app viewport width in pixels from the accessibility tree."""
    widths = [n.bounds[2] for n in _app_nodes(nodes) if n.bounds[2] > 0]
    return max(widths) if widths else 800


def webview_viewport_bounds(nodes: Sequence[UiNode]) -> tuple[int, int]:
    """Return (top_y, bottom_y) of the Amazon Pharmacy WebView viewport dynamically.

    Adapts to tablet (e.g. 800x1280) and phone (e.g. 1200x1920) form factors without
    relying on hardcoded screen heights.
    """
    app_nodes = _app_nodes(nodes)
    for n in app_nodes:
        if n.short_class == "WebView" and (n.bounds[3] - n.bounds[1]) >= 300:
            return n.bounds[1], n.bounds[3]

    top = 120
    search_bar = find_by_short_id(nodes, RID_STORE_SEARCH_BAR)
    if search_bar is not None and search_bar.bounds[3] > 0:
        top = search_bar.bounds[3]

    nav_nodes = [n for n in find_all_by_short_id(nodes, RID_PHARMACY_BOTTOM_NAV) if n.bounds[1] > top]
    if nav_nodes:
        bottom = min(n.bounds[1] for n in nav_nodes)
    else:
        max_y = max((n.bounds[3] for n in app_nodes), default=1810)
        bottom = max(max_y, 1200)

    return top, bottom


def has_webview_content(nodes: Sequence[UiNode]) -> bool:
    """Return True when the Pharmacy WebView has hydrated Accessibility nodes inside its viewport."""
    vp_top, vp_bottom = webview_viewport_bounds(nodes)
    for n in _app_nodes(nodes):
        if n.short_id in {
            RID_STORE_SEARCH_BAR,
            RID_STORE_MODES_BACK,
            RID_STORE_MODES_MODAL_CANCEL,
            RID_PHARMACY_BOTTOM_NAV,
        }:
            continue
        if n.short_class == "WebView":
            continue
        if n.bounds[1] >= vp_top and n.bounds[3] <= vp_bottom + 4 and n.label:
            return True
    return False


def find_pharmacy_bottom_tab(nodes: Sequence[UiNode], tab_name: str) -> UiNode | None:
    wanted = _normalize(tab_name)
    for n in find_all_by_short_id(nodes, RID_PHARMACY_BOTTOM_NAV):
        if _normalize(n.label) == wanted:
            return n
    return None


def find_store_back_button(nodes: Sequence[UiNode]) -> UiNode | None:
    return find_by_short_id(nodes, RID_STORE_MODES_BACK, clickable_only=True)


def extract_pharmacy_bottom_tabs(nodes: Sequence[UiNode]) -> list[str]:
    tabs: list[str] = []
    for n in find_all_by_short_id(nodes, RID_PHARMACY_BOTTOM_NAV):
        lbl = n.label
        if lbl and lbl not in tabs:
            tabs.append(lbl)
    return tabs


def extract_signed_in_user(nodes: Sequence[UiNode]) -> str | None:
    """Extract the signed-in user's name from the top-left profile button (e.g., 'B Brad')."""
    vp_top, _ = webview_viewport_bounds(nodes)
    min_y = max(90, vp_top - 10)
    max_y = vp_top + 170
    for n in _app_nodes(nodes):
        if n.short_class != "Button" or not n.clickable:
            continue
        x1, y1, x2, _ = n.bounds
        # Profile pill sits just below the Pharmacy search bar on the left side.
        if not (0 <= x1 <= 150 and min_y <= y1 <= max_y and x2 <= 500):
            continue
        raw = " ".join((n.text or n.content_desc).strip().split())
        if not raw or "sign in" in raw.lower() or "sign up" in raw.lower():
            continue
        m = PROFILE_BUTTON_RE.match(raw)
        if m:
            return m.group(1).strip()
    return None


def extract_available_profiles(nodes: Sequence[UiNode]) -> list[tuple[str, UiNode]]:
    """Return [(profile_name, clickable_node), ...] on the 'Choose yourself to sign in' screen."""
    app_nodes = _app_nodes(nodes)
    containers = [
        n for n in app_nodes if n.clickable and n.short_id.startswith("touch-link-id-")
    ]
    containers.sort(key=lambda n: n.bounds[1])

    profiles: list[tuple[str, UiNode]] = []
    for box in containers:
        bx1, by1, bx2, by2 = box.bounds
        name: str | None = None
        child_texts = [
            n.text.strip()
            for n in app_nodes
            if n.short_class == "TextView"
            and n.text.strip()
            and bx1 <= n.center[0] <= bx2
            and by1 <= n.center[1] <= by2
        ]
        for txt in child_texts:
            low = txt.lower()
            if len(txt) <= 1:
                continue
            if "account holder" in low or "amazon" in low:
                continue
            name = txt
            break

        if not name and box.content_desc:
            m = PROFILE_DESC_STRIP_RE.match(" ".join(box.content_desc.split()))
            if m:
                name = m.group(1).strip()

        if name:
            profiles.append((name, box))
    return profiles


def find_profile_node(nodes: Sequence[UiNode], target_user: str) -> UiNode | None:
    """Match a configured user name against available profile tiles."""
    wanted = _normalize(target_user)
    profiles = extract_available_profiles(nodes)
    for name, node in profiles:
        if _normalize(name) == wanted:
            return node
    for name, node in profiles:
        norm = _normalize(name)
        if norm.startswith(wanted) or wanted in norm.split():
            return node
    return None


def find_pharmacy_subnav_button(nodes: Sequence[UiNode]) -> UiNode | None:
    """Locate the 'Pharmacy' button in the Amazon main app's top sub-navigation bar."""
    for n in _app_nodes(nodes):
        if n.short_id == RID_SUBNAV_HOLDER and n.clickable:
            desc = _normalize(n.content_desc)
            if desc.startswith("pharmacy"):
                return n
    for n in _app_nodes(nodes):
        if n.short_id == RID_SUBNAV_TEXT and _normalize(n.text) == "pharmacy":
            return n
    return find_by_label(nodes, ("pharmacy button", "pharmacy"), clickable_only=True)


def find_amazon_home_tab(nodes: Sequence[UiNode]) -> UiNode | None:
    """Locate the 'Home' bottom tab in the main Amazon Shopping app."""
    for n in _app_nodes(nodes):
        if n.short_id == RID_BOTTOM_TAB_LABEL and _normalize(n.text) == "home":
            return n
    for n in _app_nodes(nodes):
        if _normalize(n.content_desc).startswith("home tab"):
            return n
    return None


def find_sign_in_button(nodes: Sequence[UiNode]) -> UiNode | None:
    """Locate the 'Sign up | Sign in' button on the signed-out Pharmacy landing page."""
    return find_by_label(
        nodes,
        ("sign up | sign in", "sign in"),
        clickable_only=True,
    )


def find_otp_input(nodes: Sequence[UiNode]) -> UiNode | None:
    node = find_by_short_id(nodes, RID_OTP_INPUT)
    if node is not None:
        return node
    edits = find_edit_texts(nodes)
    return edits[0] if edits else None


def find_otp_submit_button(nodes: Sequence[UiNode]) -> UiNode | None:
    return find_by_label(
        nodes,
        ("submit", "verify", "continue"),
        clickable_only=True,
        exact=True,
    ) or find_by_label(
        nodes,
        ("submit", "verify"),
        clickable_only=True,
    )


def has_otp_screen(nodes: Sequence[UiNode]) -> bool:
    if find_by_short_id(nodes, RID_OTP_INPUT) is not None:
        return True
    labels = " ".join(_normalize(n.label) for n in _app_nodes(nodes) if n.label)
    return (
        "verify your number" in labels
        or "enter security code" in labels
        or "we sent a security code" in labels
    )


def has_user_select_screen(nodes: Sequence[UiNode]) -> bool:
    if extract_available_profiles(nodes):
        return True
    labels = " ".join(_normalize(n.label) for n in _app_nodes(nodes) if n.label)
    return "choose yourself to sign in" in labels


def has_medication_detail_screen(nodes: Sequence[UiNode]) -> bool:
    if not is_in_pharmacy_chrome(nodes):
        return False
    if find_by_short_id(nodes, RID_PRESCRIPTION_BADGE) is not None:
        return True
    for n in _app_nodes(nodes):
        low = _normalize(n.text)
        if low in {"your prescription", "about this prescription"}:
            return True
        if low.startswith("rx #:"):
            return True
    return False


def has_order_detail_screen(nodes: Sequence[UiNode]) -> bool:
    if not is_in_pharmacy_chrome(nodes):
        return False
    if find_by_short_id(nodes, RID_FORWARD_LINK_TO_ORDER) is not None:
        return True
    has_tracking = any(_normalize(n.text) == "tracking" for n in _app_nodes(nodes))
    has_summary = any(
        _normalize(n.text) in {"order summary", "delivery information"} for n in _app_nodes(nodes)
    )
    return has_tracking and has_summary


def has_orders_screen(nodes: Sequence[UiNode]) -> bool:
    if not is_in_pharmacy_chrome(nodes):
        return False
    has_upcoming_btn = any(
        n.short_class == "Button" and _normalize(n.text) == "upcoming" for n in _app_nodes(nodes)
    )
    has_past_btn = any(
        n.short_class == "Button" and _normalize(n.text) == "past" for n in _app_nodes(nodes)
    )
    if has_upcoming_btn and has_past_btn:
        return True
    # Also recognize scrolled Orders list (order rows with 'Automatic refill order' or 'Delivered ...' + 'See more').
    has_order_rows = any(
        n.short_class == "TextView" and _normalize(n.text) == "automatic refill order"
        for n in _app_nodes(nodes)
    )
    if has_order_rows and not has_order_detail_screen(nodes):
        return True
    return False


SIGNED_OUT_LANDING_PHRASES = (
    "the pharmacy that really delivers.",
    "already sent us a prescription?",
    "benefits of amazon pharmacy",
    "more ways to spend less",
    "invite someone to help with your meds",
    "get help with your medication",
    "want to help another adult?",
)


def has_authenticated_pharmacy(nodes: Sequence[UiNode]) -> bool:
    if (
        has_medication_detail_screen(nodes)
        or has_orders_screen(nodes)
        or has_order_detail_screen(nodes)
        or has_signed_out_pharmacy(nodes)
    ):
        return False
    if extract_signed_in_user(nodes) is not None:
        return True
    for n in _app_nodes(nodes):
        if n.short_id in {RID_TRANSFER_ACTION, RID_PRESCRIBER_TRANSFER, RID_ORDERS_ACTION}:
            return True
        if _normalize(n.content_desc) == "pharmacy dashboard":
            return True
        if _normalize(n.text) in {
            "active medications",
            "medications",
            "don't see your prescription?",
        } and is_in_pharmacy_chrome(nodes):
            return True
        if n.short_id == RID_BOTTOM_SHEET_LINK and is_in_pharmacy_chrome(nodes):
            return True
    return False


def has_signed_out_pharmacy(nodes: Sequence[UiNode]) -> bool:
    if not is_in_pharmacy_chrome(nodes):
        return False
    if find_sign_in_button(nodes) is not None:
        return True
    for n in _app_nodes(nodes):
        norm = _normalize(n.label)
        if norm and any(phrase in norm for phrase in SIGNED_OUT_LANDING_PHRASES):
            return True
    return False


def has_tablet_unsupported_banner(nodes: Sequence[UiNode]) -> bool:
    """True when the Amazon main app shows the tablet-unsupported Pharmacy splash screen."""
    for n in _app_nodes(nodes):
        norm = _normalize(n.label)
        if "pharmacy is not yet supported" in norm and "tablet" in norm:
            return True
    return False


def has_amazon_main_home(nodes: Sequence[UiNode]) -> bool:
    has_bottom = bool(find_all_by_short_id(nodes, RID_BOTTOM_TAB_LABEL))
    has_subnav = bool(find_all_by_short_id(nodes, RID_SUBNAV_HOLDER))
    has_search = find_by_short_id(nodes, RID_CHROME_SEARCH_BOX) is not None
    return has_bottom or has_subnav or has_search


def detect_screen(nodes: Sequence[UiNode], current_package: str | None = None) -> str:
    """Classify the current Amazon / Amazon Pharmacy UI screen."""
    if current_package and current_package != AMAZON_PACKAGE:
        return "external_app"
    if has_otp_screen(nodes):
        return "pharmacy_otp_entry"
    if has_user_select_screen(nodes):
        return "pharmacy_user_select"
    if has_order_detail_screen(nodes):
        return "pharmacy_order_detail"
    if has_orders_screen(nodes):
        return "pharmacy_orders"
    if has_medication_detail_screen(nodes):
        return "pharmacy_medication_detail"
    if has_authenticated_pharmacy(nodes):
        return "pharmacy_authenticated_home"
    if has_signed_out_pharmacy(nodes):
        return "pharmacy_landing_signed_out"
    if is_in_pharmacy_chrome(nodes):
        return "pharmacy_loading"
    if has_tablet_unsupported_banner(nodes):
        return "amazon_tablet_unsupported"
    if has_amazon_main_home(nodes):
        return "amazon_main_home"
    return "unknown"


def extract_visible_items(nodes: Sequence[UiNode], limit: int = 40) -> list[str]:
    items: list[str] = []
    seen: set[str] = set()
    for n in _app_nodes(nodes):
        lbl = " ".join(n.label.split())
        if not lbl or lbl in seen:
            continue
        seen.add(lbl)
        items.append(lbl)
        if len(items) >= limit:
            break
    return items
