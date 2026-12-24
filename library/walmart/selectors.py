"""Grounded UI selectors for Walmart (`com.walmart.android`).

Zero hardcoded pixel coordinates; all lookups strip Android 16 launcher taskbars
and scale proportionally across tablet and phone viewports.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from rocky_core.device import UiNode
from rocky_core.selectors import Locator, SelectorChain, find_by_short_id, find_clickable_ancestor
from rocky_core.viewport import ViewportMetrics, app_nodes, sort_visual

PACKAGE_NAME = "com.walmart.android"
MCP_NAME = "walmart"
APP_LABEL = "Walmart"

RESULTS_COUNT_RE = re.compile(r"\b(\d[\d,]*)\s+results?\b", re.IGNORECASE)

SCREEN_DEFINITIONS: dict[str, dict] = {
    "home": {
        "title": "Search Walmart",
        "anchor_ids": [
            "shop_fragment_root",
            "visual_nav_view",
            "search_view",
            "cart_summary_view",
            "global_intent_center_collapsed_view",
        ],
        "headings": ["Pickup or delivery?", "Grocery", "Household"],
        "nav_path": ["Shop"],
    },
    "cart": {
        "title": "Cart",
        "anchor_ids": [
            "cart_fragment_constraint_layout",
            "cart_empty_title",
            "cart_start_shopping_button",
        ],
        "headings": ["Your cart is empty", "Cart", "Subtotal", "Estimated total"],
        "nav_path": ["Cart"],
    },
    "search_input": {
        "title": "Search Walmart",
        "anchor_ids": [
            "landing_viewport_recyclerview",
            "landing_viewport_header_my_items_button",
            "search_pill_with_image_container",
        ],
        "headings": ["Keep shopping for", "Grab your usual", "Recent searches"],
        "nav_path": ["Search Walmart"],
    },
    "search_results": {
        "title": "Search Results",
        "anchor_ids": [
            "product_tile_list_view",
            "filter_pill",
            "product_tile_title",
            "product_tile_list_price_lines_view_top",
        ],
        "headings": ["Results", "Filters", "Add to cart"],
        "nav_path": ["Search Walmart"],
    },
    "product_detail": {
        "title": "Product Detail",
        "anchor_ids": [
            "item_redesign_name",
            "add_to_cart_section",
            "add_to_cart",
            "fulfillment_pickup_tile",
            "fulfillment_shipping_tile",
            "hero_image",
        ],
        "headings": ["Add to cart", "Pickup", "Shipping", "Delivery"],
        "nav_path": [],
    },
    "scanner": {
        "title": "Scanner",
        "anchor_ids": [
            "global_scanner_menu_item_torch",
            "global_scanner_manual_entry_barcode_button",
        ],
        "headings": ["Scanner", "Scan barcodes, QR codes, receipts and more"],
        "nav_path": ["scan barcodes qr codes and more"],
    },
    "track_shipment": {
        "title": "Track shipment",
        "anchor_ids": ["order_details_cta", "carrier_name", "see_more_cta"],
        "headings": ["Track shipment", "Placed"],
        "nav_path": ["Account"],
    },
    "account": {
        "title": "Account",
        "anchor_ids": [
            "account_inbox_settings_layout",
            "account_header_language_v3",
            "account_header_settings_v3",
            "order_tracker_carousel_view_all_orders_button",
        ],
        "headings": ["Walmart", "Walmart+", "Wallet", "Purchase history"],
        "nav_path": ["Account"],
    },
    "messages": {
        "title": "Messages",
        "anchor_ids": ["notification_list_item"],
        "headings": ["Messages"],
        "nav_path": ["Account", "Messages"],
    },
}

FEATURE_SELECTORS: dict[str, dict] = {
    "search_products": {
        "nav_path": [],
        "anchor_ids": ["search_view", "search_api_view"],
        "screen_ids": ["home", "search_input", "search_results"],
        "boundary_label": None,
        "bucket": "tier1_read",
    },
    "lookup_product_by_barcode": {
        "nav_path": ["scan barcodes qr codes and more"],
        "anchor_ids": [
            "search_view_scanner_entry_point",
            "global_scanner_manual_entry_barcode_button",
        ],
        "screen_ids": ["home", "scanner"],
        "boundary_label": None,
        "bucket": "tier1_read",
    },
    "compare_product_price": {
        "nav_path": [],
        "anchor_ids": ["search_view", "search_api_view"],
        "screen_ids": ["home", "search_results"],
        "boundary_label": None,
        "bucket": "tier1_read",
    },
    "get_store_and_fulfillment_info": {
        "nav_path": [],
        "anchor_ids": [
            "global_intent_center_collapsed_view",
            "global_intent_center_collapsed_chevron",
        ],
        "screen_ids": ["home", "search_results"],
        "boundary_label": None,
        "bucket": "tier1_read",
    },
    "get_cart_summary": {
        "nav_path": ["Cart"],
        "anchor_ids": ["cart_summary_view"],
        "screen_ids": ["home", "cart"],
        "boundary_label": None,
        "bucket": "tier1_read",
    },
    "add_to_cart_for_pickup": {
        "nav_path": [],
        "anchor_ids": ["add_to_cart", "fulfillment_pickup_tile"],
        "screen_ids": ["search_results", "product_detail"],
        "boundary_label": "Add to cart",
        "bucket": "tier1_stage",
    },
    "add_to_cart_for_shipping": {
        "nav_path": [],
        "anchor_ids": ["add_to_cart", "fulfillment_shipping_tile"],
        "screen_ids": ["search_results", "product_detail"],
        "boundary_label": "Add to cart",
        "bucket": "tier1_stage",
    },
    "update_cart_item_quantity": {
        "nav_path": ["Cart"],
        "anchor_ids": ["cart_summary_view"],
        "screen_ids": ["cart"],
        "boundary_label": None,
        "bucket": "tier1_stage",
    },
    "remove_from_cart": {
        "nav_path": ["Cart"],
        "anchor_ids": ["cart_summary_view"],
        "screen_ids": ["cart"],
        "boundary_label": None,
        "bucket": "tier1_stage",
    },
    "track_shipment": {
        "nav_path": ["Account"],
        "anchor_ids": ["order_details_cta", "carrier_name", "see_more_cta"],
        "screen_ids": ["track_shipment", "account"],
        "boundary_label": None,
        "bucket": "tier1_read",
    },
    "list_purchase_history": {
        "nav_path": ["Account"],
        "anchor_ids": ["order_tracker_carousel_view_all_orders_button"],
        "screen_ids": ["account"],
        "boundary_label": None,
        "bucket": "tier1_read",
    },
    "list_messages": {
        "nav_path": ["Account", "Messages"],
        "anchor_ids": ["account_inbox_settings_layout", "notification_list_item"],
        "screen_ids": ["account", "messages"],
        "boundary_label": None,
        "bucket": "tier1_read",
    },
}

FORBIDDEN_FEATURES: frozenset[str] = frozenset([])


def find_top_search_bar(nodes: Sequence[UiNode]) -> UiNode | None:
    """Locate Walmart's top search bar (`search_view` or `search_api_view`) without hardcoded coordinates."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return None
    for sid in ("search_view", "search_api_view"):
        found = find_by_short_id(pool, sid, clickable_only=True)
        if found is not None:
            return found
    vp = ViewportMetrics.from_nodes(pool, package_name=PACKAGE_NAME)
    top_band = int(vp.screen_height * 0.22)
    min_width = int(vp.screen_width * 0.40)
    edits = [
        n
        for n in pool
        if ("EditText" in n.class_name or n.short_class == "EditText")
        and n.bounds[1] <= top_band
        and n.width >= min_width
        and not n.password
    ]
    if edits:
        edits.sort(key=lambda n: (n.bounds[1], n.bounds[0]))
        return edits[0]
    return None


