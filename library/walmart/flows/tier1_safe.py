"""Phase A — Tier 1 Safe Autonomous Flows for Walmart (`com.walmart.android`).

Includes structured search, store/fulfillment, price comparison, and cart summary extractors
(`tier1_read`) plus verified reversible cart staging flows (`tier1_stage`).
Zero hardcoded pixel coordinates; all screen parsing filters out Android 16 launcher taskbars.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Sequence
from typing import Any
from urllib.parse import unquote, urlparse

from rocky_core.device import AndroidDevice, UiNode
from rocky_core.navigation import is_loading_screen, scroll_down, wait_settled
from rocky_core.selectors import find_by_short_id, find_clickable_ancestor
from rocky_core.viewport import ViewportMetrics, app_nodes, sort_visual

from ..selectors import (
    FEATURE_SELECTORS,
    PACKAGE_NAME,
    RESULTS_COUNT_RE,
    detect_screen,
    find_bottom_tab,
    find_cart_button,
    find_pdp_add_to_cart_button,
    find_pdp_fulfillment_tile,
    find_pdp_quantity_plus_button,
    find_top_search_bar,
    make_nav_chain,
)

logger = logging.getLogger("rocky.bridge.walmart")

PRICE_RE = re.compile(r"\$\s*(\d[\d,]*\.\d{2})")
UNIT_PRICE_RE = re.compile(r"(\d+(?:\.\d+)?\s*[¢$]\s*/\s*[^.,\n]+)", re.IGNORECASE)
RATING_DESC_RE = re.compile(r"Rating\s+([\d.]+)\s+out\s+of\s+5.*?based\s+on\s+([\d,]+)\s+reviews?", re.IGNORECASE)
CART_ICON_DESC_RE = re.compile(
    r"Cart\s+contains\s+(\d+)\s+items?,\s*order\s+total\s+is\s+(\$[\d,]+\.\d{2})",
    re.IGNORECASE,
)


def _center_in_bounds(node: UiNode, bounds: tuple[int, int, int, int]) -> bool:
    cx, cy = node.center
    x1, y1, x2, y2 = bounds
    return x1 <= cx <= x2 and y1 <= cy <= y2


def _parse_price_usd(text: str) -> float | None:
    m = PRICE_RE.search(text or "")
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _read_toolbar_cart_badge(nodes: Sequence[UiNode]) -> tuple[int | None, str]:
    """Read `(item_count, subtotal)` from Walmart's top-right toolbar cart summary badge."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    icon = find_by_short_id(pool, "cart_summary_icon")
    if icon is not None and icon.content_desc:
        m = CART_ICON_DESC_RE.search(icon.content_desc)
        if m:
            return int(m.group(1)), m.group(2)
    count_node = find_by_short_id(pool, "cart_summary_count")
    sub_node = find_by_short_id(pool, "cart_summary_subtotal")
    cnt: int | None = None
    if count_node is not None and (count_node.text or "").strip().isdigit():
        cnt = int(count_node.text.strip())
    sub = (sub_node.text or "").strip() if sub_node is not None else ""
    return cnt, sub


