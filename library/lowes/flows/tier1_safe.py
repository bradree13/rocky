"""Phase A — Tier 1 Safe Autonomous Flows for Lowes (`com.lowes.android`).

Includes read-only store, product search, and product detail extractors (`tier1_read`)
plus reversible cart staging flows (`tier1_stage`).
Zero hardcoded pixel coordinates; all screen parsing filters out Android 16 launcher taskbars.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Sequence
from typing import Any

from rocky_core.device import AndroidDevice, UiNode
from rocky_core.navigation import scroll_down, scroll_up
from rocky_core.viewport import ViewportMetrics, app_nodes, sort_visual

from ..selectors import (
    FEATURE_SELECTORS,
    PACKAGE_NAME,
    RESULTS_COUNT_RE,
    detect_screen,
    find_add_to_cart_button,
    find_bottom_tab,
    find_close_sheet_button,
    find_fulfillment_option,
    find_pdp_quantity_controls,
    find_top_search_bar,
    make_nav_chain,
)

logger = logging.getLogger("rocky.bridge.lowes")

PRICE_RE = re.compile(r"\$\s*(\d[\d,]*(?:\.\d{2})?)")
STOCK_COUNT_RE = re.compile(r"\b(\d[\d,]*)\s+(?:available|in\s+stock)\b", re.IGNORECASE)
RATING_RE = re.compile(r"^\d(?:\.\d)?$")
REVIEWS_RE = re.compile(r"^([\d,]+)\s+reviews?$", re.IGNORECASE)
SWATCH_MORE_RE = re.compile(r"^\+\d+$")
AISLE_RE = re.compile(r"\baisle\b", re.IGNORECASE)
BAY_RE = re.compile(r"\bbay\b", re.IGNORECASE)
ITEM_NUM_RE = re.compile(r"item\s*#\s*([A-Za-z0-9-]+)", re.IGNORECASE)
MODEL_NUM_RE = re.compile(r"model\s*#\s*([A-Za-z0-9./-]+)", re.IGNORECASE)

_BADGE_LABELS = frozenset(
    {
        "trending now",
        "sponsored",
        "only at lowe's",
        "only at lowe’s",
        "best seller",
        "top rated",
        "save now",
        "new",
        "add to cart",
        "pickup",
        "fast delivery",
        "delivery",
        "shipping",
        "free",
    }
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


def _parse_stock_count(text: str) -> int | None:
    m = STOCK_COUNT_RE.search(text or "")
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _infer_in_stock(availability_text: str) -> bool | None:
    low = (availability_text or "").strip().lower()
    if not low:
        return None
    if any(
        neg in low
        for neg in ("out of stock", "unavailable", "not available", "sold out")
    ):
        return False
    count = _parse_stock_count(low)
    if count is not None:
        return count > 0
    if any(pos in low for pos in ("in stock", "ready today", "today", "tomorrow", "available")):
        return True
    return None


def _extract_store_name(nodes: Sequence[UiNode]) -> str:
    pool = sort_visual(app_nodes(nodes, PACKAGE_NAME))
    for n in pool:
        txt = (n.text or "").strip()
        if not txt:
            continue
        low = txt.lower()
        if ("lowe's" in low or "lowe’s" in low) and len(txt) <= 48 and not low.startswith("only at") and "rewards" not in low:
            return txt
    return ""


def _ensure_app_foreground(device: AndroidDevice) -> None:
    device.wake_screen()
    cur_pkg, _ = device.current_app()
    if cur_pkg != PACKAGE_NAME:
        device.launch_app(PACKAGE_NAME, stop_first=False, wait=1.8)


def _dismiss_overlays(device: AndroidDevice, nodes: list[UiNode]) -> list[UiNode]:
    close_sheet = find_close_sheet_button(nodes)
    if close_sheet is not None:
        device.press_back(pause=0.7)
        nodes = device.dump_nodes()
    return nodes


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
    """Ensure target app is foreground and follow the grounded navigation path."""
    _ensure_app_foreground(device)
    nodes = _dismiss_overlays(device, device.dump_nodes())

    for step in nav_path:
        tab_node = find_bottom_tab(nodes, step)
        if tab_node is not None:
            device.tap_node(tab_node, pause=1.0)
            nodes = device.dump_nodes()
            continue
        chain = make_nav_chain(step, anchor_ids)
        target = chain.resolve(nodes, package=PACKAGE_NAME)
        if target is not None:
            device.tap_node(target, pause=1.2)
            nodes = device.dump_nodes()
        else:
            logger.debug("Nav step %r not found directly on current screen; continuing.", step)
    return nodes


def _extract_product_cards(nodes: Sequence[UiNode]) -> list[tuple[UiNode, dict[str, Any]]]:
    """Parse structured product cards from a Lowe's search results screen."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return []

    vp = ViewportMetrics.from_nodes(pool, package_name=PACKAGE_NAME)
    min_card_width = int(vp.screen_width * 0.75)
    min_card_height = int(vp.screen_height * 0.10)

    product_images = [
        n
        for n in pool
        if (n.content_desc or "").strip().lower() == "product image"
    ]
    if not product_images:
        return []

    candidate_containers = [
        n
        for n in pool
        if n.clickable
        and n.width >= min_card_width
        and n.height >= min_card_height
        and n.bounds[1] >= int(vp.screen_height * 0.10)
    ]

    # Match each product image to its tightest clickable card container
    cards_by_bounds: dict[tuple[int, int, int, int], UiNode] = {}
    for img in product_images:
        enclosing = [c for c in candidate_containers if _center_in_bounds(img, c.bounds)]
        if not enclosing:
            continue
        enclosing.sort(key=lambda c: c.width * c.height)
        card = enclosing[0]
        cards_by_bounds[card.bounds] = card

    cards = sorted(cards_by_bounds.values(), key=lambda c: (c.bounds[1], c.bounds[0]))
    text_views = [
        n
        for n in pool
        if n.short_class == "TextView" and not n.password and (n.text or "").strip()
    ]

    parsed: list[tuple[UiNode, dict[str, Any]]] = []
    for card in cards:
        card_texts = [tv for tv in text_views if _center_in_bounds(tv, card.bounds)]
        card_texts.sort(key=lambda t: (t.bounds[1], t.bounds[0]))
        if not card_texts:
            continue

        title = ""
        price = ""
        price_usd: float | None = None
        rating = ""
        reviews = ""
        pickup = ""
        delivery = ""
        aisle = ""
        bay = ""
        sponsored = False
        badges: list[str] = []

        # Track section headings ("Pickup", "Fast Delivery", "Delivery", "Shipping")
        pending_section = ""
        title_candidates: list[UiNode] = []

        for tv in card_texts:
            txt = tv.text.strip()
            low = txt.lower()

            if low == "sponsored":
                sponsored = True
                badges.append(txt)
                continue
            if low in ("trending now", "only at lowe's", "only at lowe’s", "best seller", "top rated"):
                badges.append(txt)
                continue
            if low == "add to cart" or SWATCH_MORE_RE.match(txt):
                continue

            if low == "pickup":
                pending_section = "pickup"
                continue
            if low in ("fast delivery", "delivery", "shipping"):
                pending_section = "delivery"
                continue

            if AISLE_RE.search(txt) and len(txt) <= 32:
                aisle = txt
                pending_section = ""
                continue
            if BAY_RE.search(txt) and len(txt) <= 32:
                bay = txt
                pending_section = ""
                continue

            if not price and PRICE_RE.search(txt) and len(txt) <= 20:
                price = txt
                price_usd = _parse_price_usd(txt)
                pending_section = ""
                continue

            if not rating and RATING_RE.match(txt):
                rating = txt
                pending_section = ""
                continue
            if not reviews and REVIEWS_RE.match(txt):
                reviews = txt
                pending_section = ""
                continue

            if pending_section == "pickup" and not pickup:
                pickup = txt
                pending_section = ""
                continue
            if pending_section == "delivery" and not delivery:
                delivery = txt
                pending_section = ""
                continue

            if low not in _BADGE_LABELS:
                title_candidates.append(tv)

        if title_candidates:
            # Product title is typically the first long descriptive text on the right column
            long_cands = [t for t in title_candidates if len(t.text.strip()) >= 12]
            chosen = long_cands[0] if long_cands else title_candidates[0]
            title = chosen.text.strip()
        else:
            chosen = None

        if not title:
            continue

        location_parts = [p for p in (aisle, bay) if p]
        location = ", ".join(location_parts)
        stock_count = _parse_stock_count(pickup)
        in_stock = _infer_in_stock(pickup)

        record: dict[str, Any] = {
            "brand": "",
            "title": title,
            "item_number": "",
            "model_number": "",
            "price": price,
            "price_usd": price_usd,
            "in_stock": in_stock,
            "stock_count": stock_count,
            "pickup": pickup,
            "delivery": delivery,
            "aisle": aisle,
            "bay": bay,
            "location": location,
            "rating": rating,
            "reviews": reviews,
            "sponsored": sponsored,
        }
        # Prefer tapping the title TextView inside the card so we never hit 'Add to Cart' or a swatch
        tap_target = chosen if chosen is not None else card
        parsed.append((tap_target, record))
    return parsed