def find_cart_button(nodes: Sequence[UiNode]) -> UiNode | None:
    """Locate the top-right Walmart cart icon (`cart_summary_view`), never matching 'Add to cart'."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return None
    cart_view = find_by_short_id(pool, "cart_summary_view", clickable_only=True)
    if cart_view is not None:
        return cart_view
    cart_icon = find_by_short_id(pool, "cart_summary_icon")
    if cart_icon is not None:
        return find_clickable_ancestor(pool, cart_icon, package=PACKAGE_NAME)
    return None


def find_bottom_tab(nodes: Sequence[UiNode], tab_name: str) -> UiNode | None:
    """Locate a Walmart bottom navigation tab ('Shop', 'My Items', 'Sparky', 'Services', 'Account')."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return None
    target = (tab_name or "").strip().lower()
    if target == "home":
        target = "shop"
    vp = ViewportMetrics.from_nodes(pool, package_name=PACKAGE_NAME)
    min_y = int(vp.screen_height * 0.85)
    for n in pool:
        if n.bounds[1] < min_y:
            continue
        if (n.content_desc or "").strip().lower() == target or (n.text or "").strip().lower() == target:
            return find_clickable_ancestor(pool, n, max_height=int(vp.screen_height * 0.16), package=PACKAGE_NAME)
    return None


