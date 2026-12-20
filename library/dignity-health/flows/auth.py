"""Authentication flow for org.dignityhealth.healthelife.chw_ca.play."""

from __future__ import annotations

import time
from collections.abc import Sequence

from ..config import AppConfig
from rocky_core.device import AndroidDevice, UiNode
from rocky_core.viewport import ViewportMetrics, filter_non_system_nodes
from ..gmail_otp import GmailOtpFetcher, OtpFetchError
from ..models import LoginResult
from ..selectors import (
    EMAIL_FIELD_IDS,
    OTP_FIELD_IDS,
    OTP_SUBMIT_IDS,
    PASSWORD_FIELD_IDS,
    SIGN_IN_BUTTON_IDS,
    WELCOME_SIGN_IN_IDS,
    WELCOME_SIGN_IN_LABELS,
    detect_screen,
    extract_menu_items,
    find_by_label,
    find_by_resource_id,
    find_edit_texts,
)

POST_LOGIN_DISMISS_LABELS = (
    "not now",
    "skip",
    "maybe later",
    "no thanks",
    "cancel",
    "dismiss",
    "continue",
    "allow",
    "while using the app",
)


def _wait_for_screens(
    device: AndroidDevice,
    targets: set[str],
    timeout: float = 20.0,
    poll: float = 0.8,
) -> tuple[str, list[UiNode]]:
    deadline = time.monotonic() + timeout
    last_screen = "unknown"
    last_nodes: list[UiNode] = []
    while True:
        pkg, _ = device.current_app()
        nodes = device.dump_nodes()
        screen = detect_screen(nodes, pkg)
        last_screen, last_nodes = screen, nodes
        if screen in targets:
            return screen, nodes
        if time.monotonic() >= deadline:
            return last_screen, last_nodes
        time.sleep(poll)


def _find_login_error(nodes: Sequence[UiNode]) -> str | None:
    error_hints = (
        "incorrect",
        "invalid",
        "locked",
        "try again",
        "unable to sign in",
        "doesn't match",
        "does not match",
        "wrong password",
        "expired",
    )
    for node in nodes:
        if node not in filter_non_system_nodes(nodes):
            continue
        lbl = node.label
        low = lbl.lower()
        if lbl and any(h in low for h in error_hints):
            return lbl
    return None


def _dismiss_optional_prompts(device: AndroidDevice, nodes: Sequence[UiNode]) -> bool:
    """Dismiss post-login prompts like biometric setup, notifications, or trust device."""
    labels_lower = " ".join(n.label.lower() for n in nodes if n.label)
    prompt_indicators = (
        "fingerprint",
        "biometric",
        "face unlock",
        "passcode",
        "pin",
        "notification",
        "trust this",
        "remember this device",
        "stay signed in",
        "terms",
    )
    if not any(ind in labels_lower for ind in prompt_indicators):
        return False

    # Prefer non-destructive/skip actions for biometrics, accept for trust/terms
    if any(k in labels_lower for k in ("fingerprint", "biometric", "face unlock", "passcode", "pin")):
        btn = find_by_label(nodes, ("not now", "skip", "maybe later", "no thanks", "cancel"), clickable_only=True)
    elif "notification" in labels_lower:
        btn = find_by_label(nodes, ("allow", "not now", "don't allow"), clickable_only=True)
    else:
        btn = find_by_label(nodes, ("continue", "yes", "accept", "agree", "skip", "not now"), clickable_only=True)

    if btn is not None:
        device.tap_node(btn, pause=1.2)
        return True
    return False


