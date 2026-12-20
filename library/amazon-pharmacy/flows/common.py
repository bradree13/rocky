"""Shared Pharmacy navigation, WebView Accessibility wake, and scrolling helpers."""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence

from ..config import AppConfig
from rocky_core.device import AndroidDevice, UiNode
from ..selectors import (
    AMAZON_PACKAGE,
    detect_screen,
    extract_signed_in_user,
    find_amazon_home_tab,
    find_pharmacy_bottom_tab,
    find_pharmacy_subnav_button,
    has_webview_content,
    is_in_pharmacy_chrome,
    webview_viewport_bounds,
)

logger = logging.getLogger("amazon-pharmacy.common")

AUTHENTICATED_PHARMACY_SCREENS = {
    "pharmacy_authenticated_home",
    "pharmacy_medication_detail",
    "pharmacy_orders",
    "pharmacy_order_detail",
}

SIGNED_OUT_SCREENS = {
    "pharmacy_landing_signed_out",
    "pharmacy_user_select",
    "pharmacy_otp_entry",
}


from rocky_core.navigation import DeviceLockedError, SessionRequiredError


def dump_nodes_ready(
    device: AndroidDevice,
    *,
    timeout: float = 10.0,
    poll: float = 0.7,
) -> tuple[str, list[UiNode]]:
    """Dump nodes, nudging the Chromium WebView if Accessibility stays lazily collapsed."""
    deadline = time.monotonic() + timeout
    nudges = 0
    while True:
        pkg, _ = device.current_app()
        nodes = device.dump_nodes()
        screen = detect_screen(nodes, pkg)
        if screen != "pharmacy_loading":
            return screen, nodes
        if time.monotonic() >= deadline:
            return screen, nodes
        if is_in_pharmacy_chrome(nodes) and not has_webview_content(nodes) and nudges < 4:
            device.nudge_webview()
            nudges += 1
            continue
        time.sleep(poll)


def wait_for_screens(
    device: AndroidDevice,
    targets: set[str],
    *,
    timeout: float = 20.0,
    poll: float = 0.8,
) -> tuple[str, list[UiNode]]:
    """Wait until detect_screen matches one of targets, waking Chromium WebView if needed."""
    deadline = time.monotonic() + timeout
    last_screen = "unknown"
    last_nodes: list[UiNode] = []
    loading_polls = 0
    while True:
        pkg, _ = device.current_app()
        nodes = device.dump_nodes()
        screen = detect_screen(nodes, pkg)
        last_screen, last_nodes = screen, nodes
        if screen in targets:
            return screen, nodes
        if time.monotonic() >= deadline:
            return last_screen, last_nodes
        if screen == "pharmacy_loading":
            loading_polls += 1
            if loading_polls % 2 == 1:
                device.nudge_webview()
                continue
        time.sleep(poll)


def ensure_authenticated_pharmacy(
    device: AndroidDevice,
    cfg: AppConfig | None = None,
) -> tuple[str, list[UiNode]]:
    """Ensure the device is unlocked and open to an authenticated Amazon Pharmacy screen."""
    config = cfg or device.config
    device.wake_screen()
    if device.is_locked():
        raise DeviceLockedError("The Android device is locked. Please unlock it and retry.")

    pkg, _ = device.current_app()
    if pkg != config.package_name:
        logger.info("Deep-linking to Amazon Pharmacy (%s)", config.pharmacy_url)
        device.open_url(config.pharmacy_url, config.package_name, wait=2.8)

    screen, nodes = wait_for_screens(
        device,
        AUTHENTICATED_PHARMACY_SCREENS | SIGNED_OUT_SCREENS | {"amazon_main_home", "amazon_tablet_unsupported"},
        timeout=min(config.ui_timeout_seconds, 12.0),
    )

    if screen in {"amazon_main_home", "amazon_tablet_unsupported", "unknown", "external_app"}:
        logger.info("Opening Amazon Pharmacy directly via deep link (%s) from screen=%s", config.pharmacy_url, screen)
        device.open_url(config.pharmacy_url, config.package_name, wait=2.8)
        screen, nodes = wait_for_screens(
            device,
            AUTHENTICATED_PHARMACY_SCREENS | SIGNED_OUT_SCREENS | {"amazon_main_home"},
            timeout=config.ui_timeout_seconds,
        )

    if screen == "amazon_main_home":
        pharmacy_btn = find_pharmacy_subnav_button(nodes)
        if pharmacy_btn is None:
            home_tab = find_amazon_home_tab(nodes)
            if home_tab is not None:
                device.tap_node(home_tab, pause=1.5)
                screen, nodes = wait_for_screens(
                    device,
                    AUTHENTICATED_PHARMACY_SCREENS | SIGNED_OUT_SCREENS | {"amazon_main_home"},
                    timeout=10.0,
                )
                pharmacy_btn = find_pharmacy_subnav_button(nodes)
        if pharmacy_btn is not None:
            device.tap_node(pharmacy_btn, pause=2.0)
            screen, nodes = wait_for_screens(
                device,
                AUTHENTICATED_PHARMACY_SCREENS | SIGNED_OUT_SCREENS,
                timeout=config.ui_timeout_seconds,
            )

    if screen in SIGNED_OUT_SCREENS:
        raise SessionRequiredError(
            f"Amazon Pharmacy is not signed in (screen={screen}). Call login() first."
        )
    if screen not in AUTHENTICATED_PHARMACY_SCREENS:
        raise RuntimeError(
            f"Could not reach an authenticated Amazon Pharmacy screen (screen={screen})."
        )
    return screen, nodes