def _normalize_item_number(value: str) -> str:
    cleaned = re.sub(r"^\s*(?:item\s*)?#?\s*", "", value or "", flags=re.IGNORECASE)
    return cleaned.strip()


def _wait_for_pdp_loaded(device: AndroidDevice, *, timeout: float = 12.0) -> list[UiNode]:
    """Poll until the Product Detail screen finishes loading (progress bar gone)."""
    deadline = time.monotonic() + timeout
    nodes = device.dump_nodes()
    while time.monotonic() < deadline:
        pool = app_nodes(nodes, PACKAGE_NAME)
        loading = any(n.short_id == "product_detail_progress_bar" for n in pool)
        if detect_screen(nodes, PACKAGE_NAME) == "product_detail" and not loading:
            has_content = any(
                (n.content_desc or "").strip().lower() == "formattedprice"
                or ITEM_NUM_RE.search(n.text or "") is not None
                or "add to cart" in (n.text or "").lower()
                for n in pool
            )
            if has_content:
                return nodes
        time.sleep(0.5)
        nodes = device.dump_nodes()
    return nodes


def _wait_for_search_results(device: AndroidDevice, *, timeout: float = 8.0) -> list[UiNode]:
    """Poll until the Search Results screen is visible again after pressing back."""
    deadline = time.monotonic() + timeout
    nodes = device.dump_nodes()
    while time.monotonic() < deadline:
        if detect_screen(nodes, PACKAGE_NAME) == "search_results":
            return nodes
        time.sleep(0.45)
        nodes = device.dump_nodes()
    return nodes


