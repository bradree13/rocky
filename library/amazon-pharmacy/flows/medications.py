"""Active medications discovery and per-medication detail extraction for Amazon Pharmacy."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass

from ..config import AppConfig
from rocky_core.device import AndroidDevice, UiNode
from ..models import ActiveMedication, ActiveMedicationsResult
from ..selectors import (
    AMAZON_PACKAGE,
    RID_BOTTOM_SHEET_LINK,
    RID_EXTENDED_SUPPLY_PRICE,
    RID_GENERIC_LINK,
    RID_INSURANCE_PRICE,
    RID_PRESCRIPTION_BADGE,
    RID_RETAIL_PRICE,
    RID_UPSELL_URL,
    detect_screen,
    extract_signed_in_user,
    find_by_short_id,
    find_pharmacy_bottom_tab,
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

logger = logging.getLogger("amazon-pharmacy.medications")

FILLS_RE = re.compile(r"(\d+)\s+fills?\s+remaining", re.IGNORECASE)
RX_NUMBER_RE = re.compile(r"rx\s*#?\s*:?\s*([A-Za-z0-9-]+)", re.IGNORECASE)
ACTIVE_UNTIL_RE = re.compile(r"active\s+until\s+(.+)", re.IGNORECASE)
NEXT_DELIVERY_RE = re.compile(
    r"next\s+automatic\s+refill\s+delivery\s+(.+)",
    re.IGNORECASE,
)
DISCOUNT_PRICE_RE = re.compile(r"buy\s+with\s+discount\s+program:\s*(\$[\d.,]+)", re.IGNORECASE)
PHONE_RE = re.compile(r"\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}")
PRICE_RE = re.compile(r"\$?\d*\.?\d{2}")

INACTIVE_SECTION_HEADERS = (
    "inactive medications",
    "past medications",
    "expired medications",
    "archived medications",
)


@dataclass(frozen=True)
class MedicationCardRef:
    summary: ActiveMedication
    card_node: UiNode
    title_node: UiNode

    @property
    def key(self) -> tuple[str, str, str]:
        return (
            self.summary.name.strip().lower(),
            (self.summary.strength or "").strip().lower(),
            (self.summary.dosage_form or "").strip().lower(),
        )


def _split_med_spec(spec_text: str) -> tuple[str | None, str | None, str | None]:
    """Parse 'Tablet · 40 mg · 30-day supply' -> (form, strength, days_supply)."""
    parts = [p.strip() for p in re.split(r"\s*[·•]\s*", spec_text) if p.strip()]
    if len(parts) >= 3:
        return parts[0], parts[1], " · ".join(parts[2:])
    if len(parts) == 2:
        return parts[0], parts[1], None
    if len(parts) == 1:
        return parts[0], None, None
    return None, None, None


def _normalize_price(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip()
    if not s:
        return None
    if s.startswith("."):
        return f"$0{s}"
    if not s.startswith("$") and PRICE_RE.fullmatch(s):
        return f"${s}"
    return s


def _app_nodes(nodes: Sequence[UiNode]) -> list[UiNode]:
    return [n for n in nodes if n.package == AMAZON_PACKAGE]


def parse_active_medication_cards(nodes: Sequence[UiNode]) -> list[MedicationCardRef]:
    """Parse visible Active Medication cards from the Amazon Pharmacy Home dashboard."""
    app_nodes = _app_nodes(nodes)

    # Determine vertical bounds of the Active medications section if headers are visible.
    active_header_y: int | None = None
    inactive_header_y: int | None = None
    for n in app_nodes:
        if n.short_class != "TextView" or not n.text.strip():
            continue
        low = n.text.strip().lower()
        if low == "active medications":
            active_header_y = n.bounds[1]
        elif any(h in low for h in INACTIVE_SECTION_HEADERS):
            if inactive_header_y is None or n.bounds[1] < inactive_header_y:
                inactive_header_y = n.bounds[1]

    vp_top, vp_bottom = webview_viewport_bounds(nodes)
    screen_w = screen_width_estimate(nodes)
    min_card_w = max(360, int(screen_w * 0.45))

    # Identify card containers: clickable Views containing a medication Image and menu button (or spec line).
    card_views = [
        n
        for n in app_nodes
        if n.clickable
        and n.short_class == "View"
        and n.content_desc.strip()
        and (n.bounds[2] - n.bounds[0]) >= min_card_w
        and (n.bounds[3] - n.bounds[1]) >= 100
        and n.bounds[1] >= vp_top
        and n.bounds[3] <= vp_bottom + 8
    ]
    card_views.sort(key=lambda n: n.bounds[1])

    results: list[MedicationCardRef] = []
    for card in card_views:
        cx1, cy1, cx2, cy2 = card.bounds
        if active_header_y is not None and cy2 < active_header_y:
            continue
        if inactive_header_y is not None and cy1 >= inactive_header_y:
            continue

        children = [
            n
            for n in app_nodes
            if n is not card
            and cx1 - 4 <= n.bounds[0]
            and n.bounds[2] <= cx2 + 4
            and cy1 - 4 <= n.bounds[1]
            and n.bounds[3] <= cy2 + 4
        ]

        # Must look like a medication card: has an Image or pui-bottom-sheet-link or '·' spec line.
        has_med_marker = any(
            c.short_class == "Image"
            or c.short_id == RID_BOTTOM_SHEET_LINK
            or "·" in c.text
            for c in children
        )
        if not has_med_marker:
            continue

        text_nodes = [
            c
            for c in children
            if c.short_class == "TextView" and c.text.strip()
        ]
        text_nodes.sort(key=lambda n: (n.bounds[1], n.bounds[0]))
        if not text_nodes:
            continue

        # Medication title is the topmost TextView in the card (left of the overflow menu button).
        title_node = next(
            (
                t
                for t in text_nodes
                if t.text.strip().lower() not in {"edit", "fill remaining", "fills remaining"}
                and not t.text.strip().isdigit()
            ),
            text_nodes[0],
        )
        med_name = title_node.text.strip()
        if not med_name or med_name.lower() in {"noticing changes to your costs?", "prime savings"}:
            continue

        dosage_form: str | None = None
        strength: str | None = None
        days_supply: str | None = None
        next_delivery: str | None = None
        automatic_refill: bool | None = None
        fills_remaining: int | None = None
        fills_status: str | None = None
        cash_price: str | None = None

        for t in text_nodes:
            txt = t.text.strip()
            low = txt.lower()
            if "·" in txt and dosage_form is None:
                dosage_form, strength, days_supply = _split_med_spec(txt)
            elif low.startswith("next automatic refill delivery"):
                m = NEXT_DELIVERY_RE.search(txt)
                if m:
                    next_delivery = m.group(1).strip()
            elif "automatic refill:" in low:
                automatic_refill = "on" in low.split("automatic refill:", 1)[1]

        # Also inspect buttons and combined card description for discount price / fills remaining.
        desc = " ".join(card.content_desc.split())
        m_fills = FILLS_RE.search(desc)
        if m_fills:
            fills_remaining = int(m_fills.group(1))
            fills_status = m_fills.group(0)
        m_price = DISCOUNT_PRICE_RE.search(desc)
        if m_price:
            cash_price = m_price.group(1)

        summary = ActiveMedication(
            name=med_name,
            dosage_form=dosage_form,
            strength=strength,
            days_supply=days_supply,
            next_delivery=next_delivery,
            automatic_refill=automatic_refill,
            fills_remaining=fills_remaining,
            fills_status=fills_status,
            cash_price=cash_price,
            card_summary=desc,
            details_loaded=False,
        )
        results.append(MedicationCardRef(summary=summary, card_node=card, title_node=title_node))

    return results


def parse_medication_detail(
    nodes: Sequence[UiNode],
    base: ActiveMedication,
) -> ActiveMedication:
    """Parse detailed prescription metadata from an opened Amazon Pharmacy medication page."""
    vp_top, vp_bottom = webview_viewport_bounds(nodes)
    screen_w = screen_width_estimate(nodes)
    app_nodes = [
        n
        for n in _app_nodes(nodes)
        if n.bounds[1] >= vp_top and n.bounds[3] <= vp_bottom + 4
    ]
    text_views = [n for n in app_nodes if n.short_class in {"TextView", "View"} and n.text.strip()]
    text_views.sort(key=lambda n: (n.bounds[1], n.bounds[0]))

    updates: dict[str, object] = {"details_loaded": True}

    # 1. Main title (middle column, near top of detail page, e.g. 'Atorvastatin, 40 MG Tablet')
    min_title_x = int(screen_w * 0.25)
    max_title_y = vp_top + 220
    for n in text_views:
        if n.short_class != "TextView":
            continue
        if n.bounds[0] >= min_title_x and n.bounds[1] <= max_title_y and base.name.lower() in n.text.lower():
            updates["full_title"] = n.text.strip()
            break

    # 2. Generic for
    generic_node = find_by_short_id(nodes, RID_GENERIC_LINK)
    if generic_node is not None and generic_node.label:
        updates["generic_for"] = generic_node.label

    # 3. Badges
    if find_by_short_id(nodes, RID_PRESCRIPTION_BADGE) is not None:
        updates["prescription_required"] = True
    if find_by_short_id(nodes, RID_UPSELL_URL) is not None:
        updates["included_with_rx_pass"] = True
    if any("fsa or hsa eligible" in n.text.lower() for n in text_views):
        updates["fsa_hsa_eligible"] = True

    # 4. Pricing IDs (for non-auto-refill items showing Buy with / without insurance)
    ins_node = find_by_short_id(nodes, RID_INSURANCE_PRICE)
    if ins_node is not None and ins_node.text.strip():
        updates["insurance_price"] = _normalize_price(ins_node.text)

    cash_node = find_by_short_id(nodes, RID_EXTENDED_SUPPLY_PRICE)
    if cash_node is not None and cash_node.text.strip():
        updates["cash_price"] = _normalize_price(cash_node.text)

    retail_label = find_by_short_id(nodes, RID_RETAIL_PRICE)
    if retail_label is not None:
        ry = retail_label.center[1]
        for n in text_views:
            if (
                n is not retail_label
                and abs(n.center[1] - ry) <= 30
                and n.bounds[0] > retail_label.bounds[0]
                and "$" in n.text
            ):
                updates["retail_price"] = n.text.strip()
                break

    # 5. Structured fields by heading/label matching
    def _find_below_same_column(anchor: UiNode, max_dy: int = 130) -> list[UiNode]:
        ax1, ay1, ax2, ay2 = anchor.bounds
        out: list[UiNode] = []
        for cand in text_views:
            if cand is anchor:
                continue
            if cand.bounds[1] < ay1 - 5 or cand.bounds[1] > ay2 + max_dy:
                continue
            # Must overlap horizontally with the anchor's column
            if cand.bounds[2] < ax1 - 40 or cand.bounds[0] > ax2 + 260:
                continue
            if cand.bounds[1] >= ay2 - 12:
                out.append(cand)
        out.sort(key=lambda n: (n.bounds[1], n.bounds[0]))
        return out

    for n in text_views:
        txt = n.text.strip()
        low = txt.lower()

        if "·" in txt and int(screen_w * 0.25) <= n.bounds[0] <= int(screen_w * 0.72) and "prescription_supply" not in updates:
            updates["prescription_supply"] = txt
            form, strength, supply = _split_med_spec(txt)
            if form and not base.dosage_form:
                updates["dosage_form"] = form
            if strength and not base.strength:
                updates["strength"] = strength
            if supply and not base.days_supply:
                updates["days_supply"] = supply

        elif "fills remaining" in low or "fill remaining" in low:
            updates["fills_status"] = txt
            m_f = FILLS_RE.search(txt)
            if m_f:
                updates["fills_remaining"] = int(m_f.group(1))

        elif low.startswith("active until"):
            m_au = ACTIVE_UNTIL_RE.match(txt)
            if m_au:
                updates["active_until"] = m_au.group(1).strip()

        elif low.startswith("rx #:") or low.startswith("rx#"):
            m_rx = RX_NUMBER_RE.search(txt)
            if m_rx:
                updates["rx_number"] = m_rx.group(1).strip()

        elif low == "supply":
            below = _find_below_same_column(n, max_dy=80)
            if below:
                updates["supply_details"] = below[0].text.strip()

        elif low == "directions":
            below = _find_below_same_column(n, max_dy=90)
            if below and below[0].text.strip().lower() != "prescriber":
                updates["directions"] = below[0].text.strip()

        elif low == "prescriber":
            below = _find_below_same_column(n, max_dy=120)
            for b in below:
                btxt = b.text.strip()
                blow = btxt.lower()
                if blow in {"about this medication", "directions"}:
                    break
                if PHONE_RE.search(btxt):
                    updates.setdefault("prescriber_phone", btxt)
                elif "prescriber_name" not in updates:
                    updates["prescriber_name"] = btxt

        elif low == "about this medication":
            below = _find_below_same_column(n, max_dy=120)
            for b in below:
                btxt = b.text.strip()
                if len(btxt) >= 30 and btxt.lower() != "read more":
                    updates["about_medication"] = btxt
                    break

        elif low == "automatic refill:":
            # Value ('On' / 'Off') is typically to the right on the same row.
            ny = n.center[1]
            for cand in text_views:
                if cand is n:
                    continue
                if abs(cand.center[1] - ny) <= 40 and cand.bounds[0] >= n.bounds[2] - 10:
                    val = cand.text.strip().lower()
                    if val in {"on", "off"}:
                        updates["automatic_refill"] = val == "on"
                        break

        elif low == "next delivery":
            below = _find_below_same_column(n, max_dy=80)
            parts: list[str] = []
            for b in below:
                btxt = b.text.strip()
                blow = btxt.lower()
                if blow in {"payment preference", "turn off automatic refill", "edit"}:
                    break
                if blow == "learn more":
                    continue
                parts.append(btxt)
            # Deduplicate substrings (e.g. 'By' + 'Sunday, Jan 3.')
            cleaned = " ".join(parts).strip()
            if cleaned:
                cleaned = re.sub(r"^By\s+", "", cleaned, flags=re.IGNORECASE).rstrip(".")
                updates["next_delivery"] = cleaned

        elif low == "payment preference":
            below = _find_below_same_column(n, max_dy=80)
            for b in below:
                btxt = b.text.strip()
                if btxt.lower() not in {"edit", "turn off automatic refill"}:
                    updates["payment_preference"] = btxt
                    break

        elif low.startswith("free delivery") and "estimated_delivery" not in updates:
            updates["estimated_delivery"] = txt

    return base.model_copy(update=updates)


def _needs_detail_scroll(med: ActiveMedication) -> bool:
    """Return True if lower-fold prescription details (Prescriber / Directions / About) are missing."""
    return not (med.directions and med.prescriber_name and med.about_medication)


def _detail_matches_medication(nodes: Sequence[UiNode], med_name: str) -> bool:
    """Return True when the opened medication detail screen matches the expected medication name."""
    needle = med_name.strip().lower()
    if not needle:
        return True
    vp_top, vp_bottom = webview_viewport_bounds(nodes)
    for n in _app_nodes(nodes):
        if n.bounds[1] < vp_top or n.bounds[3] > vp_bottom + 4:
            continue
        if n.short_class in {"TextView", "Image", "View"}:
            lbl = (n.text or n.content_desc).strip().lower()
            if lbl and needle in lbl:
                return True
    return False


def _merge_medication(primary: ActiveMedication, extra: ActiveMedication) -> ActiveMedication:
    data = primary.model_dump()
    for field_name, value in extra.model_dump().items():
        if value is not None and data.get(field_name) is None:
            data[field_name] = value
    data["details_loaded"] = primary.details_loaded or extra.details_loaded
    return ActiveMedication(**data)


def _discover_all_active_cards(device: AndroidDevice) -> list[ActiveMedication]:
    """Scroll from top to bottom of the Pharmacy Home screen collecting all Active medications."""
    nodes = scroll_to_top(device, max_swipes=4)
    pkg, _ = device.current_app()
    screen = detect_screen(nodes, pkg)
    if screen in {"pharmacy_landing_signed_out", "pharmacy_user_select", "pharmacy_otp_entry"}:
        raise SessionRequiredError(
            f"Amazon Pharmacy session is not signed in (screen={screen}). Call login() first."
        )
    seen_keys: set[tuple[str, str, str]] = set()
    ordered: list[ActiveMedication] = []

    prev_fp = ""
    for _ in range(10):
        for ref in parse_active_medication_cards(nodes):
            if ref.key not in seen_keys:
                seen_keys.add(ref.key)
                ordered.append(ref.summary)

        # Stop once we reach the footer or an inactive medications section.
        labels_low = {n.text.strip().lower() for n in _app_nodes(nodes) if n.text.strip()}
        if "don't see your prescription?" in labels_low or any(
            h in labels_low for h in INACTIVE_SECTION_HEADERS
        ):
            break

        fp = page_fingerprint(nodes)
        if fp == prev_fp and prev_fp:
            break
        prev_fp = fp

        scroll_down(device, fraction=0.52)
        _, nodes = dump_nodes_ready(device, timeout=6.0)

    return ordered


def _find_tappable_card_for(
    device: AndroidDevice,
    target_key: tuple[str, str, str],
) -> MedicationCardRef | None:
    """Locate a medication's visible, safely tappable title node on Pharmacy Home (scrolling if needed)."""

    def _pick_visible(nodes: Sequence[UiNode]) -> MedicationCardRef | None:
        vp_top, vp_bottom = webview_viewport_bounds(nodes)
        for ref in parse_active_medication_cards(nodes):
            if ref.key != target_key:
                continue
            ty1, ty2 = ref.title_node.bounds[1], ref.title_node.bounds[3]
            if vp_top + 15 <= ty1 and ty2 <= vp_bottom - 20:
                return ref
        return None

    _, nodes = dump_nodes_ready(device, timeout=6.0)
    match = _pick_visible(nodes)
    if match is not None:
        return match

    nodes = scroll_to_top(device, max_swipes=4)
    prev_fp = ""
    for _ in range(10):
        match = _pick_visible(nodes)
        if match is not None:
            return match
        fp = page_fingerprint(nodes)
        if fp == prev_fp and prev_fp:
            break
        prev_fp = fp
        scroll_down(device, fraction=0.48)
        _, nodes = dump_nodes_ready(device, timeout=6.0)

    return None


