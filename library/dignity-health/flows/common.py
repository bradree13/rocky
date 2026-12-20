"""Shared navigation, scrolling, patient-header, and date-filtering helpers."""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from datetime import date, datetime

from rocky_core.device import AndroidDevice, UiNode
from rocky_core.viewport import ViewportMetrics, filter_non_system_nodes
from ..selectors import detect_screen, find_by_label, find_by_resource_id

DATE_START_IDS = ("id_date_range_0",)
DATE_END_IDS = ("id_date_range_1",)
FILTER_SUBMIT_IDS = ("filter_button",)

PORTAL_DATE_RE = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),\s+(\d{4})\b",
    re.IGNORECASE,
)


class DeviceLockedError(RuntimeError):
    """Raised when the Android device is locked."""


class SessionRequiredError(RuntimeError):
    """Raised when the Dignity Health app is not signed in."""


def parse_user_date(value: str) -> date:
    """Parse flexible date formats (YYYY-MM-DD, MM/DD/YYYY, Mon DD, YYYY) into a date."""
    cleaned = value.strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d", "%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    # Handle single-digit month/day like 2/5/2026
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", cleaned)
    if m:
        return date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    raise ValueError(
        f"Unrecognized date format {value!r}. Use YYYY-MM-DD or MM/DD/YYYY (e.g., '2026-01-01')."
    )


def format_portal_date(d: date) -> str:
    """Format a date as MM/DD/YYYY as expected by Dignity Health filter fields."""
    return d.strftime("%m/%d/%Y")


def parse_portal_date(text: str | None) -> date | None:
    """Extract a date from portal display text like 'Feb 24, 2026 07:55 a.m. PST' or 'Aug 03, 2026'."""
    if not text:
        return None
    m = PORTAL_DATE_RE.search(text)
    if not m:
        return None
    mon = m.group(1)[:3].title()
    day = int(m.group(2))
    year = int(m.group(3))
    try:
        return datetime.strptime(f"{mon} {day:02d}, {year}", "%b %d, %Y").date()
    except ValueError:
        return None


def extract_patient_name(nodes: Sequence[UiNode]) -> str | None:
    """Extract patient name following 'Viewing health record for' if visible."""
    for idx, node in enumerate(nodes):
        if node.text.strip().lower() == "viewing health record for":
            for nxt in nodes[idx + 1 : idx + 5]:
                if nxt.text.strip():
                    return nxt.text.strip()
    return None


def wait_not_loading(device: AndroidDevice, timeout: float = 15.0) -> list[UiNode]:
    """Wait until 'Loading, please wait' disappears and return the settled nodes."""
    deadline = time.monotonic() + timeout
    nodes = device.dump_nodes()
    while time.monotonic() < deadline:
        if not any("loading, please wait" in n.label.lower() for n in nodes):
            return nodes
        time.sleep(0.6)
        nodes = device.dump_nodes()
    return nodes


def _is_in_portal(nodes: Sequence[UiNode]) -> bool:
    return any(
        n.text.strip().lower() == "my portal."
        or n.package == "org.dignityhealth.healthelife.chw_ca.play"
        for n in nodes
    )


def scroll_to_top(device: AndroidDevice, max_swipes: int = 8) -> list[UiNode]:
    """Scroll back up until the top navigation bar ('Logo' / 'Toggle Menu') is visible."""
    nodes = device.dump_nodes()
    prev_fp: tuple[str, ...] | None = None
    for _ in range(max_swipes):
        if (
            find_by_label(nodes, ("logo",), clickable_only=True, exact=True) is not None
            or detect_screen(nodes) == "main_menu"
        ):
            return nodes
        fp = page_fingerprint(nodes)
        if fp == prev_fp:
            break
        prev_fp = fp
        device.d.swipe_ext("down", scale=0.85)
        time.sleep(0.6)
        nodes = device.dump_nodes()
    return nodes


