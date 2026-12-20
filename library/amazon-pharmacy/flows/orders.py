"""Upcoming and past orders retrieval for Amazon Pharmacy."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from ..config import AppConfig
from rocky_core.device import AndroidDevice, UiNode
from ..models import OrderItem, OrdersResult, OrderTrackingEvent, PharmacyOrder
from ..selectors import (
    AMAZON_PACKAGE,
    extract_signed_in_user,
    find_by_label,
    find_store_back_button,
    screen_width_estimate,
    webview_viewport_bounds,
)
from .common import (
    DeviceLockedError,
    SessionRequiredError,
    dump_nodes_ready,
    navigate_to_pharmacy_tab,
    page_fingerprint,
    scroll_down,
    scroll_to_top,
    wait_for_screens,
)

logger = logging.getLogger("amazon-pharmacy.orders")

ORDER_STATUS_RE = re.compile(
    r"^(Delivered|Arriving|Shipped|Processing|Ordered|Out for delivery|Canceled|Cancelled|Scheduled|Refill|In transit)(?:\s+(.+))?$",
    re.IGNORECASE,
)
TRACKING_STAGES = {
    "ordered",
    "order processed",
    "filled and shipped",
    "shipped",
    "out for delivery",
    "delivered",
}


@dataclass(frozen=True)
class OrderCardRef:
    order: PharmacyOrder
    header_node: UiNode
    body_node: UiNode

    @property
    def signature(self) -> tuple[str, tuple[tuple[str, str | None, str | None], ...]]:
        return (
            self.order.status_label.strip().lower(),
            tuple(
                (i.medication_name.strip().lower(), i.strength, i.days_supply)
                for i in self.order.items
            ),
        )


def _app_nodes(nodes: Sequence[UiNode]) -> list[UiNode]:
    return [n for n in nodes if n.package == AMAZON_PACKAGE]


def _split_order_spec(spec_text: str) -> tuple[str | None, str | None, str | None]:
    parts = [p.strip() for p in re.split(r"\s*[·•]\s*", spec_text) if p.strip()]
    if len(parts) >= 3:
        return parts[0], parts[1], " · ".join(parts[2:])
    if len(parts) == 2:
        return parts[0], parts[1], None
    if len(parts) == 1:
        return parts[0], None, None
    return None, None, None


def _parse_items_from_body(body_node: UiNode, app_nodes: Sequence[UiNode]) -> list[OrderItem]:
    """Extract one or more OrderItem entries inside an order card's body View."""
    bx1, by1, bx2, by2 = body_node.bounds
    child_texts = [
        n
        for n in app_nodes
        if n.short_class == "TextView"
        and n.text.strip()
        and bx1 - 4 <= n.bounds[0]
        and n.bounds[2] <= bx2 + 4
        and by1 - 4 <= n.bounds[1]
        and n.bounds[3] <= by2 + 4
    ]
    child_texts.sort(key=lambda n: (n.bounds[1], n.bounds[0]))

    items: list[OrderItem] = []
    current_name: str | None = None
    current_form: str | None = None
    current_strength: str | None = None
    current_supply: str | None = None
    current_auto = False

    def _flush() -> None:
        nonlocal current_name, current_form, current_strength, current_supply, current_auto
        if current_name:
            items.append(
                OrderItem(
                    medication_name=current_name,
                    dosage_form=current_form,
                    strength=current_strength,
                    days_supply=current_supply,
                    is_automatic_refill=current_auto,
                )
            )
        current_name = None
        current_form = None
        current_strength = None
        current_supply = None
        current_auto = False

    for t in child_texts:
        txt = t.text.strip()
        low = txt.lower()
        if low == "automatic refill order":
            current_auto = True
        elif "·" in txt or "•" in txt:
            current_form, current_strength, current_supply = _split_order_spec(txt)
        else:
            if current_name is not None:
                _flush()
            current_name = txt

    _flush()

    # Fallback when clipped at bottom of viewport (only body content-desc is present).
    if not items and body_node.content_desc.strip():
        desc = " ".join(body_node.content_desc.split())
        items.append(
            OrderItem(
                medication_name=desc.split(" ", 1)[0],
                is_automatic_refill="automatic refill order" in desc.lower(),
                raw_description=desc,
            )
        )
    return items