def _enter_otp_and_submit(device: AndroidDevice, nodes: Sequence[UiNode], code: str) -> None:
    """Fill the verification code (single field or multi-box ng-otp-input) and tap Submit/Verify."""
    otp_field = find_by_resource_id(nodes, OTP_FIELD_IDS, class_contains="EditText")
    edit_texts = find_edit_texts(nodes)

    if len(edit_texts) == len(code) and code.isdigit():
        # Multi-box web OTP widget (e.g., ng-otp-input: otp_0_... .. otp_5_...).
        # Must use real Android digit keyevents so the web framework fires input/keyup events
        # and enables the Verify button.
        sorted_boxes = sorted(edit_texts, key=lambda n: (n.bounds[1] // 50, n.bounds[0]))
        if any(b.text for b in sorted_boxes):
            device.tap_node(sorted_boxes[-1], pause=0.25)
            for _ in range(len(sorted_boxes) + 2):
                device.shell("input keyevent KEYCODE_DEL")
                time.sleep(0.08)

        device.tap_node(sorted_boxes[0], pause=0.3)
        for digit in code:
            device.shell(f"input keyevent KEYCODE_{digit}")
            time.sleep(0.18)

        # Fallback: if any box remained empty, tap it specifically and type its digit
        check_boxes = sorted(
            find_edit_texts(device.dump_nodes()),
            key=lambda n: (n.bounds[1] // 50, n.bounds[0]),
        )
        if len(check_boxes) == len(code):
            for box, digit in zip(check_boxes, code):
                if box.text.strip() != digit:
                    device.tap_node(box, pause=0.2)
                    device.shell(f"input keyevent KEYCODE_{digit}")
                    time.sleep(0.18)
    elif otp_field is not None:
        device.set_field_text(otp_field, code, clear_first=True)
    elif edit_texts:
        device.set_field_text(edit_texts[0], code, clear_first=True)
    else:
        raise RuntimeError("No text input field found on the verification code screen.")

    time.sleep(0.6)
    refreshed_nodes = device.dump_nodes()
    submit_btn = (
        find_by_resource_id(refreshed_nodes, OTP_SUBMIT_IDS)
        or find_by_label(
            refreshed_nodes,
            ("verify", "confirm", "continue", "submit", "next", "log in", "sign in"),
            clickable_only=True,
            exact=True,
        )
        or find_by_label(
            refreshed_nodes,
            ("verify", "confirm", "continue", "submit", "next"),
            clickable_only=True,
        )
    )
    if submit_btn is not None:
        device.tap_node(submit_btn, pause=2.0)
    else:
        device.shell("input keyevent KEYCODE_ENTER")
        time.sleep(2.0)


def _handle_otp_method_select(device: AndroidDevice, nodes: Sequence[UiNode], email: str) -> bool:
    """If CommonSpirit asks how to receive the code (Email vs SMS), select Email and send."""
    email_opt = find_by_label(nodes, (email, "email"), clickable_only=True)
    if email_opt is not None:
        device.tap_node(email_opt, pause=0.8)
        nodes = device.dump_nodes()

    send_btn = find_by_label(
        nodes,
        ("send code", "send verification", "send", "continue", "next"),
        clickable_only=True,
    )
    if send_btn is not None:
        device.tap_node(send_btn, pause=1.5)
        return True
    return email_opt is not None


def _wait_for_main_menu(device: AndroidDevice, timeout: float = 25.0) -> tuple[str, list[UiNode]]:
    """Wait until main_menu appears, dismissing any intermediate setup prompts."""
    deadline = time.monotonic() + timeout
    while True:
        pkg, _ = device.current_app()
        nodes = device.dump_nodes()
        screen = detect_screen(nodes, pkg)
        if screen == "main_menu":
            return screen, nodes
        if _dismiss_optional_prompts(device, nodes):
            continue
        if time.monotonic() >= deadline:
            return screen, nodes
        time.sleep(1.0)


def login_to_app(
    device: AndroidDevice,
    username: str | None = None,
    password: str | None = None,
    email: str | None = None,
    *,
    auto_fetch_otp: bool = True,
    force_restart: bool = False,
    config: AppConfig | None = None,
) -> LoginResult:
    """Launch the Dignity Health app, sign in with credentials, and complete email 2FA."""
    cfg = config or AppConfig.from_env()
    username = username or cfg.username or ""
    password = password or cfg.password or ""
    email = email or cfg.email or username
    device.wake_screen()
    if device.is_locked():
        return LoginResult(
            status="device_locked",
            message="The Android tablet is locked. Please unlock it and retry login.",
            detected_screen="device_locked",
        )

    device.launch_app(cfg.package_name, stop_first=force_restart)
    device.dismiss_autofill_dialog()
    screen, nodes = _wait_for_screens(
        device,
        {"welcome", "login_form", "otp_entry", "otp_method_select", "main_menu"},
        timeout=cfg.ui_timeout_seconds,
    )

    if screen == "main_menu":
        return LoginResult(
            status="already_logged_in",
            message="Already signed in and on the main menu.",
            detected_screen=screen,
            otp_source="not_required",
            available_menu_items=extract_menu_items(nodes),
        )

    if screen == "welcome":
        sign_in_btn = find_by_resource_id(nodes, WELCOME_SIGN_IN_IDS) or find_by_label(
            nodes, WELCOME_SIGN_IN_LABELS, clickable_only=True
        )
        if sign_in_btn is None:
            return LoginResult(
                status="error",
                message="Detected welcome screen but could not find the Sign In button.",
                detected_screen=screen,
            )
        device.tap_node(sign_in_btn, pause=1.5)
        screen, nodes = _wait_for_screens(
            device,
            {"login_form", "otp_entry", "otp_method_select", "main_menu"},
            timeout=cfg.ui_timeout_seconds,
        )
        if screen == "main_menu":
            return LoginResult(
                status="already_logged_in",
                message="Signed in automatically via existing session.",
                detected_screen=screen,
                otp_source="not_required",
                available_menu_items=extract_menu_items(nodes),
            )

    login_started_ms = int(time.time() * 1000)

    if screen == "login_form":
        email_field = find_by_resource_id(nodes, EMAIL_FIELD_IDS, class_contains="EditText")
        pwd_field = find_by_resource_id(nodes, PASSWORD_FIELD_IDS, class_contains="EditText") or next(
            (n for n in nodes if n.password and "EditText" in n.class_name), None
        )
        if email_field is None or pwd_field is None:
            edit_texts = find_edit_texts(nodes)
            if len(edit_texts) >= 2:
                email_field = email_field or edit_texts[0]
                pwd_field = pwd_field or edit_texts[1]

        if email_field is None or pwd_field is None:
            return LoginResult(
                status="error",
                message="Could not locate email/username and password input fields on login form.",
                detected_screen=screen,
            )

        device.set_field_text(email_field, username, clear_first=True)
        # Re-read nodes in case keyboard/autofill shifted password field bounds
        nodes = device.dump_nodes()
        pwd_field = (
            find_by_resource_id(nodes, PASSWORD_FIELD_IDS, class_contains="EditText")
            or next((n for n in nodes if n.password and "EditText" in n.class_name), None)
            or pwd_field
        )
        device.set_field_text(pwd_field, password, clear_first=True)

        # Hide keyboard if it covers the sign-in button, then re-read nodes
        device.dismiss_autofill_dialog()
        nodes = device.dump_nodes()
        submit_btn = find_by_resource_id(nodes, SIGN_IN_BUTTON_IDS) or find_by_label(
            nodes, ("log in", "sign in"), clickable_only=True
        )
        if submit_btn is None:
            return LoginResult(
                status="error",
                message="Could not locate the Log in button after entering credentials.",
                detected_screen=screen,
            )

        login_started_ms = int(time.time() * 1000)
        device.tap_node(submit_btn, pause=2.0)

        screen, nodes = _wait_for_screens(
            device,
            {"otp_entry", "otp_method_select", "otp_screen", "main_menu"},
            timeout=25.0,
        )

        # Check for credential error if still on login_form
        if screen == "login_form":
            err = _find_login_error(nodes)
            return LoginResult(
                status="error",
                message=f"Login did not advance: {err or 'still on login form'}",
                detected_screen=screen,
            )

    if screen == "otp_method_select":
        login_started_ms = int(time.time() * 1000)
        _handle_otp_method_select(device, nodes, email)
        screen, nodes = _wait_for_screens(
            device,
            {"otp_entry", "otp_screen", "main_menu"},
            timeout=20.0,
        )

    if screen == "main_menu":
        return LoginResult(
            status="logged_in",
            message="Logged in successfully without requiring a verification code.",
            detected_screen=screen,
            otp_source="not_required",
            available_menu_items=extract_menu_items(nodes),
        )

    if screen in {"otp_entry", "otp_screen"}:
        if not auto_fetch_otp:
            return LoginResult(
                status="awaiting_verification_code",
                message="App is waiting for the CommonSpirit verification code. Call submit_verification_code(code).",
                detected_screen=screen,
            )

        fetcher = GmailOtpFetcher(cfg.gmail_token_path)
        try:
            verification = fetcher.wait_for_code(
                email_address=email,
                since_epoch_ms=login_started_ms,
                timeout_seconds=cfg.otp_timeout_seconds,
                poll_interval_seconds=cfg.otp_poll_interval_seconds,
            )
        except OtpFetchError as exc:
            return LoginResult(
                status="awaiting_verification_code",
                message=f"Could not auto-fetch OTP from Gmail ({exc}). Call submit_verification_code(code) once you have it.",
                detected_screen=screen,
            )

        # Refresh nodes right before entering OTP
        nodes = device.dump_nodes()
        _enter_otp_and_submit(device, nodes, verification.code)
        final_screen, final_nodes = _wait_for_main_menu(device, timeout=30.0)
        if final_screen == "main_menu":
            return LoginResult(
                status="logged_in",
                message="Logged in and verified with CommonSpirit email code.",
                detected_screen=final_screen,
                otp_source="gmail",
                available_menu_items=extract_menu_items(final_nodes),
            )
        err = _find_login_error(final_nodes)
        return LoginResult(
            status="error",
            message=(
                f"Submitted verification code from Gmail, but did not reach main menu "
                f"(screen={final_screen}, detail={err or extract_menu_items(final_nodes)[:8]})."
            ),
            detected_screen=final_screen,
            otp_source="gmail",
            available_menu_items=extract_menu_items(final_nodes),
        )

    # Fallback: maybe an intermediate prompt appeared before main_menu
    final_screen, final_nodes = _wait_for_main_menu(device, timeout=15.0)
    if final_screen == "main_menu":
        return LoginResult(
            status="logged_in",
            message="Logged in and reached the main menu.",
            detected_screen=final_screen,
            otp_source="not_required",
            available_menu_items=extract_menu_items(final_nodes),
        )

    return LoginResult(
        status="error",
        message=(
            f"Unexpected screen '{final_screen}' during login. "
            f"Visible items: {extract_menu_items(final_nodes)[:12]}"
        ),
        detected_screen=final_screen,
        available_menu_items=extract_menu_items(final_nodes),
    )


def submit_verification_code_flow(device: AndroidDevice, code: str) -> LoginResult:
    """Manually submit a 6-digit verification code when the app is on the OTP screen."""
    device.wake_screen()
    if device.is_locked():
        return LoginResult(
            status="device_locked",
            message="The Android tablet is locked. Please unlock it first.",
            detected_screen="device_locked",
        )

    nodes = device.dump_nodes()
    _enter_otp_and_submit(device, nodes, code.strip())
    final_screen, final_nodes = _wait_for_main_menu(device, timeout=30.0)
    if final_screen == "main_menu":
        return LoginResult(
            status="logged_in",
            message="Verification code accepted and main menu loaded.",
            detected_screen=final_screen,
            otp_source="manual",
            available_menu_items=extract_menu_items(final_nodes),
        )

    err = _find_login_error(final_nodes)
    return LoginResult(
        status="error",
        message=(
            f"Submitted verification code, but current screen is '{final_screen}' "
            f"({err or extract_menu_items(final_nodes)[:10]})."
        ),
        detected_screen=final_screen,
        otp_source="manual",
        available_menu_items=extract_menu_items(final_nodes),
    )