def find_pdp_fulfillment_tile(nodes: Sequence[UiNode], fulfillment: str) -> UiNode | None:
    """Locate the Shipping, Pickup, or Delivery tile on Walmart's Product Detail screen."""
    target = (fulfillment or "").strip().lower()
    tile_ids = {
        "pickup": "fulfillment_pickup_tile",
        "shipping": "fulfillment_shipping_tile",
        "delivery": "fulfillment_delivery_tile",
    }
    sid = tile_ids.get(target)
    if not sid:
        return None
    pool = app_nodes(nodes, PACKAGE_NAME)
    tile = find_by_short_id(pool, sid, clickable_only=True)
    if tile is not None:
        return tile
    for n in pool:
        if n.short_id == "fulfillment_tile_title" and (n.text or "").strip().lower() == target:
            return find_clickable_ancestor(pool, n, package=PACKAGE_NAME)
    return None


def find_pdp_add_to_cart_button(nodes: Sequence[UiNode]) -> UiNode | None:
    """Locate the sticky 'Add to cart' button on Walmart's PDP (NEVER `cart_summary_view`)."""
    pool = sort_visual(app_nodes(nodes, PACKAGE_NAME))
    if not pool:
        return None
    # 1. Exact PDP sticky FrameLayout id='add_to_cart'
    btn = find_by_short_id(pool, "add_to_cart", clickable_only=True)
    if btn is not None:
        return btn
    # 2. Sticky CTA text inside add_to_cart_section / bottom bar
    vp = ViewportMetrics.from_nodes(pool, package_name=PACKAGE_NAME)
    min_y = int(vp.screen_height * 0.72)
    for n in pool:
        if n.bounds[1] < min_y:
            continue
        if n.short_id == "textview_add_cart_cta" or (n.text or "").strip().lower() == "add to cart":
            target = find_clickable_ancestor(pool, n, max_height=int(vp.screen_height * 0.14), package=PACKAGE_NAME)
            if "cart_summary" not in (target.short_id or "").lower():
                return target
    return None


def find_pdp_quantity_plus_button(nodes: Sequence[UiNode]) -> UiNode | None:
    """Locate the '+' increment control on Walmart's PAC sheet or PDP stepper."""
    pool = sort_visual(app_nodes(nodes, PACKAGE_NAME))
    if not pool:
        return None
    pac_plus = find_by_short_id(pool, "button_plus", clickable_only=True)
    if pac_plus is not None:
        return pac_plus
    vp = ViewportMetrics.from_nodes(pool, package_name=PACKAGE_NAME)
    min_y = int(vp.screen_height * 0.72)
    for n in pool:
        if n.bounds[1] < min_y:
            continue
        sid = (n.short_id or "").lower()
        desc = (n.content_desc or "").strip().lower()
        txt = (n.text or "").strip()
        if any(k in sid for k in ("plus", "increment", "increase")) or "increase" in desc or "add one more" in desc or txt == "+":
            return find_clickable_ancestor(pool, n, max_height=int(vp.screen_height * 0.14), package=PACKAGE_NAME)
    return None


