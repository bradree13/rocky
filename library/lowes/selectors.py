"""Grounded UI selectors for Lowes (`com.lowes.android`).

Zero hardcoded pixel coordinates; all lookups strip Android 16 launcher taskbars
and scale proportionally across tablet and phone viewports.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from rocky_core.device import UiNode
from rocky_core.selectors import Locator, SelectorChain, find_by_short_id, find_clickable_ancestor
from rocky_core.viewport import ViewportMetrics, app_nodes

PACKAGE_NAME = "com.lowes.android"
MCP_NAME = "lowes"
APP_LABEL = "Lowes"

RESULTS_COUNT_RE = re.compile(r"\b(\d[\d,]*)\s+results?\b", re.IGNORECASE)

SCREEN_DEFINITIONS: dict[str, dict] = {
    "home": {
        "title": "What can we help you find?",
        "anchor_ids": ["home_content_root_view", "homeWidgets"],
        "headings": [
            "What can we help you find?",
            "Shop All",
            "Mylow",
            "Recommended Searches for You",
        ],
        "nav_path": ["Shop"],
    },
    "search_input": {
        "title": "Search",
        "anchor_ids": ["search_fragment_container", "search_nav_host_fragment"],
        "headings": [
            "Trending Searches",
            "Recent Searches",
            "Previously Viewed",
            "Shop by Category",
        ],
        "nav_path": ["Search"],
    },
    "search_results": {
        "title": "Sort & Filter",
        "anchor_ids": ["search_fragment_container", "search_nav_host_fragment"],
        "headings": ["Sort & Filter", "Pickup & Delivery", "Add to Cart"],
        "nav_path": ["Search"],
    },
    "product_detail": {
        "title": "How to Get It",
        "anchor_ids": [
            "product_detail_fragment",
            "product_detail_actionbar_search",
            "product_detail_progress_bar",
        ],
        "headings": ["How to Get It", "Add to Cart", "Price Guarantee"],
        "nav_path": [],
    },
}

FEATURE_SELECTORS: dict[str, dict] = {
    "get_store_overview": {
        "nav_path": [],
        "anchor_ids": ["home_content_root_view", "homeWidgets"],
        "screen_ids": ["home"],
        "boundary_label": None,
        "bucket": "tier1_read",
    },
    "search_products": {
        "nav_path": [],
        "anchor_ids": ["search_fragment_container", "search_nav_host_fragment"],
        "screen_ids": ["home", "search_input", "search_results"],
        "boundary_label": None,
        "bucket": "tier1_read",
    },
    "get_product_details": {
        "nav_path": [],
        "anchor_ids": ["product_detail_fragment", "product_detail_actionbar_search"],
        "screen_ids": ["search_results", "product_detail"],
        "boundary_label": None,
        "bucket": "tier1_read",
    },
    "add_to_cart_for_pickup": {
        "nav_path": [],
        "anchor_ids": ["product_detail_fragment"],
        "screen_ids": ["product_detail"],
        "boundary_label": "Add to Cart",
        "bucket": "tier1_stage",
    },
    "add_to_cart_for_shipping": {
        "nav_path": [],
        "anchor_ids": ["product_detail_fragment"],
        "screen_ids": ["product_detail"],
        "boundary_label": "Add to Cart",
        "bucket": "tier1_stage",
    },
    "get_cart_summary": {
        "nav_path": ["Cart"],
        "anchor_ids": ["bottomNavigationView"],
        "screen_ids": ["home"],
        "boundary_label": None,
        "bucket": "tier1_read",
    },
    "update_cart_item_quantity": {
        "nav_path": ["Cart"],
        "anchor_ids": ["bottomNavigationView"],
        "screen_ids": ["home"],
        "boundary_label": None,
        "bucket": "tier1_stage",
    },
    "remove_from_cart": {
        "nav_path": ["Cart"],
        "anchor_ids": ["bottomNavigationView"],
        "screen_ids": ["home"],
        "boundary_label": None,
        "bucket": "tier1_stage",
    },
}

FORBIDDEN_FEATURES: frozenset[str] = frozenset([])


def _center_in_bounds(node: UiNode, bounds: tuple[int, int, int, int]) -> bool:
    cx, cy = node.center
    x1, y1, x2, y2 = bounds
    return x1 <= cx <= x2 and y1 <= cy <= y2


def find_top_search_bar(nodes: Sequence[UiNode]) -> UiNode | None:
    """Locate the top search bar (or PDP toolbar search button) without hardcoded coordinates."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return None
    vp = ViewportMetrics.from_nodes(pool, package_name=PACKAGE_NAME)
    top_band_bottom = int(vp.screen_height * 0.22)
    min_bar_width = int(vp.screen_width * 0.45)

    # 1. Primary: top EditText search bar on Home, Search input, or Search results
    edit_candidates = [
        n
        for n in pool
        if ("EditText" in n.class_name or n.short_class == "EditText")
        and n.short_id != "chatbot_chat_input_text_field"
        and n.bounds[1] <= top_band_bottom
        and n.width >= min_bar_width
    ]
    if edit_candidates:
        edit_candidates.sort(key=lambda n: (n.bounds[1], n.bounds[0]))
        return edit_candidates[0]

    # 2. Fallback: placeholder label inside top search bar ("What can we help you find?" / "Search")
    for label_target in ("what can we help you find", "search"):
        for n in pool:
            if n.bounds[1] > top_band_bottom:
                continue
            txt = (n.text or n.content_desc or n.hint).strip().lower()
            if txt and (txt == label_target or label_target in txt):
                return find_clickable_ancestor(pool, n, max_height=top_band_bottom, package=PACKAGE_NAME)

    # 3. Fallback on Product Detail toolbar: magnifying-glass search action button
    pdp_search = find_by_short_id(pool, "product_detail_actionbar_search", clickable_only=True)
    if pdp_search is not None:
        return pdp_search
    return None


