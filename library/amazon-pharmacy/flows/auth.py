"""Amazon app -> Pharmacy navigation and SMS-OTP login flow (via Google-Voice MCP)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from datetime import datetime

from ..config import AppConfig
from rocky_core.device import AndroidDevice, UiNode
from ..otp_bridge import OtpFetchError, build_amazon_otp_provider
from ..models import LoginResult, NavigationResult
from ..selectors import (
    detect_screen,
    extract_available_profiles,
    extract_pharmacy_bottom_tabs,
    extract_signed_in_user,
    extract_visible_items,
    find_amazon_home_tab,
    find_otp_input,
    find_otp_submit_button,
    find_pharmacy_bottom_tab,
    find_pharmacy_subnav_button,
    find_profile_node,
    find_sign_in_button,
)

from .common import AUTHENTICATED_PHARMACY_SCREENS, scroll_to_top, wait_for_screens

logger = logging.getLogger("amazon-pharmacy.auth")

PHARMACY_SCREENS = AUTHENTICATED_PHARMACY_SCREENS | {
    "pharmacy_landing_signed_out",
    "pharmacy_user_select",
    "pharmacy_otp_entry",
}


def _wait_for_screens(
    device: AndroidDevice,
    targets: set[str],
    *,
    timeout: float = 20.0,
    poll: float = 0.8,
) -> tuple[str, list[UiNode]]:
    return wait_for_screens(device, targets, timeout=timeout, poll=poll)


def _find_error_text(nodes: Sequence[UiNode]) -> str | None:
    hints = (
        "invalid",
        "incorrect",
        "expired",
        "try again",
        "unable to",
        "something went wrong",
        "error",
        "not match",
    )
    for node in nodes:
        if node.package == "com.android.systemui":
            continue
        lbl = node.label
        low = lbl.lower()
        if lbl and any(h in low for h in hints):
            return lbl
    return None


def _ensure_on_pharmacy_page(
    device: AndroidDevice,
    cfg: AppConfig,
) -> tuple[str, list[UiNode]]:
    """Bring the Amazon app to the foreground and open Amazon Pharmacy (tablet-safe deep link)."""
    pkg, _ = device.current_app()
    if pkg == cfg.package_name:
        screen, nodes = _wait_for_screens(
            device,
            PHARMACY_SCREENS | {"amazon_main_home", "amazon_tablet_unsupported"},
            timeout=6.0,
        )
        if screen == "pharmacy_loading":
            screen, nodes = _wait_for_screens(
                device,
                PHARMACY_SCREENS,
                timeout=cfg.ui_timeout_seconds,
            )
        if screen in PHARMACY_SCREENS:
            return screen, nodes

    # Deep-link directly into Amazon Pharmacy store mode inside the Amazon Shopping app.
    # This works reliably on both tablets (bypassing the main-home tablet unsupported banner)
    # and phones, including cold starts.
    logger.info("Opening Amazon Pharmacy via deep link (%s)", cfg.pharmacy_url)
    device.open_url(cfg.pharmacy_url, cfg.package_name, wait=2.8)
    screen, nodes = _wait_for_screens(
        device,
        PHARMACY_SCREENS | {"amazon_main_home"},
        timeout=cfg.ui_timeout_seconds,
    )
    if screen in PHARMACY_SCREENS:
        return screen, nodes

    # Fallback: if we landed on main Amazon Shopping home on a phone, tap the Pharmacy subnav button.
    pharmacy_btn = find_pharmacy_subnav_button(nodes)
    if pharmacy_btn is None:
        home_tab = find_amazon_home_tab(nodes)
        if home_tab is not None:
            logger.info("Tapping Amazon Home tab to reach the main Amazon page")
            device.tap_node(home_tab, pause=1.5)
            screen, nodes = _wait_for_screens(
                device,
                PHARMACY_SCREENS | {"amazon_main_home"},
                timeout=10.0,
            )
            if screen in PHARMACY_SCREENS:
                return screen, nodes
            pharmacy_btn = find_pharmacy_subnav_button(nodes)

    if pharmacy_btn is None:
        # Scroll subnav right (in case user scrolled it horizontally) and retry.
        w, _ = device.screen_size()
        device.swipe(int(w * 0.2), 168, int(w * 0.85), 168, duration=0.3)
        time.sleep(0.8)
        nodes = device.dump_nodes()
        pharmacy_btn = find_pharmacy_subnav_button(nodes)

    if pharmacy_btn is None:
        return screen, nodes

    logger.info("Tapping 'Pharmacy' button from main Amazon app page")
    device.tap_node(pharmacy_btn, pause=2.0)
    return _wait_for_screens(
        device,
        PHARMACY_SCREENS,
        timeout=cfg.ui_timeout_seconds,
    )


def open_pharmacy_flow(
    device: AndroidDevice,
    config: AppConfig | None = None,
) -> NavigationResult:
    """Open the Amazon app on Android and navigate from the main Amazon page to Amazon Pharmacy."""
    cfg = config or device.config
    device.wake_screen()
    if device.is_locked():
        return NavigationResult(
            status="device_locked",
            message="The Android device is locked. Please unlock it and retry.",
            detected_screen="device_locked",
        )

    screen, nodes = _ensure_on_pharmacy_page(device, cfg)
    signed_in = extract_signed_in_user(nodes)
    tabs = extract_pharmacy_bottom_tabs(nodes)

    if screen in PHARMACY_SCREENS:
        return NavigationResult(
            status="ok",
            message=f"Opened Amazon Pharmacy (screen={screen}).",
            detected_screen=screen,
            signed_in_user=signed_in,
            available_tabs=tabs,
        )

    return NavigationResult(
        status="error",
        message=(
            f"Could not navigate to Amazon Pharmacy from the Amazon app "
            f"(screen={screen}, visible={extract_visible_items(nodes, limit=10)})."
        ),
        detected_screen=screen,
        signed_in_user=signed_in,
        available_tabs=tabs,
    )


def _enter_otp_and_submit(device: AndroidDevice, nodes: Sequence[UiNode], code: str) -> None:
    """Enter the 6-digit Amazon security code into cvf-input-code and tap Submit."""
    otp_field = find_otp_input(nodes)
    if otp_field is None:
        raise RuntimeError("Could not find the security code input field (cvf-input-code).")

    device.set_field_text(otp_field, code.strip(), clear_first=True)
    time.sleep(0.6)

    refreshed = device.dump_nodes()
    submit_btn = find_otp_submit_button(refreshed)
    if submit_btn is not None:
        device.tap_node(submit_btn, pause=2.5)
    else:
        device.press_enter(pause=2.5)


async def login_to_pharmacy_flow(
    device: AndroidDevice,
    *,
    user: str | None = None,
    auto_fetch_otp: bool = True,
    config: AppConfig | None = None,
) -> LoginResult:
    """Navigate to Amazon Pharmacy, sign in as configured user, and complete Google Voice OTP."""
    cfg = config or device.config
    target_user = (user or cfg.user).strip()
    if not target_user:
        return LoginResult(
            status="error",
            message="No target user specified in config file or login arguments.",
        )

    device.wake_screen()
    if device.is_locked():
        return LoginResult(
            status="device_locked",
            message="The Android device is locked. Please unlock it and retry login.",
            detected_screen="device_locked",
            user=target_user,
        )

    screen, nodes = await asyncio.to_thread(_ensure_on_pharmacy_page, device, cfg)
    if screen not in PHARMACY_SCREENS:
        return LoginResult(
            status="error",
            message=(
                f"Could not reach Amazon Pharmacy from the Amazon app "
                f"(screen={screen}, visible={extract_visible_items(nodes, limit=10)})."
            ),
            detected_screen=screen,
            user=target_user,
        )

    if screen in AUTHENTICATED_PHARMACY_SCREENS:
        # Always verify an active live session by ensuring we are on Pharmacy Home with the user pill visible.
        signed_in = extract_signed_in_user(nodes)
        if screen != "pharmacy_authenticated_home" or signed_in is None:
            home_tab = find_pharmacy_bottom_tab(nodes, "Home")
            if home_tab is not None:
                logger.info(
                    "Refreshing Pharmacy Home tab to confirm active session (screen=%s, signed_in=%r)",
                    screen,
                    signed_in,
                )
                await asyncio.to_thread(device.tap_node, home_tab, 2.2)
                screen, nodes = await asyncio.to_thread(
                    _wait_for_screens,
                    device,
                    PHARMACY_SCREENS,
                    timeout=cfg.ui_timeout_seconds,
                )
            if screen == "pharmacy_authenticated_home" and extract_signed_in_user(nodes) is None:
                nodes = await asyncio.to_thread(scroll_to_top, device, 3)
                pkg, _ = await asyncio.to_thread(device.current_app)
                screen = detect_screen(nodes, pkg)

    if screen == "pharmacy_authenticated_home":
        signed_in = extract_signed_in_user(nodes)
        tabs = extract_pharmacy_bottom_tabs(nodes)
        if signed_in is not None and signed_in.lower() == target_user.lower():
            return LoginResult(
                status="already_logged_in",
                message=f"Already signed into Amazon Pharmacy as {signed_in}.",
                detected_screen=screen,
                user=target_user,
                signed_in_user=signed_in,
                otp_source="not_required",
                available_tabs=tabs,
            )
        if signed_in is not None:
            return LoginResult(
                status="wrong_user_signed_in",
                message=(
                    f"Amazon Pharmacy is currently signed in as '{signed_in}', "
                    f"not configured user '{target_user}'."
                ),
                detected_screen=screen,
                user=target_user,
                signed_in_user=signed_in,
                otp_source="not_required",
                available_tabs=tabs,
            )

    if screen == "pharmacy_landing_signed_out":
        sign_in_btn = find_sign_in_button(nodes)
        if sign_in_btn is None:
            logger.info("Scrolling Pharmacy landing page to top to reveal 'Sign up | Sign in'")
            nodes = await asyncio.to_thread(scroll_to_top, device, 4)
            sign_in_btn = find_sign_in_button(nodes)
        if sign_in_btn is None:
            return LoginResult(
                status="error",
                message="On Amazon Pharmacy landing page, but could not find 'Sign up | Sign in'.",
                detected_screen=screen,
                user=target_user,
            )
        logger.info("Tapping 'Sign up | Sign in' on Amazon Pharmacy landing page")
        await asyncio.to_thread(device.tap_node, sign_in_btn, 2.5)
        screen, nodes = await asyncio.to_thread(
            _wait_for_screens,
            device,
            {"pharmacy_user_select", "pharmacy_otp_entry", "pharmacy_authenticated_home"},
            timeout=cfg.ui_timeout_seconds,
        )

    if screen == "pharmacy_authenticated_home":
        signed_in = extract_signed_in_user(nodes)
        return LoginResult(
            status="logged_in",
            message=f"Signed into Amazon Pharmacy as {signed_in or target_user}.",
            detected_screen=screen,
            user=target_user,
            signed_in_user=signed_in or target_user,
            otp_source="not_required",
            available_tabs=extract_pharmacy_bottom_tabs(nodes),
        )

    otp_requested_at = datetime.now()

    if screen == "pharmacy_user_select":
        profiles = extract_available_profiles(nodes)
        profile_names = [name for name, _ in profiles]
        target_node = find_profile_node(nodes, target_user)
        if target_node is None:
            return LoginResult(
                status="error",
                message=(
                    f"Configured user '{target_user}' not found on Amazon Pharmacy sign-in screen. "
                    f"Available profiles: {profile_names}"
                ),
                detected_screen=screen,
                user=target_user,
                available_profiles=profile_names,
            )

        logger.info("Selecting Amazon Pharmacy profile '%s'", target_user)
        otp_requested_at = datetime.now()
        await asyncio.to_thread(device.tap_node, target_node, 2.0)
        screen, nodes = await asyncio.to_thread(
            _wait_for_screens,
            device,
            {"pharmacy_otp_entry", "pharmacy_authenticated_home"},
            timeout=cfg.ui_timeout_seconds,
        )

    if screen == "pharmacy_authenticated_home":
        signed_in = extract_signed_in_user(nodes)
        return LoginResult(
            status="logged_in",
            message=f"Signed into Amazon Pharmacy as {signed_in or target_user}.",
            detected_screen=screen,
            user=target_user,
            signed_in_user=signed_in or target_user,
            otp_source="not_required",
            available_tabs=extract_pharmacy_bottom_tabs(nodes),
        )

    if screen == "pharmacy_otp_entry":
        if not auto_fetch_otp:
            return LoginResult(
                status="awaiting_verification_code",
                message=(
                    f"Amazon Pharmacy sent a security code for '{target_user}'. "
                    "Call submit_verification_code(code) to complete login."
                ),
                detected_screen=screen,
                user=target_user,
            )

        if cfg.otp_initial_wait_seconds > 0:
            await asyncio.sleep(cfg.otp_initial_wait_seconds)

        fetcher = build_amazon_otp_provider(device, cfg)
        try:
            otp = await fetcher.wait_for_code(
                requested_at=otp_requested_at,
                timeout_seconds=cfg.otp_timeout_seconds,
                poll_interval_seconds=cfg.otp_poll_interval_seconds,
            )
        except OtpFetchError as exc:
            # Return focus to Amazon so the user/caller is back on the OTP screen.
            await asyncio.to_thread(lambda: device.launch_app(cfg.package_name, stop_first=False, wait=1.5))
            return LoginResult(
                status="awaiting_verification_code",
                message=(
                    f"Could not auto-fetch security code via Google-Voice MCP ({exc}). "
                    "Call submit_verification_code(code) once you have it."
                ),
                detected_screen="pharmacy_otp_entry",
                user=target_user,
            )

        # Switch back from Google Voice to the Amazon app without killing the session.
        logger.info("Returning to Amazon app to enter security code")
        await asyncio.to_thread(lambda: device.launch_app(cfg.package_name, stop_first=False, wait=1.8))
        screen, nodes = await asyncio.to_thread(
            _wait_for_screens,
            device,
            {"pharmacy_otp_entry", "pharmacy_authenticated_home"},
            timeout=15.0,
        )

        if screen == "pharmacy_authenticated_home":
            signed_in = extract_signed_in_user(nodes)
            return LoginResult(
                status="logged_in",
                message=f"Signed into Amazon Pharmacy as {signed_in or target_user}.",
                detected_screen=screen,
                user=target_user,
                signed_in_user=signed_in or target_user,
                otp_source="google_voice_mcp",
                available_tabs=extract_pharmacy_bottom_tabs(nodes),
            )

        if screen != "pharmacy_otp_entry":
            return LoginResult(
                status="error",
                message=(
                    f"Fetched OTP from Google-Voice MCP, but Amazon did not resume on the "
                    f"security code screen (screen={screen})."
                ),
                detected_screen=screen,
                user=target_user,
                otp_source="google_voice_mcp",
            )

        await asyncio.to_thread(_enter_otp_and_submit, device, nodes, otp.code)
        final_screen, final_nodes = await asyncio.to_thread(
            _wait_for_screens,
            device,
            {"pharmacy_authenticated_home"},
            timeout=30.0,
        )
        if final_screen == "pharmacy_authenticated_home":
            signed_in = extract_signed_in_user(final_nodes)
            return LoginResult(
                status="logged_in",
                message=(
                    f"Signed into Amazon Pharmacy as {signed_in or target_user} "
                    "using security code from Google-Voice MCP."
                ),
                detected_screen=final_screen,
                user=target_user,
                signed_in_user=signed_in or target_user,
                otp_source="google_voice_mcp",
                available_tabs=extract_pharmacy_bottom_tabs(final_nodes),
            )

        err = _find_error_text(final_nodes)
        return LoginResult(
            status="error",
            message=(
                f"Submitted security code from Google-Voice MCP, but did not reach the "
                f"authenticated Amazon Pharmacy dashboard (screen={final_screen}, "
                f"detail={err or extract_visible_items(final_nodes, limit=8)})."
            ),
            detected_screen=final_screen,
            user=target_user,
            otp_source="google_voice_mcp",
            available_tabs=extract_pharmacy_bottom_tabs(final_nodes),
        )

    return LoginResult(
        status="error",
        message=(
            f"Unexpected screen '{screen}' during Amazon Pharmacy login. "
            f"Visible items: {extract_visible_items(nodes, limit=12)}"
        ),
        detected_screen=screen,
        user=target_user,
    )


def submit_verification_code_flow(
    device: AndroidDevice,
    code: str,
    config: AppConfig | None = None,
) -> LoginResult:
    """Manually enter a 6-digit Amazon Pharmacy security code when on the verification screen."""
    cfg = config or device.config
    device.wake_screen()
    if device.is_locked():
        return LoginResult(
            status="device_locked",
            message="The Android device is locked. Please unlock it first.",
            detected_screen="device_locked",
            user=cfg.user,
        )

    pkg, _ = device.current_app()
    if pkg != cfg.package_name:
        device.launch_app(cfg.package_name, stop_first=False, wait=1.8)

    screen, nodes = _wait_for_screens(
        device,
        {"pharmacy_otp_entry", "pharmacy_authenticated_home"},
        timeout=12.0,
    )
    if screen == "pharmacy_authenticated_home":
        signed_in = extract_signed_in_user(nodes)
        return LoginResult(
            status="already_logged_in",
            message=f"Already signed into Amazon Pharmacy as {signed_in or cfg.user}.",
            detected_screen=screen,
            user=cfg.user,
            signed_in_user=signed_in,
            otp_source="not_required",
            available_tabs=extract_pharmacy_bottom_tabs(nodes),
        )

    if screen != "pharmacy_otp_entry":
        return LoginResult(
            status="error",
            message=(
                f"Expected Amazon Pharmacy security code screen, found '{screen}' "
                f"({extract_visible_items(nodes, limit=8)})."
            ),
            detected_screen=screen,
            user=cfg.user,
        )

    _enter_otp_and_submit(device, nodes, code.strip())
    final_screen, final_nodes = _wait_for_screens(
        device,
        {"pharmacy_authenticated_home"},
        timeout=30.0,
    )
    if final_screen == "pharmacy_authenticated_home":
        signed_in = extract_signed_in_user(final_nodes)
        return LoginResult(
            status="logged_in",
            message=f"Security code accepted; signed into Amazon Pharmacy as {signed_in or cfg.user}.",
            detected_screen=final_screen,
            user=cfg.user,
            signed_in_user=signed_in or cfg.user,
            otp_source="manual",
            available_tabs=extract_pharmacy_bottom_tabs(final_nodes),
        )

    err = _find_error_text(final_nodes)
    return LoginResult(
        status="error",
        message=(
            f"Submitted security code, but current screen is '{final_screen}' "
            f"({err or extract_visible_items(final_nodes, limit=8)})."
        ),
        detected_screen=final_screen,
        user=cfg.user,
        otp_source="manual",
        available_tabs=extract_pharmacy_bottom_tabs(final_nodes),
    )
