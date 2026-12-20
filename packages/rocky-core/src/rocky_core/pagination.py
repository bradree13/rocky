"""Paginated scroll collection and verified detail drilldown primitives."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import TypeVar

from .device import AndroidDevice, UiNode
from .navigation import page_fingerprint, scroll_down, wait_for_screens

logger = logging.getLogger("rocky.pagination")

T = TypeVar("T")


def scroll_and_collect(
    device: AndroidDevice,
    *,
    initial_nodes: Sequence[UiNode],
    parse_page: Callable[[Sequence[UiNode]], Sequence[T]],
    key_fn: Callable[[T], str],
    package_name: str | None = None,
    limit: int = 50,
    max_scrolls: int = 8,
    prefer_webview: bool = False,
    scroll_fraction: float = 0.55,
    after_scroll: Callable[[], list[UiNode]] | None = None,
) -> list[T]:
    """Scroll through a list/WebView, merging unique items until limit or end-of-page."""
    pkg = package_name or device.package_name
    items: list[T] = []
    seen: set[str] = set()

    def _merge(page_items: Sequence[T]) -> None:
        for item in page_items:
            k = key_fn(item)
            if k not in seen:
                seen.add(k)
                items.append(item)
                if len(items) >= limit:
                    return

    _merge(parse_page(initial_nodes))
    prev_fp = page_fingerprint(initial_nodes, package_name=pkg, prefer_webview=prefer_webview)

    for _ in range(max_scrolls):
        if len(items) >= limit:
            break
        scroll_down(device, fraction=scroll_fraction)
        nodes = after_scroll() if after_scroll else device.dump_nodes()
        _merge(parse_page(nodes))
        fp = page_fingerprint(nodes, package_name=pkg, prefer_webview=prefer_webview)
        if fp == prev_fp:
            break
        prev_fp = fp

    return items[:limit]


def open_detail_verified(
    device: AndroidDevice,
    *,
    find_card: Callable[[], UiNode | None],
    detect_screen: Callable[[Sequence[UiNode], str | None], str],
    target_screens: set[str],
    matches_expected: Callable[[Sequence[UiNode]], bool],
    return_to_list: Callable[[], None],
    item_label: str = "item",
    max_attempts: int = 2,
    tap_pause: float = 2.2,
    timeout: float = 15.0,
    nudge_webview_on: set[str] | None = None,
) -> list[UiNode] | None:
    """Tap a list card, verify the opened detail screen matches the expected item, and retry if mismatched.

    Codifies the Dec 19 Amazon Pharmacy WebView lesson where scroll momentum can shift card tap targets.
    """
    for attempt in range(max_attempts):
        card = find_card()
        if card is None:
            logger.warning("Could not locate tappable card for '%s' (attempt %d)", item_label, attempt + 1)
            return None
        logger.info("Opening detail screen for '%s' (attempt %d)", item_label, attempt + 1)
        device.tap_node(card, pause=tap_pause)
        screen, detail_nodes = wait_for_screens(
            device,
            detect_screen=detect_screen,
            targets=target_screens,
            timeout=timeout,
            nudge_webview_on=nudge_webview_on,
        )
        if screen in target_screens:
            if matches_expected(detail_nodes):
                return detail_nodes
            logger.warning(
                "Opened detail screen did not match '%s' (attempt %d); returning to retry",
                item_label,
                attempt + 1,
            )
            return_to_list()
            continue
        logger.warning(
            "Expected detail screen %s for '%s', got '%s'",
            target_screens,
            item_label,
            screen,
        )
        return_to_list()
    return None