def parse_order_cards(
    nodes: Sequence[UiNode],
    category: Literal["upcoming", "past"],
) -> list[OrderCardRef]:
    """Parse visible order cards on the Amazon Pharmacy Orders (Upcoming or Past) screen."""
    vp_top, vp_bottom = webview_viewport_bounds(nodes)
    screen_w = screen_width_estimate(nodes)
    min_card_w = max(320, int(screen_w * 0.42))

    app_nodes = [
        n
        for n in _app_nodes(nodes)
        if n.bounds[1] >= vp_top and n.bounds[3] <= vp_bottom + 4
    ]

    # Order status headers: clickable Views with status desc like 'Delivered Dec 3' (height ~16-80).
    headers = [
        n
        for n in app_nodes
        if n.clickable
        and n.short_class == "View"
        and n.content_desc.strip()
        and (n.bounds[2] - n.bounds[0]) >= min_card_w
        and 16 <= (n.bounds[3] - n.bounds[1]) <= 80
        and ORDER_STATUS_RE.match(n.content_desc.strip())
    ]
    headers.sort(key=lambda n: n.bounds[1])

    # Order bodies: clickable Views immediately below each header.
    bodies = [
        n
        for n in app_nodes
        if n.clickable
        and n.short_class == "View"
        and n.content_desc.strip()
        and (n.bounds[2] - n.bounds[0]) >= min_card_w
        and not ORDER_STATUS_RE.match(n.content_desc.strip())
        and n.content_desc.strip().lower() not in {"help", "view order history statements"}
    ]
    bodies.sort(key=lambda n: n.bounds[1])

    results: list[OrderCardRef] = []
    for hdr in headers:
        hy2 = hdr.bounds[3]
        body = next(
            (b for b in bodies if hy2 - 10 <= b.bounds[1] <= hy2 + 30),
            None,
        )
        if body is None:
            continue
        # Skip cards whose body is severely clipped at the bottom edge (< 60px tall);
        # the next scroll frame will capture them completely.
        if (body.bounds[3] - body.bounds[1]) < 60:
            continue

        status_label = " ".join(hdr.content_desc.split())
        m = ORDER_STATUS_RE.match(status_label)
        date_label = m.group(2).strip() if (m and m.group(2)) else None
        items = _parse_items_from_body(body, app_nodes)
        if not items:
            continue

        results.append(
            OrderCardRef(
                order=PharmacyOrder(
                    category=category,
                    status_label=status_label,
                    date_label=date_label,
                    items=items,
                ),
                header_node=hdr,
                body_node=body,
            )
        )

    return results


def parse_order_detail(nodes: Sequence[UiNode], base: PharmacyOrder) -> PharmacyOrder:
    """Parse tracking timeline, carrier, and tracking ID from an opened order detail screen."""
    vp_top, vp_bottom = webview_viewport_bounds(nodes)
    app_nodes = [
        n
        for n in _app_nodes(nodes)
        if n.short_class == "TextView"
        and n.text.strip()
        and n.bounds[1] >= vp_top
        and n.bounds[3] <= vp_bottom + 4
    ]
    app_nodes.sort(key=lambda n: (n.bounds[1], n.bounds[0]))

    carrier: str | None = base.carrier
    tracking_id: str | None = base.tracking_id
    status_detail: str | None = base.status_detail
    events: list[OrderTrackingEvent] = []

    for n in app_nodes:
        txt = n.text.strip()
        low = txt.lower()
        if low.startswith("carrier:"):
            carrier = txt.split(":", 1)[1].strip()
        elif low.startswith("tracking id:"):
            tracking_id = txt.split(":", 1)[1].strip()
        elif "your package" in low or "estimated delivery" in low or "your order " in low:
            status_detail = txt
        elif low in TRACKING_STAGES:
            # Find timestamp on the same row to the right
            ny = n.center[1]
            ts_node = next(
                (
                    c
                    for c in app_nodes
                    if c is not n
                    and abs(c.center[1] - ny) <= 25
                    and c.bounds[0] >= n.bounds[2] - 10
                ),
                None,
            )
            events.append(
                OrderTrackingEvent(
                    stage=txt,
                    timestamp=ts_node.text.strip() if ts_node else None,
                )
            )

    return base.model_copy(
        update={
            "carrier": carrier,
            "tracking_id": tracking_id,
            "status_detail": status_detail,
            "tracking_events": events or base.tracking_events,
            "details_loaded": True,
        }
    )