def find_bottom_tab(nodes: Sequence[UiNode], tab_name: str) -> UiNode | None:
    """Locate a bottom navigation tab ('Shop', 'Lists', 'Cart', 'Wallet', 'Account')."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return None
    target_low = tab_name.strip().lower()
    vp = ViewportMetrics.from_nodes(pool, package_name=PACKAGE_NAME)
    nav_container = find_by_short_id(pool, "bottomNavigationView")
    min_y = nav_container.bounds[1] if nav_container is not None else int(vp.screen_height * 0.85)

    for n in pool:
        if n.bounds[1] < min_y:
            continue
        if (n.text or "").strip().lower() == target_low or (n.content_desc or "").strip().lower() == target_low:
            return find_clickable_ancestor(pool, n, max_height=int(vp.screen_height * 0.16), package=PACKAGE_NAME)
    return None


def find_close_sheet_button(nodes: Sequence[UiNode]) -> UiNode | None:
    """Locate the Mylow bottom-sheet dismiss overlay if currently covering the screen."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    for n in pool:
        if n.clickable and (n.content_desc or "").strip().lower() == "close sheet":
            return n
    return None


def find_navigate_up_button(nodes: Sequence[UiNode]) -> UiNode | None:
    """Locate the top-left toolbar Navigate up / Back button if visible."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    for n in pool:
        if n.clickable and (n.content_desc or "").strip().lower() in ("navigate up", "back", "go back"):
            return n
    return None


def find_fulfillment_option(nodes: Sequence[UiNode], fulfillment: str) -> UiNode | None:
    """Locate the Pickup or Shipping fulfillment card on a Product Detail screen."""
    target = (fulfillment or "").strip().lower()
    if target not in ("pickup", "shipping"):
        return None
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return None
    vp = ViewportMetrics.from_nodes(pool, package_name=PACKAGE_NAME)
    min_box_width = int(vp.screen_width * 0.30)

    # 1. Exact fulfillment container matched by content-desc ('pickup' / 'shipping')
    for n in pool:
        if (n.content_desc or "").strip().lower() == target and n.width >= min_box_width:
            return find_clickable_ancestor(
                pool,
                n,
                max_height=int(vp.screen_height * 0.25),
                package=PACKAGE_NAME,
            )

    # 2. Fallback: heading TextView ('Pickup' / 'Shipping') inside a wide clickable card
    for n in pool:
        if n.short_class == "TextView" and (n.text or "").strip().lower() == target:
            anc = find_clickable_ancestor(
                pool,
                n,
                max_height=int(vp.screen_height * 0.25),
                package=PACKAGE_NAME,
            )
            if anc is not n and anc.width >= min_box_width:
                return anc
    return None


def find_pdp_quantity_controls(
    nodes: Sequence[UiNode],
) -> tuple[UiNode | None, UiNode | None, UiNode | None]:
    """Return (minus_button, quantity_input, plus_button) from the PDP sticky Add-to-Cart bar."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return None, None, None
    vp = ViewportMetrics.from_nodes(pool, package_name=PACKAGE_NAME)
    nav_container = find_by_short_id(pool, "bottomNavigationView")
    nav_top = nav_container.bounds[1] if nav_container is not None else int(vp.screen_height * 0.90)
    bar_min_y = int(vp.screen_height * 0.70)
    max_qty_width = int(vp.screen_width * 0.35)

    qty_candidates = [
        n
        for n in pool
        if ("EditText" in n.class_name or n.short_class == "EditText")
        and n.short_id != "chatbot_chat_input_text_field"
        and n.bounds[1] >= bar_min_y
        and n.bounds[3] <= nav_top + 8
        and n.width <= max_qty_width
    ]
    if not qty_candidates:
        return None, None, None
    qty_candidates.sort(key=lambda n: (n.bounds[1], n.bounds[0]))
    qty_input = qty_candidates[0]
    qcy = qty_input.center[1]
    y_tol = max(qty_input.height, 40)

    row_buttons = [
        n
        for n in pool
        if n.clickable
        and n is not qty_input
        and n.short_class in ("ImageView", "ImageButton", "Button", "View")
        and abs(n.center[1] - qcy) <= y_tol
        and n.width <= int(vp.screen_width * 0.20)
        and n.bounds[3] <= nav_top + 8
    ]
    left_btns = [b for b in row_buttons if b.center[0] < qty_input.bounds[0]]
    right_btns = [b for b in row_buttons if b.center[0] > qty_input.bounds[2]]
    minus_btn = max(left_btns, key=lambda b: b.center[0]) if left_btns else None
    plus_btn = min(right_btns, key=lambda b: b.center[0]) if right_btns else None
    return minus_btn, qty_input, plus_btn