def _extract_store_header(nodes: Sequence[UiNode]) -> dict[str, str]:
    """Read store location and fulfillment intent from Walmart's Global Intent Center bar."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    intent_node = find_by_short_id(pool, "global_intent_center_collapsed_content")
    loc_node = find_by_short_id(pool, "global_intent_center_collapsed_location")
    collapsed = find_by_short_id(pool, "global_intent_center_collapsed_view")
    intent = (intent_node.text or "").strip() if intent_node is not None else ""
    location = (loc_node.text or "").strip() if loc_node is not None else ""
    summary = (collapsed.content_desc or "").strip() if collapsed is not None else ""
    if not location and summary and "," in summary:
        parts = summary.split(",", 1)
        intent = intent or parts[0].strip()
        location = parts[1].strip()
    return {
        "fulfillment_intent": intent,
        "store_location": location,
        "header_summary": summary,
    }


def _ensure_app_foreground(device: AndroidDevice) -> None:
    device.wake_screen()
    cur_pkg, _ = device.current_app()
    if cur_pkg != PACKAGE_NAME:
        device.launch_app(PACKAGE_NAME, stop_first=False, wait=1.8)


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
            scroll_down(device)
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
    """Ensure Walmart is foreground and follow the grounded navigation path."""
    _ensure_app_foreground(device)
    nodes = device.dump_nodes()

    for step in nav_path:
        low = step.strip().lower()
        if low == "cart":
            cart_btn = find_cart_button(nodes)
            if cart_btn is not None:
                device.tap_node(cart_btn, pause=1.2)
                nodes = wait_settled(device, package_name=PACKAGE_NAME, timeout=8.0)
                continue
        tab_node = find_bottom_tab(nodes, step)
        if tab_node is not None:
            device.tap_node(tab_node, pause=1.0)
            nodes = wait_settled(device, package_name=PACKAGE_NAME, timeout=8.0)
            continue
        chain = make_nav_chain(step, anchor_ids)
        target = chain.resolve(nodes, package=PACKAGE_NAME)
        if target is not None:
            device.tap_node(target, pause=1.2)
            nodes = wait_settled(device, package_name=PACKAGE_NAME, timeout=8.0)
        else:
            logger.debug("Nav step %r not found directly on current screen; continuing.", step)
    return nodes


def _open_search_input(device: AndroidDevice) -> tuple[UiNode | None, list[UiNode]]:
    """Locate and focus Walmart's top search bar from Home, Cart, Search Results, or PDP."""
    _ensure_app_foreground(device)
    nodes = device.dump_nodes()
    search_bar = find_top_search_bar(nodes)
    if search_bar is None:
        shop_tab = find_bottom_tab(nodes, "Shop")
        if shop_tab is not None:
            device.tap_node(shop_tab, pause=1.0)
            nodes = wait_settled(device, package_name=PACKAGE_NAME, timeout=6.0)
            search_bar = find_top_search_bar(nodes)
    if search_bar is None:
        for _ in range(2):
            device.press_back(pause=0.8)
            nodes = device.dump_nodes()
            search_bar = find_top_search_bar(nodes)
            if search_bar is not None:
                break
    if search_bar is None:
        return None, nodes
    device.tap_node(search_bar, pause=0.9)
    nodes = device.dump_nodes()
    active = find_top_search_bar(nodes) or search_bar
    return active, nodes


def _submit_search_query(
    device: AndroidDevice,
    query: str,
    *,
    timeout: float = 12.0,
) -> tuple[bool, list[UiNode], str]:
    """Submit a query in Walmart's top search bar and poll until loading shimmers clear."""
    search_input, nodes = _open_search_input(device)
    if search_input is None:
        return False, nodes, "Could not locate Walmart's top search bar."

    device.set_field_text(search_input, query, clear_first=True)
    time.sleep(0.35)
    device.press_enter(pause=1.5)

    def _search_ready(cur_nodes: Sequence[UiNode]) -> bool:
        if is_loading_screen(cur_nodes, PACKAGE_NAME):
            return False
        scr = detect_screen(cur_nodes, PACKAGE_NAME)
        if scr in ("search_results", "product_detail"):
            return True
        pool = app_nodes(cur_nodes, PACKAGE_NAME)
        vis = " | ".join((n.label or "").lower() for n in pool if n.label)
        return any(msg in vis for msg in ("no results", "couldn't find", "0 results", "did not match"))

    nodes = wait_settled(
        device,
        package_name=PACKAGE_NAME,
        timeout=timeout,
        poll=0.55,
        ready_check=_search_ready,
    )
    return True, nodes, ""