def _return_to_pharmacy_home(device: AndroidDevice, cfg: AppConfig) -> list[UiNode]:
    """Return from a medication detail page back to the Pharmacy Home medications list."""
    _, nodes = dump_nodes_ready(device, timeout=5.0)
    back_btn = find_store_back_button(nodes)
    if back_btn is not None:
        device.tap_node(back_btn, pause=1.8)
    else:
        device.press_back(pause=1.8)

    screen, nodes = wait_for_screens(
        device,
        {"pharmacy_authenticated_home"},
        timeout=8.0,
    )
    if screen != "pharmacy_authenticated_home":
        home_tab = find_pharmacy_bottom_tab(nodes, "Home")
        if home_tab is not None:
            device.tap_node(home_tab, pause=2.0)
            _, nodes = wait_for_screens(
                device,
                {"pharmacy_authenticated_home"},
                timeout=cfg.ui_timeout_seconds,
            )
    return nodes


def get_active_medications_flow(
    device: AndroidDevice,
    *,
    include_details: bool = True,
    medication_name: str | None = None,
    config: AppConfig | None = None,
) -> ActiveMedicationsResult:
    """Read all active medications from Amazon Pharmacy, clicking into each to retrieve details."""
    cfg = config or device.config
    try:
        _, nodes, signed_in = navigate_to_pharmacy_tab(
            device,
            tab_name="Home",
            target_screens={"pharmacy_authenticated_home"},
            cfg=cfg,
        )
    except DeviceLockedError as exc:
        return ActiveMedicationsResult(status="device_locked", message=str(exc))
    except SessionRequiredError as exc:
        return ActiveMedicationsResult(status="not_logged_in", message=str(exc))
    except Exception as exc:
        return ActiveMedicationsResult(status="error", message=str(exc))

    signed_in = signed_in or extract_signed_in_user(nodes)
    try:
        discovered = _discover_all_active_cards(device)
    except SessionRequiredError as exc:
        return ActiveMedicationsResult(status="not_logged_in", message=str(exc))

    if medication_name:
        needle = medication_name.strip().lower()
        discovered = [m for m in discovered if needle in m.name.lower()]

    if not discovered:
        return ActiveMedicationsResult(
            status="ok",
            message=(
                f"No active medications matched '{medication_name}'."
                if medication_name
                else "No active medications found on Amazon Pharmacy Home."
            ),
            signed_in_user=signed_in,
            medications=[],
        )

    if not include_details:
        return ActiveMedicationsResult(
            status="ok",
            message=f"Found {len(discovered)} active medication(s) (summary only).",
            signed_in_user=signed_in,
            medications=discovered,
        )

    detailed_meds: list[ActiveMedication] = []
    for summary in discovered:
        target_key = (
            summary.name.strip().lower(),
            (summary.strength or "").strip().lower(),
            (summary.dosage_form or "").strip().lower(),
        )
        card_ref = _find_tappable_card_for(device, target_key)
        if card_ref is None:
            logger.warning("Could not relocate card for %s; keeping summary", summary.name)
            detailed_meds.append(summary)
            continue

        opened_med: ActiveMedication | None = None
        for attempt in range(2):
            if attempt > 0:
                card_ref = _find_tappable_card_for(device, target_key)
                if card_ref is None:
                    break
            logger.info(
                "Opening detail page for active medication '%s' (attempt %d)",
                summary.name,
                attempt + 1,
            )
            device.tap_node(card_ref.title_node, pause=2.4)
            screen, detail_nodes = wait_for_screens(
                device,
                {"pharmacy_medication_detail"},
                timeout=cfg.ui_timeout_seconds,
            )

            if screen == "pharmacy_medication_detail":
                if not _detail_matches_medication(detail_nodes, summary.name):
                    logger.warning(
                        "Opened medication detail page did not match '%s' (attempt %d); returning to Home to retry",
                        summary.name,
                        attempt + 1,
                    )
                    _return_to_pharmacy_home(device, cfg)
                    continue
                med = parse_medication_detail(detail_nodes, summary)
                if _needs_detail_scroll(med):
                    scroll_down(device, fraction=0.38)
                    _, extra_nodes = dump_nodes_ready(device, timeout=6.0)
                    med = _merge_medication(med, parse_medication_detail(extra_nodes, summary))
                opened_med = med
                _return_to_pharmacy_home(device, cfg)
                break
            else:
                logger.warning(
                    "Expected medication detail screen for '%s', got '%s'", summary.name, screen
                )
                if screen != "pharmacy_authenticated_home":
                    _return_to_pharmacy_home(device, cfg)

        detailed_meds.append(opened_med if opened_med is not None else summary)

    loaded_count = sum(1 for m in detailed_meds if m.details_loaded)
    return ActiveMedicationsResult(
        status="ok",
        message=(
            f"Retrieved {len(detailed_meds)} active medication(s) "
            f"({loaded_count} with full prescription details)."
        ),
        signed_in_user=signed_in,
        medications=detailed_meds,
    )