def parse_search_results(nodes: Sequence[UiNode]) -> dict[str, Any]:
    """Parse store name, total result count, and visible product cards from search results."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    store = _extract_store_name(pool)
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
        "store": store,
        "total_results": total_results,
        "products": products,
    }


def collect_search_products(
    device: AndroidDevice,
    *,
    initial_nodes: Sequence[UiNode],
    limit: int = 15,
    max_scrolls: int = 2,
    include_item_numbers: bool = True,
    detail_limit: int = 5,
) -> dict[str, Any]:
    """Collect deduplicated product cards across bounded vertical scrolls, optionally enriching Item # and Model #."""
    first = parse_search_results(initial_nodes)
    store = first["store"]
    total_results = first["total_results"]

    collected: list[dict[str, Any]] = []
    index_by_title: dict[str, int] = {}
    enriched_keys: set[str] = set()

    def _completeness(rec: dict[str, Any]) -> int:
        return sum(
            1
            for k in (
                "item_number",
                "model_number",
                "brand",
                "price",
                "pickup",
                "delivery",
                "location",
                "rating",
                "reviews",
            )
            if rec.get(k)
        )

    def _merge(batch: Sequence[dict[str, Any]]) -> int:
        changed = 0
        for rec in batch:
            key = rec["title"].strip().lower()
            if key in index_by_title:
                idx = index_by_title[key]
                existing = collected[idx]
                merged_rec = dict(rec)
                # Preserve already-enriched identifiers when upgrading a clipped card
                for keep_key in ("brand", "item_number", "model_number"):
                    if not merged_rec.get(keep_key) and existing.get(keep_key):
                        merged_rec[keep_key] = existing[keep_key]
                if _completeness(merged_rec) > _completeness(existing):
                    collected[idx] = merged_rec
                    changed += 1
                continue
            if len(collected) >= limit:
                break
            index_by_title[key] = len(collected)
            collected.append(rec)
            changed += 1
        return changed

    def _enrich_visible_page(page_nodes: Sequence[UiNode]) -> list[UiNode]:
        """Tap visible product titles (up to detail_limit) to read Item # and Model # from PDP top."""
        cur_nodes = list(page_nodes)
        if not include_item_numbers or detail_limit <= 0:
            return cur_nodes

        while len(enriched_keys) < min(detail_limit, limit):
            vp = ViewportMetrics.from_nodes(
                app_nodes(cur_nodes, PACKAGE_NAME),
                package_name=PACKAGE_NAME,
            )
            safe_tap_bottom = int(vp.screen_height * 0.87)
            next_target: tuple[UiNode, str] | None = None
            for tap_node, rec in _extract_product_cards(cur_nodes):
                key = rec["title"].strip().lower()
                if key not in index_by_title or key in enriched_keys:
                    continue
                if tap_node.bounds[3] > safe_tap_bottom:
                    continue
                next_target = (tap_node, key)
                break

            if next_target is None:
                break

            tap_node, key = next_target
            enriched_keys.add(key)
            device.tap_node(tap_node, pause=1.1)
            pdp_nodes = _wait_for_pdp_loaded(device, timeout=10.0)
            if detect_screen(pdp_nodes, PACKAGE_NAME) == "product_detail":
                detail = parse_product_details(pdp_nodes)
                idx = index_by_title[key]
                for field in ("brand", "item_number", "model_number"):
                    if detail.get(field):
                        collected[idx][field] = detail[field]
                if not collected[idx].get("price") and detail.get("price"):
                    collected[idx]["price"] = detail["price"]
                    collected[idx]["price_usd"] = detail["price_usd"]
                if not collected[idx].get("location") and detail.get("location"):
                    collected[idx]["location"] = detail["location"]
                device.press_back(pause=0.7)
                cur_nodes = _wait_for_search_results(device, timeout=8.0)
                if detect_screen(cur_nodes, PACKAGE_NAME) != "search_results":
                    break
            else:
                cur_nodes = pdp_nodes
                if detect_screen(cur_nodes, PACKAGE_NAME) != "search_results":
                    break
        return cur_nodes

    _merge(first["products"])
    current_nodes = _enrich_visible_page(initial_nodes)

    if len(collected) < limit and max_scrolls > 0 and detect_screen(current_nodes, PACKAGE_NAME) == "search_results":
        for _ in range(max_scrolls):
            if len(collected) >= limit:
                break
            try:
                scroll_down(device, fraction=0.60, pause=0.8)
                more_nodes = device.dump_nodes()
            except Exception:
                break
            parsed = parse_search_results(more_nodes)
            if not store and parsed["store"]:
                store = parsed["store"]
            if total_results is None and parsed["total_results"] is not None:
                total_results = parsed["total_results"]
            added = _merge(parsed["products"])
            current_nodes = _enrich_visible_page(more_nodes)
            if added == 0:
                break

    return {
        "store": store,
        "total_results": total_results,
        "products": collected[:limit],
    }