def find_add_to_cart_button(nodes: Sequence[UiNode]) -> UiNode | None:
    """Locate the sticky 'Add to Cart' button on a Product Detail screen."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return None
    vp = ViewportMetrics.from_nodes(pool, package_name=PACKAGE_NAME)
    nav_container = find_by_short_id(pool, "bottomNavigationView")
    nav_top = nav_container.bounds[1] if nav_container is not None else int(vp.screen_height * 0.90)
    bar_min_y = int(vp.screen_height * 0.70)

    for n in pool:
        if (
            n.short_class == "TextView"
            and (n.text or "").strip().lower() == "add to cart"
            and n.bounds[1] >= bar_min_y
            and n.bounds[3] <= nav_top + 8
        ):
            return find_clickable_ancestor(
                pool,
                n,
                max_height=int(vp.screen_height * 0.14),
                package=PACKAGE_NAME,
            )
    return None


def make_nav_chain(step_label: str, anchor_ids: Sequence[str] = ()) -> SelectorChain:
    """Build a resilient SelectorChain preferring observed resource-ids then semantic labels."""
    cands: list[Locator] = []
    low_step = step_label.strip().lower()
    for aid in anchor_ids:
        if aid and (
            low_step in aid.lower()
            or any(tok in aid.lower() for tok in low_step.split() if len(tok) >= 3)
        ):
            cands.append(Locator(resource_id=aid, clickable_only=True))
            cands.append(Locator(resource_id=aid, clickable_only=False))
    if step_label:
        cands.append(Locator(content_desc=step_label, clickable_only=True))
        cands.append(Locator(text=step_label, clickable_only=True))
        cands.append(Locator(content_desc=step_label, clickable_only=False))
        cands.append(Locator(text=step_label, clickable_only=False))
    return SelectorChain(name=f"nav_{step_label[:24]}", candidates=cands)


def detect_screen(nodes: Sequence[UiNode], package_name: str | None = None) -> str:
    """Classify the currently visible Lowe's screen using grounded anchors & headings."""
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

    if visible_ids & {
        "product_detail_fragment",
        "product_detail_actionbar_search",
        "product_detail_progress_bar",
    }:
        return "product_detail"

    if (
        visible_ids & {"labelEmptyCart", "continueShoppingButton", "cartCheckoutButton", "cartNestedScrollView"}
        or "shopping cart" in visible_text
    ):
        return "cart"

    if "item added" in visible_text and "continue to cart" in visible_text:
        return "item_added_sheet"

    if visible_ids & {"search_fragment_container", "search_nav_host_fragment"}:
        has_product_cards = any(
            (n.content_desc or "").strip().lower() == "product image" for n in pool
        )
        has_results_chrome = (
            "sort & filter" in visible_text
            or RESULTS_COUNT_RE.search(visible_text) is not None
            or "no results" in visible_text
            or "couldn't find" in visible_text
            or "0 results" in visible_text
        )
        if has_product_cards or has_results_chrome:
            return "search_results"
        return "search_input"

    if (
        visible_ids & {"home_content_root_view", "homeWidgets"}
        or "what can we help you find?" in visible_text
    ):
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
