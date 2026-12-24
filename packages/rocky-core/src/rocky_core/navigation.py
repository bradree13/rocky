"""Shared navigation, settling, scrolling, fingerprinting, and disclosure helpers."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence

from .device import AndroidDevice, UiNode
from .selectors import find_by_label
from .viewport import ViewportMetrics, app_nodes

logger = logging.getLogger("rocky.navigation")


class DeviceLockedError(RuntimeError):
    """Raised when the connected Android device is locked."""


class SessionRequiredError(RuntimeError):
    """Raised when the app is not in an authenticated session."""


LOADING_ID_HINTS = ("shimmer", "progress_bar", "progressbar", "spinner", "loading")
LOADING_TEXT_HINTS = ("loading", "stay tuned", "please wait")


def is_loading_screen(
    nodes: Sequence[UiNode],
    package_name: str | None = None,
) -> bool:
    """Return True when the foreground app is displaying a loading shimmer, spinner, or placeholder."""
    anodes = app_nodes(nodes, package_name) if package_name else list(nodes)
    if not anodes:
        return True
    for n in anodes:
        sid = (n.short_id or "").lower()
        if sid and any(h in sid for h in LOADING_ID_HINTS):
            return True
        if n.short_class == "ProgressBar":
            return True
        lbl = (n.label or "").strip().lower()
        if lbl and len(lbl) < 40 and any(h in lbl for h in LOADING_TEXT_HINTS):
            return True
    return False


def wait_settled(
    device: AndroidDevice,
    *,
    package_name: str | None = None,
    timeout: float = 10.0,
    poll: float = 0.5,
    ready_check: Callable[[Sequence[UiNode]], bool] | None = None,
) -> list[UiNode]:
    """Wait until non-system app nodes appear and loading indicators/shimmers clear."""
    pkg = package_name or device.package_name
    deadline = time.monotonic() + timeout
    nodes = device.dump_nodes()
    while time.monotonic() < deadline:
        anodes = app_nodes(nodes, pkg)
        has_content = any(n.label for n in anodes)
        loading = is_loading_screen(nodes, pkg)
        ready = True if ready_check is None else bool(ready_check(nodes))
        if has_content and not loading and ready:
            return nodes
        time.sleep(poll)
        nodes = device.dump_nodes()
    return nodes


def wait_for_screens(
    device: AndroidDevice,
    *,
    detect_screen: Callable[[Sequence[UiNode], str | None], str],
    targets: set[str],
    timeout: float = 20.0,
    poll: float = 0.8,
    dismiss_autofill: bool = True,
    nudge_webview_on: set[str] | None = None,
) -> tuple[str, list[UiNode]]:
    """Poll UI hierarchy until detect_screen matches one of targets or timeout expires."""
    deadline = time.monotonic() + timeout
    last_screen = "unknown"
    last_nodes: list[UiNode] = []
    nudged = False
    while True:
        if dismiss_autofill:
            device.dismiss_autofill_dialog()
        pkg, _ = device.current_app()
        nodes = device.dump_nodes()
        screen = detect_screen(nodes, pkg)
        if nudge_webview_on and screen in nudge_webview_on and not nudged:
            device.nudge_webview()
            nudged = True
            nodes = device.dump_nodes()
            screen = detect_screen(nodes, pkg)
        last_screen, last_nodes = screen, nodes
        if screen in targets:
            return screen, nodes
        if time.monotonic() >= deadline:
            return last_screen, last_nodes
        time.sleep(poll)


def scroll_down(
    device: AndroidDevice,
    *,
    fraction: float = 0.55,
    pause: float = 0.75,
) -> None:
    """Form-factor-safe downward scroll using proportional screen height."""
    w, h = device.screen_size()
    cx = w // 2
    y_start = int(h * 0.78)
    y_end = max(int(h * (0.78 - fraction)), int(h * 0.16))
    device.swipe(cx, y_start, cx, y_end, duration=0.38)
    if pause > 0:
        time.sleep(pause)


def scroll_up(
    device: AndroidDevice,
    *,
    fraction: float = 0.55,
    pause: float = 0.75,
) -> None:
    """Form-factor-safe upward scroll using proportional screen height."""
    w, h = device.screen_size()
    cx = w // 2
    y_start = max(int(h * 0.24), int(h * 0.16))
    y_end = min(int(h * (0.24 + fraction)), int(h * 0.84))
    device.swipe(cx, y_start, cx, y_end, duration=0.38)
    if pause > 0:
        time.sleep(pause)


def page_fingerprint(
    nodes: Sequence[UiNode],
    *,
    package_name: str | None = None,
    prefer_webview: bool = False,
    bottom_nav_ids: Sequence[str] = (),
) -> tuple[str, ...]:
    """Dynamic viewport-bounded content fingerprint for scroll end detection."""
    vp = ViewportMetrics.from_nodes(
        nodes,
        package_name=package_name,
        bottom_nav_ids=bottom_nav_ids,
        prefer_webview=prefer_webview,
    )
    return tuple(
        n.label
        for n in app_nodes(nodes, package_name)
        if n.label and vp.in_content_y(n, bottom_pad=4)
    )


def scroll_to_top(
    device: AndroidDevice,
    *,
    package_name: str | None = None,
    max_swipes: int = 5,
    prefer_webview: bool = False,
) -> list[UiNode]:
    """Scroll back to top of a list/WebView until page_fingerprint stops changing."""
    pkg = package_name or device.package_name
    nodes = device.dump_nodes()
    prev = page_fingerprint(nodes, package_name=pkg, prefer_webview=prefer_webview)
    for _ in range(max_swipes):
        scroll_up(device, fraction=0.6, pause=0.65)
        nodes = device.dump_nodes()
        fp = page_fingerprint(nodes, package_name=pkg, prefer_webview=prefer_webview)
        if fp == prev:
            break
        prev = fp
    return nodes


def expand_disclosure_toggle(
    device: AndroidDevice,
    nodes: Sequence[UiNode],
    labels: Sequence[str],
    *,
    package_name: str | None = None,
    pause: float = 1.2,
) -> tuple[bool, list[UiNode]]:
    """Tap a safe read-only progressive-disclosure toggle (e.g. 'Show Weight History') if visible."""
    pkg = package_name or device.package_name
    btn = find_by_label(nodes, labels, clickable_only=True, package=pkg)
    if btn is None:
        return False, list(nodes)
    logger.info("Expanding read-only disclosure toggle: %s", btn.label)
    device.tap_node(btn, pause=pause)
    settled = wait_settled(device, package_name=pkg, timeout=8.0)
    return True, settled