def _open_search_input(device: AndroidDevice) -> tuple[UiNode | None, list[UiNode]]:
    """Navigate to Lowe's top search input field from Home, Search Results, PDP, or other tabs."""
    _ensure_app_foreground(device)
    nodes = _dismiss_overlays(device, device.dump_nodes())
    screen = detect_screen(nodes, PACKAGE_NAME)

    # If on another tab without a top search bar, tap the Shop tab first
    search_bar = find_top_search_bar(nodes)
    if search_bar is None:
        shop_tab = find_bottom_tab(nodes, "Shop")
        if shop_tab is not None:
            device.tap_node(shop_tab, pause=1.0)
            nodes = _dismiss_overlays(device, device.dump_nodes())
            screen = detect_screen(nodes, PACKAGE_NAME)
            search_bar = find_top_search_bar(nodes)

    if search_bar is None:
        # Back out up to twice to reach Home/Search
        for _ in range(2):
            device.press_back(pause=0.8)
            nodes = _dismiss_overlays(device, device.dump_nodes())
            screen = detect_screen(nodes, PACKAGE_NAME)
            search_bar = find_top_search_bar(nodes)
            if search_bar is not None:
                break

    if search_bar is None:
        return None, nodes

    # If on Home, Product Detail, or Search Results, tap the search bar / search icon to open focused Search input
    if screen != "search_input" or not search_bar.focused:
        device.tap_node(search_bar, pause=1.1)
        nodes = device.dump_nodes()
        search_bar = find_top_search_bar(nodes)

    return search_bar, nodes


def _submit_search_query(
    device: AndroidDevice,
    query: str,
    *,
    timeout: float = 12.0,
) -> tuple[bool, list[UiNode], str]:
    """Enter a search query into the Lowe's top search bar and wait for results to load."""
    search_input, nodes = _open_search_input(device)
    if search_input is None:
        return False, nodes, "Could not locate the top search bar in the Lowe's app."

    # Clear existing text if any and type the requested query
    device.set_field_text(search_input, query, clear_first=True)
    time.sleep(0.35)
    device.press_enter(pause=1.2)

    deadline = time.monotonic() + timeout
    nodes = device.dump_nodes()
    while time.monotonic() < deadline:
        screen = detect_screen(nodes, PACKAGE_NAME)
        pool = app_nodes(nodes, PACKAGE_NAME)
        if screen == "product_detail":
            # Exact item # / model # search redirects directly to PDP — wait for spinner to clear
            if any(n.short_id == "product_detail_progress_bar" for n in pool):
                time.sleep(0.5)
                nodes = device.dump_nodes()
                continue
            return True, nodes, ""
        if screen == "search_results":
            # Wait until actual product cards or an explicit empty-results message finishes rendering
            # (prevents returning prematurely during the transitional shell or item-# PDP redirect)
            if _extract_product_cards(pool):
                return True, nodes, ""
            vis_low = " | ".join((n.label or "").lower() for n in pool if n.label)
            if any(msg in vis_low for msg in ("no results", "couldn't find", "0 results", "did not match")):
                return True, nodes, ""
        time.sleep(0.55)
        nodes = device.dump_nodes()

    return True, nodes, ""


def parse_product_details(nodes: Sequence[UiNode]) -> dict[str, Any]:
    """Extract structured details (brand, title, item/model #, price, location, stock) from PDP nodes."""
    pool = sort_visual(app_nodes(nodes, PACKAGE_NAME))
    details: dict[str, Any] = {
        "brand": "",
        "title": "",
        "item_number": "",
        "model_number": "",
        "price": "",
        "price_usd": None,
        "store": _extract_store_name(pool),
        "location": "",
        "in_stock": None,
        "stock_count": None,
        "pickup": "",
        "shipping": "",
    }

    vp = ViewportMetrics.from_nodes(pool, package_name=PACKAGE_NAME)
    content_top = int(vp.screen_height * 0.07)
    content_bottom = int(vp.screen_height * 0.88)

    # 1. Exact content-desc anchors first
    for n in pool:
        desc_low = (n.content_desc or "").strip().lower()
        txt = (n.text or "").strip()
        if desc_low == "formattedprice" and txt:
            details["price"] = txt
            details["price_usd"] = _parse_price_usd(txt)
        elif n.short_class == "ImageView" and n.content_desc and n.width >= int(vp.screen_width * 0.7):
            if len(n.content_desc.strip()) >= 10 and not details["title"]:
                details["title"] = n.content_desc.strip()

    # 2. TextView scan for Item #, Model #, Aisle/Bay, Brand, Title, Price
    content_tvs = [
        n
        for n in pool
        if n.short_class == "TextView"
        and (n.text or "").strip()
        and content_top <= n.bounds[1] <= content_bottom
    ]
    for idx, tv in enumerate(content_tvs):
        txt = tv.text.strip()
        m_item = ITEM_NUM_RE.search(txt)
        if m_item and not details["item_number"]:
            details["item_number"] = m_item.group(1)
            # Often the TextViews immediately preceding Item # are Brand + Title
            if idx >= 1 and not details["title"] and len(content_tvs[idx - 1].text.strip()) >= 10:
                details["title"] = content_tvs[idx - 1].text.strip()
            if idx >= 2 and not details["brand"] and len(content_tvs[idx - 2].text.strip()) <= 36:
                cand_brand = content_tvs[idx - 2].text.strip()
                if not PRICE_RE.search(cand_brand) and cand_brand.lower() not in _BADGE_LABELS:
                    details["brand"] = cand_brand
            continue
        m_model = MODEL_NUM_RE.search(txt)
        if m_model and not details["model_number"]:
            details["model_number"] = m_model.group(1)
            continue
        if (AISLE_RE.search(txt) or BAY_RE.search(txt)) and len(txt) <= 48 and not details["location"]:
            details["location"] = txt
            continue
        if not details["price"] and PRICE_RE.fullmatch(txt):
            details["price"] = txt
            details["price_usd"] = _parse_price_usd(txt)

    # 3. Brand fallback: clickable TextView directly above title
    if not details["brand"] and details["title"]:
        title_node = next(
            (tv for tv in content_tvs if tv.text.strip() == details["title"]),
            None,
        )
        if title_node is not None:
            above = [
                tv
                for tv in content_tvs
                if tv.clickable
                and tv.bounds[3] <= title_node.bounds[1] + 12
                and tv.bounds[1] >= title_node.bounds[1] - int(vp.screen_height * 0.08)
                and len(tv.text.strip()) <= 36
            ]
            if above:
                details["brand"] = above[-1].text.strip()

    # 4. Pickup and Shipping fulfillment boxes (from scrolled PDP)
    pickup_box = next(
        (n for n in pool if (n.content_desc or "").strip().lower() == "pickup" and n.width >= int(vp.screen_width * 0.3)),
        None,
    )
    if pickup_box is not None:
        p_texts = [
            tv.text.strip()
            for tv in content_tvs
            if _center_in_bounds(tv, pickup_box.bounds) and tv.text.strip().lower() != "pickup"
        ]
        if p_texts:
            details["pickup"] = " | ".join(p_texts)
            details["stock_count"] = _parse_stock_count(details["pickup"])
            details["in_stock"] = _infer_in_stock(details["pickup"])

    shipping_box = next(
        (n for n in pool if (n.content_desc or "").strip().lower() == "shipping" and n.width >= int(vp.screen_width * 0.3)),
        None,
    )
    if shipping_box is not None:
        s_texts = [
            tv.text.strip()
            for tv in content_tvs
            if _center_in_bounds(tv, shipping_box.bounds) and tv.text.strip().lower() != "shipping"
        ]
        if s_texts:
            details["shipping"] = " | ".join(s_texts)

    return details