def make_nav_chain(step_label: str, anchor_ids: Sequence[str] = ()) -> SelectorChain:
    """Build a resilient SelectorChain preferring safe resource-ids, then exact labels, avoiding CTA collisions."""
    cands: list[Locator] = []
    low_step = step_label.strip().lower()
    mutating_ctas = ("add to cart", "add to bag", "buy now", "checkout", "place order", "remove", "delete")
    mutating_id_hints = ("add_to_cart", "add_cart", "add_to_bag", "buy_now", "checkout", "place_order", "remove", "delete")
    action_verbs = ("add", "buy", "checkout", "place", "remove", "delete", "save", "send", "submit", "book", "confirm")
    step_tokens = [tok for tok in re.findall(r"[a-z0-9]+", low_step) if len(tok) >= 3]
    step_verbs = [v for v in action_verbs if v in step_tokens]
    is_mutating_step = any(cta in low_step for cta in mutating_ctas) or bool(step_verbs)
    mutating_excludes = [ex for ex in mutating_ctas if ex not in low_step]
    for aid in anchor_ids:
        if not aid:
            continue
        aid_low = aid.lower()
        if not is_mutating_step and any(h in aid_low for h in mutating_id_hints):
            continue
        if is_mutating_step and step_verbs and not any(v in aid_low for v in step_verbs):
            continue
        if low_step in aid_low or any(tok in aid_low for tok in step_tokens):
            cands.append(Locator(resource_id=aid, clickable_only=True))
            cands.append(Locator(resource_id=aid, clickable_only=False))
    if step_label:
        cands.append(Locator(content_desc=step_label, clickable_only=True, exact=True))
        cands.append(Locator(text=step_label, clickable_only=True, exact=True))
        cands.append(Locator(content_desc=step_label, clickable_only=False, clickable_ancestor=True, exact=True))
        cands.append(Locator(text=step_label, clickable_only=False, clickable_ancestor=True, exact=True))
        cands.append(
            Locator(
                content_desc=step_label,
                clickable_only=True,
                exclude_substrings=mutating_excludes,
            )
        )
        cands.append(
            Locator(
                text=step_label,
                clickable_only=False,
                clickable_ancestor=True,
                exclude_substrings=mutating_excludes,
            )
        )
    return SelectorChain(name=f"nav_{step_label[:24]}", candidates=cands)


def detect_screen(nodes: Sequence[UiNode], package_name: str | None = None) -> str:
    """Classify the currently visible Walmart screen using grounded anchors & headings."""
    pkg = package_name or PACKAGE_NAME
    if pkg and pkg != PACKAGE_NAME:
        return f"external:{pkg}"
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return "empty_or_loading"

    visible_ids = {n.short_id for n in pool if n.short_id}
    visible_text = " | ".join((n.label or "").lower() for n in pool if n.label)

    if any("login" in sid.lower() or "signin" in sid.lower() for sid in visible_ids):
        return "login"

    # Post-add-to-cart confirmation bottom sheet
    if visible_ids & {"pac_title", "pac_view_cart_cta", "pac_qty_stepper"}:
        return "post_add_to_cart"

    # Cart screen
    if visible_ids & {
        "cart_fragment_constraint_layout",
        "cart_empty_title",
        "cart_start_shopping_button",
        "cart_continue_to_checkout_button",
        "cart_item_line_item",
    } or "your cart is empty" in visible_text:
        return "cart"

    # Product detail screen
    if visible_ids & {
        "item_redesign_name",
        "add_to_cart_section",
        "add_to_cart",
        "fulfillment_pickup_tile",
        "fulfillment_shipping_tile",
        "hero_image",
    }:
        return "product_detail"

    # Search results screen
    if visible_ids & {"product_tile_list_view", "filter_pill", "product_tile_list_price_lines_view_top"}:
        return "search_results"

    # Loading shimmer
    if any("shimmer" in sid.lower() for sid in visible_ids):
        return "loading"

    # Scanner
    if visible_ids & {"global_scanner_menu_item_torch", "global_scanner_manual_entry_barcode_button"}:
        return "scanner"

    # Search input / landing
    if visible_ids & {"landing_viewport_recyclerview", "landing_viewport_header_my_items_button"}:
        return "search_input"

    # Messages
    if "notification_list_item" in visible_ids:
        return "messages"

    # Account
    if visible_ids & {"account_inbox_settings_layout", "order_tracker_carousel_view_all_orders_button"}:
        return "account"

    # Track shipment
    if visible_ids & {"order_details_cta", "carrier_name", "see_more_cta"}:
        return "track_shipment"

    # Home / Shop
    if visible_ids & {"shop_fragment_root", "visual_nav_view"}:
        return "home"

    best_screen = "authenticated_shell"
    best_score = 0
    for sid, meta in SCREEN_DEFINITIONS.items():
        score = 0
        for aid in meta.get("anchor_ids", []):
            if aid in visible_ids:
                score += 3
        title_low = str(meta.get("title") or "").strip().lower()
        if title_low and len(title_low) >= 3 and title_low in visible_text:
            score += 2
        for h in meta.get("headings", []):
            h_low = str(h).strip().lower()
            if h_low and len(h_low) >= 4 and h_low in visible_text:
                score += 1
        if score > best_score:
            best_score = score
            best_screen = sid
    return best_screen