def _merge_page_orders(
    collected: list[PharmacyOrder],
    collected_sigs: list[tuple[str, tuple[tuple[str, str | None, str | None], ...]]],
    page_refs: list[OrderCardRef],
) -> int:
    """Append newly visible orders while deduplicating overlap from the previous scroll viewport."""
    page_sigs = [r.signature for r in page_refs]
    # Find the longest suffix of collected_sigs that matches a prefix of page_sigs.
    overlap = 0
    max_k = min(len(collected_sigs), len(page_sigs))
    for k in range(max_k, 0, -1):
        if collected_sigs[-k:] == page_sigs[:k]:
            overlap = k
            break

    added = 0
    for ref, sig in zip(page_refs[overlap:], page_sigs[overlap:]):
        collected.append(ref.order)
        collected_sigs.append(sig)
        added += 1
    return added


def _collect_tab_orders(
    device: AndroidDevice,
    category: Literal["upcoming", "past"],
    *,
    limit: int,
    include_details: bool,
    cfg: AppConfig,
) -> list[PharmacyOrder]:
    """Switch to Upcoming or Past sub-tab on Orders and scroll/paginate to collect orders."""
    nodes = scroll_to_top(device, max_swipes=3)
    tab_label = "Upcoming" if category == "upcoming" else "Past"
    tab_btn = find_by_label(nodes, (tab_label,), clickable_only=True, exact=True)
    if tab_btn is not None:
        logger.info("Selecting Orders '%s' tab", tab_label)
        device.tap_node(tab_btn, pause=2.0)

    _, nodes = dump_nodes_ready(device, timeout=8.0)

    # Check empty state immediately (e.g. 'No upcoming orders' or 'No past orders')
    labels_low = " ".join(n.text.strip().lower() for n in _app_nodes(nodes) if n.text.strip())
    if f"no {category} orders" in labels_low:
        return []

    collected: list[PharmacyOrder] = []
    collected_sigs: list[tuple[str, tuple[tuple[str, str | None, str | None], ...]]] = []
    prev_fp = ""
    stagnant_scrolls = 0

    for _ in range(25):
        page_refs = parse_order_cards(nodes, category)
        _merge_page_orders(collected, collected_sigs, page_refs)
        if len(collected) >= limit:
            collected = collected[:limit]
            break

        # If a 'See more' pagination button is visible, tap it to load more past orders.
        see_more = find_by_label(nodes, ("see more",), clickable_only=True, exact=True)
        if see_more is not None:
            logger.info("Tapping 'See more' to load additional %s orders", category)
            device.tap_node(see_more, pause=2.2)
            _, nodes = dump_nodes_ready(device, timeout=8.0)
            stagnant_scrolls = 0
            continue

        fp = page_fingerprint(nodes)
        if fp == prev_fp and prev_fp:
            stagnant_scrolls += 1
            if stagnant_scrolls >= 1:
                break
        else:
            stagnant_scrolls = 0
        prev_fp = fp

        scroll_down(device, fraction=0.58)
        _, nodes = dump_nodes_ready(device, timeout=6.0)

    if include_details and collected:
        collected = _enrich_orders_with_details(device, category, collected, cfg)

    return collected