def navigate_to_pharmacy_tab(
    device: AndroidDevice,
    tab_name: str,
    target_screens: set[str],
    cfg: AppConfig | None = None,
) -> tuple[str, list[UiNode], str | None]:
    """Ensure authenticated Pharmacy session and open the requested bottom-nav tab (Home/Orders)."""
    config = cfg or device.config
    screen, nodes = ensure_authenticated_pharmacy(device, config)
    signed_in = extract_signed_in_user(nodes)

    if screen not in target_screens:
        tab = find_pharmacy_bottom_tab(nodes, tab_name)
        if tab is None:
            raise RuntimeError(
                f"Could not find Amazon Pharmacy '{tab_name}' bottom navigation tab."
            )
        logger.info("Navigating to Amazon Pharmacy '%s' tab", tab_name)
        device.tap_node(tab, pause=2.2)
        screen, nodes = wait_for_screens(
            device,
            target_screens | SIGNED_OUT_SCREENS,
            timeout=config.ui_timeout_seconds,
        )
        if screen in SIGNED_OUT_SCREENS:
            raise SessionRequiredError(
                f"Amazon Pharmacy session expired while opening '{tab_name}'. Call login() first."
            )
        signed_in = extract_signed_in_user(nodes) or signed_in

    return screen, nodes, signed_in


def scroll_down(device: AndroidDevice, *, fraction: float = 0.55) -> None:
    w, h = device.screen_size()
    cx = w // 2
    y_start = int(h * 0.78)
    y_end = max(int(h * (0.78 - fraction)), int(h * 0.16))
    device.swipe(cx, y_start, cx, y_end, duration=0.38)
    time.sleep(0.75)


def scroll_up(device: AndroidDevice, *, fraction: float = 0.55) -> None:
    w, h = device.screen_size()
    cx = w // 2
    y_start = int(h * 0.25)
    y_end = min(int(h * (0.25 + fraction)), int(h * 0.82))
    device.swipe(cx, y_start, cx, y_end, duration=0.38)
    time.sleep(0.75)


def scroll_to_top(device: AndroidDevice, max_swipes: int = 5) -> list[UiNode]:
    prev_fp = ""
    nodes: list[UiNode] = []
    for _ in range(max_swipes):
        _, nodes = dump_nodes_ready(device, timeout=5.0)
        fp = page_fingerprint(nodes)
        if fp == prev_fp and prev_fp:
            break
        prev_fp = fp
        scroll_up(device, fraction=0.60)
    _, nodes = dump_nodes_ready(device, timeout=5.0)
    return nodes


def page_fingerprint(nodes: Sequence[UiNode]) -> str:
    """Stable text+bounds fingerprint for detecting when a WebView stops scrolling."""
    vp_top, vp_bottom = webview_viewport_bounds(nodes)
    parts: list[str] = []
    for n in nodes:
        if n.package != AMAZON_PACKAGE:
            continue
        if n.bounds[1] < vp_top or n.bounds[3] > vp_bottom + 4:
            continue
        lbl = n.label
        if lbl:
            parts.append(f"{lbl}@{n.bounds[1]//20}")
        if len(parts) >= 24:
            break
    return "|".join(parts)