def ensure_main_menu(device: AndroidDevice, timeout: float = 20.0) -> list[UiNode]:
    """Ensure the device is unlocked, logged in, and showing the Dignity Health main menu."""
    device.wake_screen()
    if device.is_locked():
        raise DeviceLockedError("The Android tablet is locked. Please unlock it first.")

    nodes = device.dump_nodes()
    pkg, _ = device.current_app()
    screen = detect_screen(nodes, pkg)

    if screen == "main_menu":
        return nodes

    if screen in {"welcome", "login_form", "otp_entry", "otp_method_select", "otp_screen"}:
        raise SessionRequiredError(
            f"Dignity Health app is not logged in (current screen: {screen}). Call login() first."
        )

    # If scrolled down inside a portal sub-page, scroll back to the top so Logo is visible
    logo = find_by_label(nodes, ("logo",), clickable_only=True, exact=True)
    if logo is None and _is_in_portal(nodes):
        nodes = scroll_to_top(device)
        if detect_screen(nodes) == "main_menu":
            return nodes
        logo = find_by_label(nodes, ("logo",), clickable_only=True, exact=True)

    if logo is not None:
        device.tap_node(logo, pause=2.5)
    else:
        # Not in the portal at all — launch the app
        device.launch_app(device.package_name, stop_first=False)

    deadline = time.monotonic() + timeout
    last_logo_tap = time.monotonic()
    while time.monotonic() < deadline:
        nodes = device.dump_nodes()
        pkg, _ = device.current_app()
        screen = detect_screen(nodes, pkg)
        if screen == "main_menu":
            return nodes
        if screen in {"welcome", "login_form", "otp_entry", "otp_method_select", "otp_screen"}:
            raise SessionRequiredError(
                f"Dignity Health session is not active (current screen: {screen}). Call login() first."
            )
        # Only re-tap Logo if enough time has elapsed for a page transition to finish
        if time.monotonic() - last_logo_tap >= 6.0 and screen != "loading":
            logo = find_by_label(nodes, ("logo",), clickable_only=True, exact=True)
            if logo is None and _is_in_portal(nodes):
                nodes = scroll_to_top(device, max_swipes=4)
                if detect_screen(nodes) == "main_menu":
                    return nodes
                logo = find_by_label(nodes, ("logo",), clickable_only=True, exact=True)
            if logo is not None:
                device.tap_node(logo, pause=2.0)
                last_logo_tap = time.monotonic()
                continue
        time.sleep(0.8)

    raise SessionRequiredError(
        f"Could not return to Dignity Health main menu (last screen: {screen})."
    )


def navigate_to_tile(
    device: AndroidDevice,
    tile_label: str,
    expected_screen: str,
    timeout: float = 20.0,
) -> list[UiNode]:
    """Navigate from the main menu to a named portal tile and wait for it to load."""
    home_nodes = ensure_main_menu(device)
    tile = find_by_label(home_nodes, (tile_label,), clickable_only=True, exact=True)
    if tile is None:
        raise RuntimeError(f"Could not find main menu tile {tile_label!r}.")

    device.tap_node(tile, pause=2.0)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        nodes = wait_not_loading(device, timeout=6.0)
        pkg, _ = device.current_app()
        screen = detect_screen(nodes, pkg)
        if screen == expected_screen:
            return nodes
        if screen in {"welcome", "login_form", "otp_entry"}:
            raise SessionRequiredError("Session expired while navigating. Please call login() again.")
        time.sleep(0.7)

    return wait_not_loading(device, timeout=5.0)


def apply_date_range_filter(
    device: AndroidDevice,
    start_date: date | None,
    end_date: date | None,
) -> list[UiNode]:
    """Fill id_date_range_0 / id_date_range_1 and tap Submit on Results or Visit Summaries."""
    if start_date is None and end_date is None:
        return device.dump_nodes()

    nodes = device.dump_nodes()
    start_node = find_by_resource_id(nodes, DATE_START_IDS, class_contains="EditText")
    end_node = find_by_resource_id(nodes, DATE_END_IDS, class_contains="EditText")

    if start_date is not None and start_node is not None:
        _set_web_input_value(device, start_node, format_portal_date(start_date))
        nodes = device.dump_nodes()
        end_node = find_by_resource_id(nodes, DATE_END_IDS, class_contains="EditText") or end_node

    if end_date is not None and end_node is not None:
        _set_web_input_value(device, end_node, format_portal_date(end_date))

    # Dismiss soft keyboard so Submit button is unobstructed, then tap Submit
    device.press_back(pause=0.5)
    nodes = device.dump_nodes()
    submit = find_by_resource_id(nodes, FILTER_SUBMIT_IDS) or find_by_label(
        nodes, ("submit",), clickable_only=True, exact=True
    )
    if submit is not None:
        device.tap_node(submit, pause=2.0)
        return wait_not_loading(device, timeout=15.0)

    return nodes


def _set_web_input_value(device: AndroidDevice, node: UiNode, value: str) -> None:
    """Clear and enter a date string (MM/DD/YYYY) into a WebView EditText so web JS sees it."""
    device.tap_node(node, pause=0.35)
    # Single batched keyevent command is ~14x faster than individual ADB shell calls
    dels = " ".join(["KEYCODE_DEL"] * 12)
    device.shell(f"input keyevent KEYCODE_MOVE_END {dels}")
    device.shell(f"input text {value}")
    time.sleep(0.25)


def scroll_page_down(device: AndroidDevice, scale: float = 0.65, pause: float = 1.0) -> None:
    """Scroll down smoothly within the current page keeping ~35% overlap."""
    device.d.swipe_ext("up", scale=scale)
    if pause > 0:
        time.sleep(pause)


def page_fingerprint(nodes: Sequence[UiNode]) -> tuple[str, ...]:
    """Build a stable text fingerprint of the visible content area to detect scroll end."""
    return tuple(
        n.text.strip()
        for n in filter_non_system_nodes(nodes)
        if n.text.strip() and n.bounds[1] >= ViewportMetrics.from_nodes(nodes).top_y
    )