def _extract_product_cards(nodes: Sequence[UiNode]) -> list[tuple[UiNode, dict[str, Any]]]:
    """Parse structured organic/list product cards (`product_tile_list_view`) from Walmart search results."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return []
    vp = ViewportMetrics.from_nodes(pool, package_name=PACKAGE_NAME)
    bottom_nav_top = int(vp.screen_height * 0.92)
    tab1 = find_by_short_id(pool, "navigation_tab_1")
    if tab1 is not None:
        bottom_nav_top = tab1.bounds[1]

    cards = [
        n
        for n in pool
        if n.short_id == "product_tile_list_view"
        and n.bounds[1] < bottom_nav_top - 40
    ]
    cards.sort(key=lambda c: (c.bounds[1], c.bounds[0]))

    parsed: list[tuple[UiNode, dict[str, Any]]] = []
    for card in cards:
        children = [n for n in pool if n is not card and _center_in_bounds(n, card.bounds)]
        children.sort(key=lambda c: (c.bounds[1], c.bounds[0]))

        title_node = next((c for c in children if c.short_id == "product_tile_title" and (c.text or "").strip()), None)
        title = (title_node.text or "").strip() if title_node is not None else ""
        if not title:
            continue

        price = ""
        price_usd: float | None = None
        unit_price = ""
        rating = ""
        reviews = ""
        stock_status = ""
        in_stock: bool | None = True
        pickup = ""
        shipping = ""
        delivery = ""
        sponsored = False

        # Prefer accessibility description on price container (contains decimal point, e.g. '$39.72 53.0 ¢/100 ct')
        price_container = next(
            (c for c in children if c.short_id in ("product_tile_list_price_lines_view_top", "product_tile_primary_price")),
            None,
        )
        price_blob = " ".join(
            part
            for part in (
                price_container.content_desc if price_container else "",
                price_container.text if price_container else "",
                card.content_desc or "",
            )
            if part
        )
        m_price = PRICE_RE.search(price_blob)
        if m_price:
            price = f"${m_price.group(1)}"
            price_usd = _parse_price_usd(price)
        m_unit = UNIT_PRICE_RE.search(price_blob)
        if m_unit:
            unit_price = m_unit.group(1).strip()

        for ch in children:
            sid = ch.short_id
            txt = " ".join((ch.text or "").replace("\xa0", " ").split())
            desc = " ".join((ch.content_desc or "").replace("\xa0", " ").split())
            low = (txt or desc).lower()

            if sid == "sponsored_label" or low == "sponsored":
                sponsored = True
                continue
            if sid == "product_tile_ratings" and desc:
                m_rat = RATING_DESC_RE.search(desc)
                if m_rat:
                    rating = m_rat.group(1)
                    reviews = m_rat.group(2)
                continue
            if sid == "product_tile_store_stock" and txt:
                stock_status = txt
                if "out of stock" in txt.lower() or "unavailable" in txt.lower():
                    in_stock = False
                continue
            if not pickup and "pickup" in low and len(low) <= 64:
                pickup = txt or desc
            elif not shipping and "shipping" in low and len(low) <= 64:
                shipping = txt or desc
            elif not delivery and "delivery" in low and len(low) <= 64:
                delivery = txt or desc

        if stock_status.lower() == "out of stock":
            in_stock = False
        elif not stock_status and (pickup or shipping or delivery):
            stock_status = "In stock"
            in_stock = True

        record: dict[str, Any] = {
            "title": title,
            "price": price,
            "price_usd": price_usd,
            "unit_price": unit_price,
            "in_stock": in_stock,
            "stock_status": stock_status,
            "pickup": pickup,
            "shipping": shipping,
            "delivery": delivery,
            "rating": rating,
            "reviews": reviews,
            "sponsored": sponsored,
        }
        # Tap the title TextView (inside the card, away from heart/Add-to-cart buttons)
        tap_target = title_node if title_node is not None else card
        parsed.append((tap_target, record))
    return parsed


def parse_search_results(nodes: Sequence[UiNode]) -> dict[str, Any]:
    """Parse store header, total results count, and visible product cards from Walmart search results."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    header = _extract_store_header(pool)
    total_results: int | None = None
    for n in pool:
        if n.short_class == "TextView" and n.text:
            m = RESULTS_COUNT_RE.search(n.text)
            if m:
                try:
                    total_results = int(m.group(1).replace(",", ""))
                except ValueError:
                    pass
                break
    products = [rec for _, rec in _extract_product_cards(pool)]
    return {
        "store": header["store_location"],
        "fulfillment_intent": header["fulfillment_intent"],
        "total_results": total_results,
        "products": products,
    }


def parse_product_details(nodes: Sequence[UiNode]) -> dict[str, Any]:
    """Extract structured product details, fulfillment options, store, and aisle from Walmart PDP."""
    pool = sort_visual(app_nodes(nodes, PACKAGE_NAME))
    details: dict[str, Any] = {
        "brand": "",
        "title": "",
        "price": "",
        "price_usd": None,
        "rating": "",
        "reviews": "",
        "store": "",
        "aisle": "",
        "pickup": "",
        "shipping": "",
        "delivery": "",
        "seller": "",
        "in_stock": None,
    }
    for n in pool:
        sid = n.short_id
        txt = " ".join((n.text or "").replace("\xa0", " ").split())
        desc = " ".join((n.content_desc or "").replace("\xa0", " ").split())
        if sid == "brand_link" and txt and not details["brand"]:
            details["brand"] = txt
        elif sid == "item_redesign_name" and txt and not details["title"]:
            details["title"] = txt
        elif sid == "add_to_cart_price" and (txt or desc) and not details["price"]:
            m = PRICE_RE.search(txt or desc)
            if m:
                details["price"] = f"${m.group(1)}"
                details["price_usd"] = _parse_price_usd(details["price"])
        elif sid == "item_rating" and desc and not details["rating"]:
            m = RATING_DESC_RE.search(desc)
            if m:
                details["rating"] = m.group(1)
                details["reviews"] = m.group(2)
        elif sid == "address" and txt and not details["store"]:
            details["store"] = txt
        elif sid == "aisle" and txt and not details["aisle"]:
            details["aisle"] = txt
        elif sid == "fulfillment_pickup_tile" and desc and not details["pickup"]:
            details["pickup"] = desc
        elif sid == "fulfillment_shipping_tile" and desc and not details["shipping"]:
            details["shipping"] = desc
        elif sid == "fulfillment_delivery_tile" and desc and not details["delivery"]:
            details["delivery"] = desc
        elif sid == "sellerAndShipper" and (desc or txt) and not details["seller"]:
            details["seller"] = (desc or txt).replace(",", " ").strip()

    if details["pickup"] or details["shipping"]:
        avail = any(
            opt and "not available" not in opt.lower() and "out of stock" not in opt.lower()
            for opt in (details["pickup"], details["shipping"], details["delivery"])
        )
        details["in_stock"] = avail
    return details