def get_store_overview(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """Retrieve the currently selected local Lowe's store and featured shopping departments from the Home screen."""
    meta = FEATURE_SELECTORS.get("get_store_overview", {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    if detect_screen(nodes, PACKAGE_NAME) != "home":
        shop_tab = find_bottom_tab(nodes, "Shop")
        if shop_tab is not None:
            device.tap_node(shop_tab, pause=1.0)
            nodes = device.dump_nodes()
    store = _extract_store_name(nodes)
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {
        "ok": True,
        "feature": "get_store_overview",
        "bucket": "tier1_read",
        "store": store,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }


def search_products(
    device: AndroidDevice,
    *,
    query: str = "",
    limit: int = 15,
    max_scrolls: int = 2,
    include_item_numbers: bool = True,
    detail_limit: int = 5,
) -> dict[str, Any]:
    """Search for Lowe's products by description, item number, or model number and return matches."""
    clean_query = (query or "").strip()
    if not clean_query:
        return {
            "ok": False,
            "feature": "search_products",
            "bucket": "tier1_read",
            "error": "A non-empty search query is required (e.g., product description, item #, or model #).",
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

    # Exact item/model number search may land directly on a Product Detail screen
    if screen == "product_detail":
        nodes = _wait_for_pdp_loaded(device, timeout=10.0)
        detail = parse_product_details(nodes)
        if max_scrolls > 0 and (not detail.get("pickup") or not detail.get("store")):
            for _ in range(min(max_scrolls, 2)):
                try:
                    scroll_down(device, fraction=0.55, pause=0.8)
                    more_nodes = device.dump_nodes()
                except Exception:
                    break
                extra = parse_product_details(more_nodes)
                for k, v in extra.items():
                    if v not in ("", None) and detail.get(k) in ("", None):
                        detail[k] = v
                if detail.get("pickup") and detail.get("store"):
                    break
        products = [detail] if detail.get("title") or detail.get("item_number") else []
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

    collected = collect_search_products(
        device,
        initial_nodes=nodes,
        limit=limit,
        max_scrolls=max_scrolls,
        include_item_numbers=include_item_numbers,
        detail_limit=detail_limit,
    )
    products = collected["products"]
    return {
        "ok": True,
        "feature": "search_products",
        "bucket": "tier1_read",
        "query": clean_query,
        "store": collected["store"],
        "total_results": collected["total_results"],
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(products),
        "products": products,
        "items": products,
    }


def _open_product_detail(
    device: AndroidDevice,
    *,
    item_number: str = "",
    query: str = "",
    index: int = 0,
) -> tuple[bool, list[UiNode], str]:
    """Navigate to a Product Detail screen by item_number, query, or current screen."""
    norm_item = _normalize_item_number(item_number)
    clean_query = (query or "").strip()

    if norm_item:
        _ensure_app_foreground(device)
        cur_nodes = _dismiss_overlays(device, device.dump_nodes())
        if detect_screen(cur_nodes, PACKAGE_NAME) == "product_detail":
            cur_detail = parse_product_details(cur_nodes)
            if cur_detail.get("item_number", "").lower() == norm_item.lower():
                return True, cur_nodes, ""

    search_term = norm_item or clean_query
    if search_term:
        ok, nodes, err = _submit_search_query(device, search_term)
        if not ok:
            return False, nodes, err
    else:
        _ensure_app_foreground(device)
        nodes = _dismiss_overlays(device, device.dump_nodes())

    screen = detect_screen(nodes, PACKAGE_NAME)
    if screen == "search_results":
        cards = _extract_product_cards(nodes)
        if index >= len(cards):
            return (
                False,
                nodes,
                f"Product index {index} out of range ({len(cards)} visible results).",
            )
        tap_node, _ = cards[index]
        device.tap_node(tap_node, pause=1.2)
        nodes = _wait_for_pdp_loaded(device, timeout=12.0)
        screen = detect_screen(nodes, PACKAGE_NAME)
    elif screen == "product_detail":
        nodes = _wait_for_pdp_loaded(device, timeout=12.0)
        screen = detect_screen(nodes, PACKAGE_NAME)

    if screen != "product_detail":
        return (
            False,
            nodes,
            "Not on a product detail screen. Pass an item_number (e.g. '72604') or product query.",
        )

    if norm_item:
        opened = parse_product_details(nodes)
        opened_item = (opened.get("item_number") or "").strip()
        if opened_item and opened_item.lower() != norm_item.lower():
            return (
                False,
                nodes,
                f"Expected Item #{norm_item}, but opened Item #{opened_item} ({opened.get('title', '')}).",
            )

    return True, nodes, ""


def get_product_details(
    device: AndroidDevice,
    *,
    query: str = "",
    index: int = 0,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """Retrieve the current price, available in-stock count, item/model numbers, and aisle/bay location for a product."""
    if index < 0:
        raise ValueError("index must be >= 0.")

    clean_query = (query or "").strip()
    ok, nodes, err = _open_product_detail(device, query=clean_query, index=index)
    screen = detect_screen(nodes, PACKAGE_NAME)
    if not ok:
        return {
            "ok": False,
            "feature": "get_product_details",
            "bucket": "tier1_read",
            "query": clean_query,
            "error": err,
            "detected_screen": screen,
        }

    merged = parse_product_details(nodes)
    raw_items = extract_visible_records(nodes, limit=limit)

    # Scroll down to capture "How to Get It" pickup/shipping availability if not yet visible
    if max_scrolls > 0 and (not merged["pickup"] or not merged["store"]):
        seen_text = {r["text"] for r in raw_items}
        for _ in range(max_scrolls):
            try:
                scroll_down(device, fraction=0.55, pause=0.8)
                more_nodes = device.dump_nodes()
            except Exception:
                break
            extra = parse_product_details(more_nodes)
            for k, v in extra.items():
                if v not in ("", None) and merged.get(k) in ("", None):
                    merged[k] = v
            for rec in extract_visible_records(more_nodes, limit=limit):
                if rec["text"] not in seen_text and len(raw_items) < limit:
                    seen_text.add(rec["text"])
                    raw_items.append(rec)
            if merged["pickup"] and merged["store"]:
                break

    return {
        "ok": True,
        "feature": "get_product_details",
        "bucket": "tier1_read",
        "query": clean_query,
        "detected_screen": screen,
        "product": merged,
        "count": len(raw_items),
        "items": raw_items,
    }


def _set_pdp_quantity(device: AndroidDevice, nodes: list[UiNode], quantity: int) -> tuple[bool, list[UiNode], str]:
    """Set the desired integer quantity in the PDP sticky quantity control."""
    minus_btn, qty_input, plus_btn = find_pdp_quantity_controls(nodes)
    if qty_input is None:
        return False, nodes, "Could not locate the quantity control on the Product Detail screen."

    try:
        current_qty = int((qty_input.text or "1").strip())
    except ValueError:
        current_qty = 1

    if current_qty == quantity:
        return True, nodes, ""

    # Prefer tapping + / - for small quantities so no soft keyboard obscures Add to Cart
    diff = quantity - current_qty
    if 1 <= quantity <= 12 and ((diff > 0 and plus_btn is not None) or (diff < 0 and minus_btn is not None)):
        btn = plus_btn if diff > 0 else minus_btn
        assert btn is not None
        for _ in range(abs(diff)):
            device.tap_node(btn, pause=0.25)
        nodes = device.dump_nodes()
        _, updated_input, _ = find_pdp_quantity_controls(nodes)
        if updated_input is not None and (updated_input.text or "").strip() == str(quantity):
            return True, nodes, ""
        qty_input = updated_input or qty_input

    # Fallback: direct text entry for larger quantities (or if stepper tap did not update)
    device.set_field_text(qty_input, str(quantity), clear_first=True)
    device.hide_keyboard()
    time.sleep(0.35)
    nodes = device.dump_nodes()
    _, verified_input, _ = find_pdp_quantity_controls(nodes)
    if verified_input is not None and (verified_input.text or "").strip() == str(quantity):
        return True, nodes, ""

    observed = (verified_input.text if verified_input is not None else "") or "unknown"
    return False, nodes, f"Failed to set quantity to {quantity} (observed {observed!r})."


def _add_to_cart(
    device: AndroidDevice,
    *,
    fulfillment: str,
    item_number: str = "",
    query: str = "",
    quantity: int = 1,
    index: int = 0,
) -> dict[str, Any]:
    """Open product PDP, select fulfillment ('pickup' or 'shipping'), set quantity, and tap Add to Cart."""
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
            "added": False,
            "fulfillment": fulfillment,
            "quantity": quantity,
            "error": err,
            "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        }

    product = parse_product_details(nodes)

    # Locate and select the requested fulfillment option ('pickup' or 'shipping')
    fulfillment_btn = find_fulfillment_option(nodes, fulfillment)
    if fulfillment_btn is None:
        for _ in range(3):
            try:
                scroll_down(device, fraction=0.55, pause=0.8)
                nodes = device.dump_nodes()
            except Exception:
                break
            extra = parse_product_details(nodes)
            for k, v in extra.items():
                if v not in ("", None) and product.get(k) in ("", None):
                    product[k] = v
            fulfillment_btn = find_fulfillment_option(nodes, fulfillment)
            if fulfillment_btn is not None:
                break

    if fulfillment_btn is None:
        return {
            "ok": False,
            "feature": feature_name,
            "bucket": "tier1_stage",
            "added": False,
            "fulfillment": fulfillment,
            "quantity": quantity,
            "product": product,
            "error": f"Could not find the {fulfillment!r} fulfillment option on this product page.",
            "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        }

    device.tap_node(fulfillment_btn, pause=0.7)
    nodes = device.dump_nodes()
    extra = parse_product_details(nodes)
    for k, v in extra.items():
        if v not in ("", None) and product.get(k) in ("", None):
            product[k] = v

    # Set requested quantity
    qty_ok, nodes, qty_err = _set_pdp_quantity(device, nodes, quantity)
    if not qty_ok:
        return {
            "ok": False,
            "feature": feature_name,
            "bucket": "tier1_stage",
            "added": False,
            "fulfillment": fulfillment,
            "quantity": quantity,
            "product": product,
            "error": qty_err,
            "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        }

    # Tap Add to Cart
    add_btn = find_add_to_cart_button(nodes)
    if add_btn is None:
        return {
            "ok": False,
            "feature": feature_name,
            "bucket": "tier1_stage",
            "added": False,
            "fulfillment": fulfillment,
            "quantity": quantity,
            "product": product,
            "error": "Could not locate the 'Add to Cart' button on the Product Detail screen.",
            "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        }

    device.tap_node(add_btn, pause=1.5)
    after_nodes = device.dump_nodes()
    return {
        "ok": True,
        "feature": feature_name,
        "bucket": "tier1_stage",
        "added": True,
        "staged": True,
        "fulfillment": fulfillment,
        "quantity": quantity,
        "product": product,
        "detected_screen": detect_screen(after_nodes, PACKAGE_NAME),
        "items": extract_visible_records(after_nodes, limit=15),
    }


def add_to_cart_for_pickup(
    device: AndroidDevice,
    *,
    item_number: str = "",
    query: str = "",
    quantity: int = 1,
    index: int = 0,
) -> dict[str, Any]:
    """Add a selected product to the shopping cart with store pickup fulfillment."""
    return _add_to_cart(
        device,
        fulfillment="pickup",
        item_number=item_number,
        query=query,
        quantity=quantity,
        index=index,
    )


def add_to_cart_for_shipping(
    device: AndroidDevice,
    *,
    item_number: str = "",
    query: str = "",
    quantity: int = 1,
    index: int = 0,
) -> dict[str, Any]:
    """Add a selected product to the shopping cart with shipping delivery fulfillment."""
    return _add_to_cart(
        device,
        fulfillment="shipping",
        item_number=item_number,
        query=query,
        quantity=quantity,
        index=index,
    )


def parse_cart_summary(nodes: Sequence[UiNode]) -> dict[str, Any]:
    """Parse structured cart items, quantities, subtotal, tax, and estimated total from the Shopping Cart screen."""
    pool = sort_visual(app_nodes(nodes, PACKAGE_NAME))
    empty = any(
        n.short_id == "labelEmptyCart" or "your cart is empty" in (n.text or "").lower()
        for n in pool
    )

    # Cart item count from 'Cart (2)' header
    header_count: int | None = None
    for n in pool:
        m = re.match(r"^Cart\s*\((\d+)\)$", (n.text or n.content_desc or "").strip(), re.IGNORECASE)
        if m:
            header_count = int(m.group(1))
            break

    # Parse each primaryCartItemLayout card
    cart_items: list[dict[str, Any]] = []
    item_containers = [n for n in pool if n.short_id == "primaryCartItemLayout"]
    item_containers.sort(key=lambda c: (c.bounds[1], c.bounds[0]))
    for box in item_containers:
        children = [n for n in pool if n is not box and _center_in_bounds(n, box.bounds)]
        title = ""
        quantity: int | None = None
        fulfillment = ""
        lead_time = ""
        line_total = ""
        line_total_usd: float | None = None
        unit_price = ""
        unit_price_usd: float | None = None

        for ch in children:
            sid = ch.short_id
            txt = (ch.text or "").strip()
            if sid == "tvItemDescription" and txt:
                title = txt
            elif sid == "quantityInputField" and txt:
                try:
                    quantity = int(txt)
                except ValueError:
                    pass
            elif sid == "tv_fulfillment_method" and txt:
                fulfillment = txt
            elif sid == "tv_fulfillment_method_lead_time" and txt:
                lead_time = txt
            elif ch.short_class == "TextView" and txt and PRICE_RE.search(txt):
                if "each" in txt.lower():
                    unit_price = txt
                    unit_price_usd = _parse_price_usd(txt)
                elif not line_total:
                    line_total = txt
                    line_total_usd = _parse_price_usd(txt)

        if title:
            cart_items.append(
                {
                    "title": title,
                    "quantity": quantity if quantity is not None else 1,
                    "line_total": line_total,
                    "line_total_usd": line_total_usd,
                    "unit_price": unit_price or line_total,
                    "unit_price_usd": unit_price_usd if unit_price_usd is not None else line_total_usd,
                    "fulfillment": fulfillment,
                    "lead_time": lead_time,
                }
            )

    # Parse Order Summary key/value pairs on the same horizontal row
    tvs = [n for n in pool if n.short_class == "TextView" and (n.text or "").strip()]

    def _row_value_for(prefix: str) -> str:
        low_prefix = prefix.lower()
        for label_node in tvs:
            if label_node.text.strip().lower().startswith(low_prefix):
                lcy = label_node.center[1]
                same_row = [
                    n
                    for n in tvs
                    if n is not label_node
                    and n.bounds[0] > label_node.bounds[2]
                    and abs(n.center[1] - lcy) <= max(label_node.height, 24)
                ]
                if same_row:
                    same_row.sort(key=lambda n: n.bounds[0])
                    return same_row[-1].text.strip()
        return ""

    subtotal = _row_value_for("subtotal")
    estimated_tax = _row_value_for("estimated tax")
    estimated_total = _row_value_for("estimated total")

    item_count = (
        header_count
        if header_count is not None
        else sum(int(ci.get("quantity") or 1) for ci in cart_items)
    )

    return {
        "empty": empty,
        "store": _extract_store_name(pool),
        "item_count": item_count,
        "cart_items": cart_items,
        "subtotal": subtotal,
        "subtotal_usd": _parse_price_usd(subtotal),
        "estimated_tax": estimated_tax,
        "estimated_total": estimated_total or subtotal,
        "estimated_total_usd": _parse_price_usd(estimated_total or subtotal),
    }


def _open_cart_screen(device: AndroidDevice) -> list[UiNode]:
    """Navigate safely to the Shopping Cart screen without ever tapping 'Add to Cart'."""
    _ensure_app_foreground(device)
    nodes = _dismiss_overlays(device, device.dump_nodes())
    screen = detect_screen(nodes, PACKAGE_NAME)

    if screen == "cart":
        pool = app_nodes(nodes, PACKAGE_NAME)
        if not any(n.short_id in ("primaryCartItemLayout", "labelEmptyCart") for n in pool):
            for _ in range(2):
                try:
                    scroll_up(device, fraction=0.65, pause=0.7)
                    nodes = device.dump_nodes()
                except Exception:
                    break
                if any(n.short_id in ("primaryCartItemLayout", "labelEmptyCart") for n in app_nodes(nodes, PACKAGE_NAME)):
                    break
        return nodes

    # If the post-add 'Item Added' sheet is open, tap 'Continue to Cart' directly
    if screen == "item_added_sheet":
        pool = app_nodes(nodes, PACKAGE_NAME)
        cont = next(
            (n for n in pool if (n.text or n.content_desc or "").strip().lower() == "continue to cart"),
            None,
        )
        if cont is not None:
            from rocky_core.selectors import find_clickable_ancestor

            device.tap_node(find_clickable_ancestor(pool, cont, package=PACKAGE_NAME), pause=1.8)
            nodes = device.dump_nodes()
            if detect_screen(nodes, PACKAGE_NAME) == "cart":
                return nodes

    # Tap the bottom-nav 'Cart' tab strictly (never substring-matching 'Add to Cart')
    for _ in range(3):
        cart_tab = find_bottom_tab(nodes, "Cart")
        if cart_tab is not None:
            device.tap_node(cart_tab, pause=1.5)
            nodes = device.dump_nodes()
            if detect_screen(nodes, PACKAGE_NAME) == "cart":
                return nodes
        device.press_back(pause=0.8)
        nodes = _dismiss_overlays(device, device.dump_nodes())
        if detect_screen(nodes, PACKAGE_NAME) == "cart":
            return nodes

    return nodes


def get_cart_summary(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """List all products currently in the shopping cart along with their quantities and the total cart cost."""
    nodes = _open_cart_screen(device)
    merged = parse_cart_summary(nodes)
    seen_titles = {ci["title"].lower() for ci in merged["cart_items"]}

    # Scroll down to capture any remaining cart items and the Order Summary totals
    if not merged["empty"] and max_scrolls > 0 and not merged["estimated_total"]:
        for _ in range(max_scrolls):
            try:
                scroll_down(device, fraction=0.55, pause=0.8)
                more_nodes = device.dump_nodes()
            except Exception:
                break
            extra = parse_cart_summary(more_nodes)
            for ci in extra["cart_items"]:
                key = ci["title"].lower()
                if key not in seen_titles and len(merged["cart_items"]) < limit:
                    seen_titles.add(key)
                    merged["cart_items"].append(ci)
            for k in ("subtotal", "subtotal_usd", "estimated_tax", "estimated_total", "estimated_total_usd", "store"):
                if extra.get(k) not in ("", None) and merged.get(k) in ("", None):
                    merged[k] = extra[k]
            if merged["estimated_total"]:
                break

    return {
        "ok": True,
        "feature": "get_cart_summary",
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        **merged,
        "count": len(merged["cart_items"]),
        "items": merged["cart_items"],
    }


def update_cart_item_quantity(
    device: AndroidDevice,
    *,
    query: str = "",
    value: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    """Change the quantity count of an existing product in the shopping cart."""
    meta = FEATURE_SELECTORS.get("update_cart_item_quantity", {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    boundary = meta.get("boundary_label") or ""
    staged = False
    if boundary:
        chain = make_nav_chain(boundary, meta.get("anchor_ids", []))
        btn = chain.resolve(nodes, package=PACKAGE_NAME)
        if btn is not None:
            device.tap_node(btn, pause=1.2)
            nodes = device.dump_nodes()
            staged = True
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
    """Remove a specified product from the shopping cart."""
    meta = FEATURE_SELECTORS.get("remove_from_cart", {})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    boundary = meta.get("boundary_label") or ""
    staged = False
    if boundary:
        chain = make_nav_chain(boundary, meta.get("anchor_ids", []))
        btn = chain.resolve(nodes, package=PACKAGE_NAME)
        if btn is not None:
            device.tap_node(btn, pause=1.2)
            nodes = device.dump_nodes()
            staged = True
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