def _enrich_orders_with_details(
    device: AndroidDevice,
    category: Literal["upcoming", "past"],
    orders: list[PharmacyOrder],
    cfg: AppConfig,
) -> list[PharmacyOrder]:
    """Open each order card (up to len(orders)) to capture carrier, tracking ID, and timeline."""
    enriched: list[PharmacyOrder] = []
    target_sigs = [
        (
            o.status_label.strip().lower(),
            tuple((i.medication_name.strip().lower(), i.strength, i.days_supply) for i in o.items),
        )
        for o in orders
    ]

    for order, target_sig in zip(orders, target_sigs):
        # Ensure we are on the right Orders sub-tab and locate the order card.
        nodes = scroll_to_top(device, max_swipes=3)
        tab_label = "Upcoming" if category == "upcoming" else "Past"
        tab_btn = find_by_label(nodes, (tab_label,), clickable_only=True, exact=True)
        if tab_btn is not None:
            device.tap_node(tab_btn, pause=1.8)
            _, nodes = dump_nodes_ready(device, timeout=6.0)

        card_ref: OrderCardRef | None = None
        prev_fp = ""
        for _ in range(15):
            vp_top, vp_bottom = webview_viewport_bounds(nodes)
            for ref in parse_order_cards(nodes, category):
                if ref.signature == target_sig and vp_top + 15 <= ref.header_node.bounds[1] <= vp_bottom - 40:
                    card_ref = ref
                    break
            if card_ref is not None:
                break
            see_more = find_by_label(nodes, ("see more",), clickable_only=True, exact=True)
            if see_more is not None:
                device.tap_node(see_more, pause=2.0)
                _, nodes = dump_nodes_ready(device, timeout=6.0)
                continue
            fp = page_fingerprint(nodes)
            if fp == prev_fp and prev_fp:
                break
            prev_fp = fp
            scroll_down(device, fraction=0.55)
            _, nodes = dump_nodes_ready(device, timeout=6.0)

        if card_ref is None:
            enriched.append(order)
            continue

        device.tap_node(card_ref.header_node, pause=2.2)
        screen, detail_nodes = wait_for_screens(
            device,
            {"pharmacy_order_detail"},
            timeout=cfg.ui_timeout_seconds,
        )
        if screen == "pharmacy_order_detail":
            enriched.append(parse_order_detail(detail_nodes, order))
            # Return back to Orders
            orders_crumb = find_by_label(detail_nodes, ("orders",), clickable_only=True, exact=True)
            back_btn = find_store_back_button(detail_nodes)
            if orders_crumb is not None and orders_crumb.bounds[1] < webview_viewport_bounds(detail_nodes)[0] + 180:
                device.tap_node(orders_crumb, pause=1.8)
            elif back_btn is not None:
                device.tap_node(back_btn, pause=1.8)
            else:
                device.press_back(pause=1.8)
            wait_for_screens(device, {"pharmacy_orders"}, timeout=10.0)
        else:
            enriched.append(order)

    return enriched


def get_orders_flow(
    device: AndroidDevice,
    *,
    order_filter: Literal["all", "upcoming", "past"] = "all",
    limit: int = 20,
    include_details: bool = False,
    config: AppConfig | None = None,
) -> OrdersResult:
    """View upcoming and/or past Amazon Pharmacy orders."""
    cfg = config or device.config
    try:
        _, nodes, signed_in = navigate_to_pharmacy_tab(
            device,
            tab_name="Orders",
            target_screens={"pharmacy_orders"},
            cfg=cfg,
        )
    except DeviceLockedError as exc:
        return OrdersResult(status="device_locked", message=str(exc), filter=order_filter)
    except SessionRequiredError as exc:
        return OrdersResult(status="not_logged_in", message=str(exc), filter=order_filter)
    except Exception as exc:
        return OrdersResult(status="error", message=str(exc), filter=order_filter)

    signed_in = signed_in or extract_signed_in_user(nodes)
    upcoming: list[PharmacyOrder] = []
    past: list[PharmacyOrder] = []

    if order_filter in {"all", "upcoming"}:
        upcoming = _collect_tab_orders(
            device,
            "upcoming",
            limit=limit,
            include_details=include_details,
            cfg=cfg,
        )

    if order_filter in {"all", "past"}:
        past = _collect_tab_orders(
            device,
            "past",
            limit=limit,
            include_details=include_details,
            cfg=cfg,
        )

    summary_parts: list[str] = []
    if order_filter in {"all", "upcoming"}:
        summary_parts.append(f"{len(upcoming)} upcoming order(s)")
    if order_filter in {"all", "past"}:
        summary_parts.append(f"{len(past)} past order(s)")

    return OrdersResult(
        status="ok",
        message=f"Retrieved {' and '.join(summary_parts)}.",
        filter=order_filter,
        signed_in_user=signed_in,
        upcoming_orders=upcoming,
        past_orders=past,
    )