def _wait_for_pdp_loaded(device: AndroidDevice, *, timeout: float = 10.0) -> list[UiNode]:
    """Poll until Walmart PDP finishes loading past shimmers."""
    def _ready(cur_nodes: Sequence[UiNode]) -> bool:
        if is_loading_screen(cur_nodes, PACKAGE_NAME):
            return False
        return detect_screen(cur_nodes, PACKAGE_NAME) == "product_detail"

    return wait_settled(
        device,
        package_name=PACKAGE_NAME,
        timeout=timeout,
        poll=0.5,
        ready_check=_ready,
    )


def search_products(
    device: AndroidDevice,
    *,
    query: str = "",
    limit: int = 15,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """Search Walmart by product description or model number to return structured matches, prices, and stock."""
    clean_query = (query or "").strip()
    if not clean_query:
        return {
            "ok": False,
            "feature": "search_products",
            "bucket": "tier1_read",
            "error": "A non-empty search query is required.",
            "products": [],
            "items": [],
        }

    ok, nodes, err = _submit_search_query(device, clean_query)
    screen = detect_screen(nodes, PACKAGE_NAME)
    if not ok:
        return {
            "ok": False,
            "feature": "search_products",
            "bucket": "tier1_read",
            "query": clean_query,
            "error": err,
            "detected_screen": screen,
            "products": [],
            "items": [],
        }

    if screen == "product_detail":
        detail = parse_product_details(nodes)
        products = [detail] if detail.get("title") else []
        return {
            "ok": True,
            "feature": "search_products",
            "bucket": "tier1_read",
            "query": clean_query,
            "store": detail.get("store", ""),
            "total_results": len(products),
            "detected_screen": screen,
            "count": len(products),
            "products": products,
            "items": products,
        }

    parsed = parse_search_results(nodes)
    store = parsed["store"]
    total_results = parsed["total_results"]
    collected: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    def _merge(batch: Sequence[dict[str, Any]]) -> int:
        added = 0
        for rec in batch:
            key = rec["title"].strip().lower()
            if key in seen_titles:
                continue
            seen_titles.add(key)
            collected.append(rec)
            added += 1
            if len(collected) >= limit:
                break
        return added

    _merge(parsed["products"])

    if len(collected) < limit and max_scrolls > 0:
        for _ in range(max_scrolls):
            if len(collected) >= limit:
                break
            try:
                scroll_down(device, fraction=0.58, pause=0.8)
                more_nodes = device.dump_nodes()
            except Exception:
                break
            more_parsed = parse_search_results(more_nodes)
            if not store and more_parsed["store"]:
                store = more_parsed["store"]
            if total_results is None and more_parsed["total_results"] is not None:
                total_results = more_parsed["total_results"]
            if _merge(more_parsed["products"]) == 0:
                break

    if not collected:
        fallback = extract_visible_records(nodes, limit=limit)
        return {
            "ok": True,
            "feature": "search_products",
            "bucket": "tier1_read",
            "query": clean_query,
            "store": store,
            "total_results": total_results,
            "detected_screen": screen,
            "count": len(fallback),
            "products": [],
            "items": fallback,
        }

    return {
        "ok": True,
        "feature": "search_products",
        "bucket": "tier1_read",
        "query": clean_query,
        "store": store,
        "total_results": total_results,
        "detected_screen": screen,
        "count": len(collected),
        "products": collected[:limit],
        "items": collected[:limit],
    }


def _open_product_detail(
    device: AndroidDevice,
    *,
    item_number: str = "",
    query: str = "",
    index: int = 0,
) -> tuple[bool, list[UiNode], str]:
    """Search and open the matching Walmart Product Detail Page."""
    search_term = (item_number or query).strip().lstrip("#")
    if search_term:
        ok, nodes, err = _submit_search_query(device, search_term)
        if not ok:
            return False, nodes, err
    else:
        _ensure_app_foreground(device)
        nodes = device.dump_nodes()

    screen = detect_screen(nodes, PACKAGE_NAME)
    if screen == "search_results":
        cards = _extract_product_cards(nodes)
        if not cards:
            return False, nodes, "No product results found on the search results screen."
        # Prefer in-stock organic match when index == 0 if all cards are present
        if index >= len(cards):
            return (
                False,
                nodes,
                f"Product index {index} out of range ({len(cards)} visible results).",
            )
        tap_target, _ = cards[index]
        device.tap_node(tap_target, pause=1.5)
        nodes = _wait_for_pdp_loaded(device, timeout=10.0)
        screen = detect_screen(nodes, PACKAGE_NAME)
    elif screen == "product_detail":
        nodes = _wait_for_pdp_loaded(device, timeout=10.0)
        screen = detect_screen(nodes, PACKAGE_NAME)

    if screen != "product_detail":
        return (
            False,
            nodes,
            f"Could not open product detail page (currently on '{screen}').",
        )
    return True, nodes, ""


def _add_to_cart(
    device: AndroidDevice,
    *,
    fulfillment: str,
    item_number: str = "",
    query: str = "",
    quantity: int = 1,
    index: int = 0,
    limit: int = 20,
) -> dict[str, Any]:
    """Open product PDP, select fulfillment ('pickup' or 'shipping'), tap 'Add to cart', and verify cart count."""
    feature_name = f"add_to_cart_for_{fulfillment}"
    if quantity < 1:
        raise ValueError("quantity must be >= 1.")
    if index < 0:
        raise ValueError("index must be >= 0.")

    ok, nodes, err = _open_product_detail(
        device,
        item_number=item_number,
        query=query,
        index=index,
    )
    if not ok:
        return {
            "ok": False,
            "feature": feature_name,
            "bucket": "tier1_stage",
            "staged": False,
            "added": False,
            "fulfillment": fulfillment,
            "quantity": quantity,
            "error": err,
            "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        }

    before_count, before_subtotal = _read_toolbar_cart_badge(nodes)
    product = parse_product_details(nodes)

    # Scroll PDP to locate the Pickup / Shipping fulfillment tiles
    tile = find_pdp_fulfillment_tile(nodes, fulfillment)
    if tile is None:
        for _ in range(3):
            try:
                scroll_down(device, fraction=0.58, pause=0.8)
                nodes = device.dump_nodes()
            except Exception:
                break
            extra = parse_product_details(nodes)
            for k, v in extra.items():
                if v not in ("", None) and product.get(k) in ("", None):
                    product[k] = v
            tile = find_pdp_fulfillment_tile(nodes, fulfillment)
            if tile is not None:
                break

    if tile is not None:
        tile_desc = (tile.content_desc or "").lower()
        if "not available" in tile_desc or "out of stock" in tile_desc:
            return {
                "ok": False,
                "feature": feature_name,
                "bucket": "tier1_stage",
                "staged": False,
                "added": False,
                "fulfillment": fulfillment,
                "quantity": quantity,
                "product": product,
                "error": f"{fulfillment.title()} is not available for this item ({tile.content_desc}).",
                "detected_screen": detect_screen(nodes, PACKAGE_NAME),
            }
        if not tile.selected:
            device.tap_node(tile, pause=1.0)
            nodes = wait_settled(device, package_name=PACKAGE_NAME, timeout=6.0)
            extra = parse_product_details(nodes)
            for k, v in extra.items():
                if v not in ("", None) and product.get(k) in ("", None):
                    product[k] = v

    add_btn = find_pdp_add_to_cart_button(nodes)
    if add_btn is None:
        return {
            "ok": False,
            "feature": feature_name,
            "bucket": "tier1_stage",
            "staged": False,
            "added": False,
            "fulfillment": fulfillment,
            "quantity": quantity,
            "product": product,
            "error": "Could not locate the 'Add to cart' button on the Walmart product page.",
            "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        }

    device.tap_node(add_btn, pause=1.5)
    after_nodes = wait_settled(device, package_name=PACKAGE_NAME, timeout=6.0)

    # Increment quantity if quantity > 1 via PDP stepper '+'
    if quantity > 1:
        for _ in range(quantity - 1):
            plus_btn = find_pdp_quantity_plus_button(after_nodes)
            if plus_btn is None:
                break
            device.tap_node(plus_btn, pause=0.8)
            after_nodes = device.dump_nodes()

    after_count, after_subtotal = _read_toolbar_cart_badge(after_nodes)
    after_screen = detect_screen(after_nodes, PACKAGE_NAME)
    pac_pool = app_nodes(after_nodes, PACKAGE_NAME)
    pac_confirmed = after_screen == "post_add_to_cart" or any(
        n.short_id == "pac_title" or "added to cart" in (n.text or "").lower()
        for n in pac_pool
    )
    if after_count is None:
        view_cart = find_by_short_id(pac_pool, "pac_view_cart_cta")
        if view_cart is not None:
            m_vc = re.search(r"(\d+)", view_cart.text or view_cart.content_desc or "")
            if m_vc:
                after_count = int(m_vc.group(1))
    if not after_subtotal or after_subtotal == "$0.00":
        pac_price = find_by_short_id(pac_pool, "pac_current_price")
        if pac_price is not None and pac_price.text:
            after_subtotal = pac_price.text.strip()

    cart_changed = (
        before_count is not None
        and after_count is not None
        and after_count > before_count
    )
    has_stepper = find_pdp_quantity_plus_button(after_nodes) is not None
    verified = pac_confirmed or cart_changed or has_stepper

    return {
        "ok": True,
        "feature": feature_name,
        "bucket": "tier1_stage",
        "staged": True,
        "added": verified,
        "fulfillment": fulfillment,
        "item_number": item_number,
        "query": query,
        "quantity": quantity,
        "product": product,
        "cart_count_before": before_count,
        "cart_count_after": after_count,
        "cart_subtotal": after_subtotal or before_subtotal,
        "detected_screen": after_screen,
        "items": extract_visible_records(after_nodes, limit=limit),
    }


def add_to_cart_for_pickup(
    device: AndroidDevice,
    *,
    item_number: str = "",
    query: str = "",
    quantity: int = 1,
    index: int = 0,
    limit: int = 20,
) -> dict[str, Any]:
    """Find a product and stage it in your Walmart cart for local store pickup without checking out."""
    return _add_to_cart(
        device,
        fulfillment="pickup",
        item_number=item_number,
        query=query,
        quantity=quantity,
        index=index,
        limit=limit,
    )


def add_to_cart_for_shipping(
    device: AndroidDevice,
    *,
    item_number: str = "",
    query: str = "",
    quantity: int = 1,
    index: int = 0,
    limit: int = 20,
) -> dict[str, Any]:
    """Find a product and stage it in your Walmart cart for shipping without checking out."""
    return _add_to_cart(
        device,
        fulfillment="shipping",
        item_number=item_number,
        query=query,
        quantity=quantity,
        index=index,
        limit=limit,
    )


def parse_cart_summary(nodes: Sequence[UiNode]) -> dict[str, Any]:
    """Parse structured cart items, quantities, fulfillment, and estimated total from Walmart's Cart screen."""
    pool = sort_visual(app_nodes(nodes, PACKAGE_NAME))
    empty = any(
        n.short_id == "cart_empty_title" or "your cart is empty" in (n.text or "").lower()
        for n in pool
    )

    item_count: int | None = None
    header = find_by_short_id(pool, "cartItemsText") or find_by_short_id(pool, "cartHeaderConstraintsLayout")
    if header is not None:
        m_cnt = re.search(r"(\d+)", header.text or header.content_desc or "")
        if m_cnt:
            item_count = int(m_cnt.group(1))

    ff_method_n = find_by_short_id(pool, "fulfillment_method")
    ff_time_n = find_by_short_id(pool, "fulfillment_time")
    ff_addr_n = find_by_short_id(pool, "fulfillment_address")
    est_total_n = find_by_short_id(pool, "estimated_total")
    estimated_total = (est_total_n.text or "").strip() if est_total_n is not None else ""

    # Map quantities from stepper count labels ('1 in cart - Charmin ...')
    qty_by_title: dict[str, int] = {}
    for n in pool:
        if n.short_id == "textview_count" and (n.text or "").strip().isdigit():
            desc = (n.content_desc or "").strip()
            m_q = re.match(r"^\d+\s+in\s+cart\s*-\s*(.+)$", desc, re.IGNORECASE)
            if m_q:
                qty_by_title[m_q.group(1).strip().lower()] = int(n.text.strip())

    cart_items: list[dict[str, Any]] = []
    line_cards = [n for n in pool if n.short_id == "cart_item_line_item"]
    line_cards.sort(key=lambda c: (c.bounds[1], c.bounds[0]))
    for card in line_cards:
        children = [n for n in pool if n is not card and _center_in_bounds(n, card.bounds)]
        name_node = next((c for c in children if c.short_id == "product_name" and (c.text or "").strip()), None)
        title = (name_node.text or "").strip() if name_node is not None else ""
        if not title:
            continue
        info_node = next((c for c in children if c.short_id == "cart_primary_info_container"), None)
        line_price_node = next((c for c in children if c.short_id == "line_price"), None)
        price = ""
        price_usd: float | None = None
        if info_node is not None and info_node.content_desc:
            m_p = PRICE_RE.search(info_node.content_desc)
            if m_p:
                price = f"${m_p.group(1)}"
                price_usd = _parse_price_usd(price)
        if not price and line_price_node is not None and line_price_node.text:
            raw_p = line_price_node.text.strip()
            if PRICE_RE.search(raw_p):
                price = raw_p
                price_usd = _parse_price_usd(raw_p)
            else:
                # Walmart compact price formatting ('$3972' -> '$39.72')
                m_compact = re.match(r"^\$(\d+)(\d{2})$", raw_p)
                if m_compact:
                    price = f"${m_compact.group(1)}.{m_compact.group(2)}"
                    price_usd = _parse_price_usd(price)

        qty = 1
        title_low = title.lower()
        for k, v in qty_by_title.items():
            if title_low.startswith(k[:24]) or k.startswith(title_low[:24]):
                qty = v
                break

        cart_items.append(
            {
                "title": title,
                "quantity": qty,
                "price": price,
                "price_usd": price_usd,
            }
        )

    if item_count is None:
        item_count = 0 if empty else sum(ci["quantity"] for ci in cart_items)

    return {
        "empty": empty,
        "item_count": item_count,
        "store": (ff_addr_n.text or "").strip() if ff_addr_n is not None else "",
        "fulfillment_method": (ff_method_n.text or "").strip() if ff_method_n is not None else "",
        "fulfillment_time": (ff_time_n.text or "").strip() if ff_time_n is not None else "",
        "estimated_total": estimated_total,
        "estimated_total_usd": _parse_price_usd(estimated_total),
        "cart_items": cart_items,
    }


def _open_cart_screen(device: AndroidDevice) -> list[UiNode]:
    """Navigate safely to Walmart's Cart screen via PAC 'View cart' or toolbar `cart_summary_view`."""
    _ensure_app_foreground(device)
    nodes = device.dump_nodes()
    screen = detect_screen(nodes, PACKAGE_NAME)
    if screen == "cart":
        return nodes
    if screen == "post_add_to_cart":
        pool = app_nodes(nodes, PACKAGE_NAME)
        view_cart = find_by_short_id(pool, "pac_view_cart_cta", clickable_only=True)
        if view_cart is not None:
            device.tap_node(view_cart, pause=1.5)
            return wait_settled(device, package_name=PACKAGE_NAME, timeout=8.0)
        close_btn = find_by_short_id(pool, "icon_close", clickable_only=True)
        if close_btn is not None:
            device.tap_node(close_btn, pause=1.0)
            nodes = device.dump_nodes()
    cart_btn = find_cart_button(nodes)
    if cart_btn is not None:
        device.tap_node(cart_btn, pause=1.4)
        return wait_settled(device, package_name=PACKAGE_NAME, timeout=8.0)
    # Try Shop tab to reveal top toolbar cart button
    shop_tab = find_bottom_tab(nodes, "Shop")
    if shop_tab is not None:
        device.tap_node(shop_tab, pause=1.0)
        nodes = wait_settled(device, package_name=PACKAGE_NAME, timeout=6.0)
        cart_btn = find_cart_button(nodes)
        if cart_btn is not None:
            device.tap_node(cart_btn, pause=1.4)
            return wait_settled(device, package_name=PACKAGE_NAME, timeout=8.0)
    return nodes


def get_cart_summary(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """List all products currently in your Walmart cart along with item quantities and the total cart cost."""
    nodes = _open_cart_screen(device)
    summary = parse_cart_summary(nodes)
    seen_titles = {ci["title"].lower() for ci in summary["cart_items"]}

    if not summary["empty"] and max_scrolls > 0 and (len(summary["cart_items"]) < (summary["item_count"] or 0)):
        for _ in range(max_scrolls):
            try:
                scroll_down(device, fraction=0.55, pause=0.8)
                more_nodes = device.dump_nodes()
            except Exception:
                break
            extra = parse_cart_summary(more_nodes)
            added = 0
            for ci in extra["cart_items"]:
                key = ci["title"].lower()
                if key not in seen_titles and len(summary["cart_items"]) < limit:
                    seen_titles.add(key)
                    summary["cart_items"].append(ci)
                    added += 1
            for k in ("estimated_total", "estimated_total_usd", "store", "fulfillment_method", "fulfillment_time"):
                if extra.get(k) not in ("", None) and summary.get(k) in ("", None):
                    summary[k] = extra[k]
            if added == 0:
                break

    return {
        "ok": True,
        "feature": "get_cart_summary",
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        **summary,
        "count": len(summary["cart_items"]),
        "items": summary["cart_items"] if summary["cart_items"] else extract_visible_records(nodes, limit=limit),
    }


def _extract_query_from_link_or_text(raw: str) -> str:
    """Turn an Amazon/Target product URL or plain description into a clean Walmart search query."""
    val = (raw or "").strip()
    if not val:
        return ""
    if val.startswith(("http://", "https://")):
        parsed = urlparse(val)
        segs = [unquote(s) for s in parsed.path.split("/") if s]
        # Amazon: /<slug>/dp/<ASIN>, Target: /p/<slug>/-/A-<TCIN>
        for i, seg in enumerate(segs):
            if seg.lower() in ("dp", "gp") and i > 0:
                return segs[i - 1].replace("-", " ").strip()
            if seg.lower() == "p" and i + 1 < len(segs):
                return segs[i + 1].replace("-", " ").strip()
        longest = max(segs, key=len, default="")
        return longest.replace("-", " ").strip()
    return val


def compare_product_price(
    device: AndroidDevice,
    *,
    query: str = "",
    limit: int = 15,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """Compare a product from an Amazon or Target link (or description) against matching Walmart listings."""
    clean_query = _extract_query_from_link_or_text(query)
    if clean_query:
        res = search_products(device, query=clean_query, limit=limit, max_scrolls=max_scrolls)
        res["feature"] = "compare_product_price"
        res["source_input"] = query
        return res
    _ensure_app_foreground(device)
    nodes = device.dump_nodes()
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": "compare_product_price",
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }


def get_store_and_fulfillment_info(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 1,
) -> dict[str, Any]:
    """Read the currently selected Walmart store location and pickup or delivery fulfillment setting."""
    _ensure_app_foreground(device)
    nodes = device.dump_nodes()
    header = _extract_store_header(nodes)
    if not header["store_location"]:
        shop_tab = find_bottom_tab(nodes, "Shop")
        if shop_tab is not None:
            device.tap_node(shop_tab, pause=1.0)
            nodes = wait_settled(device, package_name=PACKAGE_NAME, timeout=6.0)
            header = _extract_store_header(nodes)
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": "get_store_and_fulfillment_info",
        "bucket": "tier1_read",
        **header,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }


def lookup_product_by_barcode(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """Enter a barcode or UPC manually in the scanner to check a product's price, stock availability, and details."""
    meta = FEATURE_SELECTORS.get("lookup_product_by_barcode", {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": "lookup_product_by_barcode",
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }


def update_cart_item_quantity(
    device: AndroidDevice,
    *,
    query: str = "",
    value: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    """Change the quantity of a product currently in your Walmart cart."""
    nodes = _open_cart_screen(device)
    pool = sort_visual(app_nodes(nodes, PACKAGE_NAME))
    staged = False
    target_val = (value or "").strip()
    if target_val in ("+", "increase", "increment") or (target_val.isdigit() and int(target_val) > 0):
        for n in pool:
            desc = (n.content_desc or "").lower()
            sid = (n.short_id or "").lower()
            if "increase" in desc or "plus" in sid or "increment" in sid:
                if not query or query.lower() in desc:
                    device.tap_node(find_clickable_ancestor(pool, n, package=PACKAGE_NAME), pause=1.0)
                    nodes = wait_settled(device, package_name=PACKAGE_NAME, timeout=5.0)
                    staged = True
                    break
    return {
        "ok": True,
        "feature": "update_cart_item_quantity",
        "bucket": "tier1_stage",
        "staged": staged,
        "query": query,
        "value": value,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "items": extract_visible_records(nodes, limit=limit),
    }


def remove_from_cart(
    device: AndroidDevice,
    *,
    query: str = "",
    value: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    """Remove a product from your Walmart cart."""
    nodes = _open_cart_screen(device)
    pool = sort_visual(app_nodes(nodes, PACKAGE_NAME))
    staged = False
    for n in pool:
        txt = (n.text or "").strip().lower()
        desc = (n.content_desc or "").strip().lower()
        if txt == "remove" or desc.startswith("remove"):
            if not query or query.lower() in desc or query.lower() in txt:
                device.tap_node(find_clickable_ancestor(pool, n, package=PACKAGE_NAME), pause=1.2)
                nodes = wait_settled(device, package_name=PACKAGE_NAME, timeout=6.0)
                staged = True
                break
    return {
        "ok": True,
        "feature": "remove_from_cart",
        "bucket": "tier1_stage",
        "staged": staged,
        "query": query,
        "value": value,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "items": extract_visible_records(nodes, limit=limit),
    }


def track_shipment(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """Check the delivery progress, carrier details, and estimated arrival date for an active Walmart shipment."""
    meta = FEATURE_SELECTORS.get("track_shipment", {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": "track_shipment",
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }


def list_purchase_history(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """View your past and current Walmart orders from your account purchase history."""
    meta = FEATURE_SELECTORS.get("list_purchase_history", {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": "list_purchase_history",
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
    """Read unread notifications and messages in your Walmart account inbox."""
    meta = FEATURE_SELECTORS.get("list_messages", {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": "list_messages",
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }
