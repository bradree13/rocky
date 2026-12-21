"""Tests for the 100% On-Tablet 2-Stage OTP Engine (Notification Shade -> Direct Helper App)."""

from __future__ import annotations

from datetime import datetime

import pytest

from rocky_builder.recorder import RecordedFrame, WalkthroughSession, compile_login_recipe, prompt_observed_slots
from rocky_builder.recorder.walkthrough import ObservedAction
from rocky_core.device import UiNode, parse_hierarchy
from rocky_core.login_player import LoginPlayer
from rocky_core.login_recipe import FieldFillSpec, LoginRecipe, LoginStep
from rocky_core.otp import OnTabletOtpProvider, parse_notification_records
from rocky_core.profiles import IdentityConfig, RockyUserConfig
from rocky_core.selectors import Locator

FORM_PKG = "co.formhealth"
GMAIL_PKG = "com.google.android.gm"


def _xml_doc(body: str) -> str:
    return f'<hierarchy rotation="0">{body}</hierarchy>'


def _xnode(
    *,
    pkg: str,
    cls: str = "android.widget.TextView",
    rid: str = "",
    text: str = "",
    desc: str = "",
    clickable: bool = False,
    bounds: str = "[20,160][780,260]",
) -> str:
    full_rid = f"{pkg}:id/{rid}" if rid and ":" not in rid else rid
    return (
        f'<node package="{pkg}" class="{cls}" resource-id="{full_rid}" '
        f'text="{text}" content-desc="{desc}" hint="" '
        f'clickable="{"true" if clickable else "false"}" '
        f'focusable="{"true" if clickable else "false"}" focused="false" enabled="true" '
        f'selected="false" password="false" scrollable="false" bounds="{bounds}" />'
    )


def test_parse_android16_spannable_notification_records() -> None:
    req = datetime(2026, 12, 20, 15, 10, 0)
    fresh_ms = int(req.timestamp() * 1000) + 2_000
    stale_ms = int(req.timestamp() * 1000) - 600_000

    dumpsys = f"""
    NotificationRecord(0x111: pkg=com.google.android.gm user=UserHandle{{0}} id=1):
      mCreationTimeMs={stale_ms}
      mUpdateTimeMs={stale_ms}
        android.title=SpannableString (Form Health)
        android.text=SpannableString (Your one-time login code is 111111)
    NotificationRecord(0x222: pkg=com.google.android.gm user=UserHandle{{0}} id=2):
      mCreationTimeMs={fresh_ms}
      mUpdateTimeMs={fresh_ms}
        android.title=SpannableString (Form Health)
        android.bigText=SpannableStringBuilder (Your Form Health login code is 849201)
    NotificationRecord(0x333: pkg=com.android.vending user=UserHandle{{0}} id=3):
      mCreationTimeMs={fresh_ms}
      mUpdateTimeMs={fresh_ms}
        android.title=String (App Update)
        android.text=String (Code 999999 promo)
"""
    records = parse_notification_records(dumpsys)
    assert len(records) == 3

    class _StageADev:
        def __init__(self) -> None:
            self.launched: list[str] = []

        def shell(self, _cmd: str) -> str:
            return dumpsys

        def launch_app(self, pkg: str, **_kw) -> None:
            self.launched.append(pkg)

    dev = _StageADev()
    provider = OnTabletOtpProvider(
        dev,  # type: ignore[arg-type]
        helper_package=GMAIL_PKG,
        target_package=FORM_PKG,
        keyword_hints=("Form Health",),
        notification_grace_seconds=10.0,
    )
    found = provider.wait_for_code_sync(requested_at=req, timeout_seconds=5, poll_interval_seconds=0.1)
    assert found.code == "849201"
    assert found.source == f"tablet_notification:{GMAIL_PKG}"
    # Zero app switching happened!
    assert dev.launched == []


@pytest.mark.asyncio
async def test_stage_b_direct_gmail_app_fallback_and_full_zero_oauth_login() -> None:
    """When notifications are muted, OnTabletOtpProvider launches Gmail directly, reads code, and returns to Form Health."""

    class _TabletSimulator:
        def __init__(self) -> None:
            self.package_name = FORM_PKG
            self.serial = "BTAB_ON_TABLET"
            self.active_pkg = FORM_PKG
            self.screen = "email"
            self.entered: dict[str, str] = {}
            self.launched_order: list[str] = []

        def resolved_serial(self) -> str:
            return self.serial

        def wake_screen(self) -> None:
            return None

        def is_locked(self) -> bool:
            return False

        def dismiss_autofill_dialog(self) -> bool:
            return False

        def shell(self, cmd: str) -> str:
            # Simulate muted Gmail notifications -> forces Stage B direct helper app fallback!
            if "dumpsys notification" in cmd:
                return ""
            return ""

        def current_app(self) -> tuple[str | None, str | None]:
            return self.active_pkg, ".MainActivity"

        def launch_app(self, pkg: str | None = None, *, stop_first: bool = False, wait: float = 0.0) -> None:
            del stop_first, wait
            assert pkg is not None
            self.launched_order.append(pkg)
            self.active_pkg = pkg
            if pkg == GMAIL_PKG:
                self.screen = "gmail_inbox"
            elif pkg == FORM_PKG and self.screen.startswith("gmail"):
                self.screen = "otp"

        def open_url(self, url: str, pkg: str | None = None, *, wait: float = 0.0) -> None:
            del url, pkg, wait

        def dump_xml(self) -> str:
            taskbar = _xnode(pkg="com.android.launcher3", text="Dock", clickable=True, bounds="[0,1210][120,1280]")
            if self.screen == "email":
                return _xml_doc(
                    taskbar
                    + _xnode(pkg=FORM_PKG, cls="android.widget.EditText", rid="login-email-input", desc="Email address", clickable=True)
                    + _xnode(pkg=FORM_PKG, cls="android.widget.Button", rid="login-send-code-btn", desc="Send Login Code", clickable=True, bounds="[20,300][780,380]")
                )
            if self.screen == "otp":
                return _xml_doc(
                    taskbar
                    + _xnode(pkg=FORM_PKG, cls="android.widget.EditText", rid="login-code-input", desc="One-time code", clickable=True)
                    + _xnode(pkg=FORM_PKG, cls="android.widget.Button", rid="login-verify-code-btn", desc="Verify Code", clickable=True, bounds="[20,300][780,380]")
                )
            if self.screen == "gmail_inbox":
                return _xml_doc(
                    taskbar
                    + _xnode(pkg=GMAIL_PKG, cls="android.view.ViewGroup", rid="toolbar", bounds="[0,36][800,104]")
                    + _xnode(pkg=GMAIL_PKG, cls="android.view.ViewGroup", rid="conv_1", text="Form Health — Your login code — Just now", clickable=True, bounds="[20,150][780,260]")
                )
            if self.screen == "gmail_detail":
                return _xml_doc(
                    taskbar
                    + _xnode(pkg=GMAIL_PKG, text="Form Health — Just now", bounds="[20,140][400,190]")
                    + _xnode(pkg=GMAIL_PKG, text="Your one-time login code is 492817", bounds="[20,220][780,290]")
                )
            return _xml_doc(
                taskbar
                + _xnode(pkg=FORM_PKG, rid="tab-home", desc="Home", clickable=True, bounds="[0,1120][260,1200]")
            )

        def dump_nodes(self) -> list[UiNode]:
            return parse_hierarchy(self.dump_xml())

        def set_field_text(self, node: UiNode, value: str, *, clear_first: bool = True) -> None:
            del clear_first
            self.entered[node.short_id] = value

        def tap_node(self, node: UiNode, pause: float = 0.0) -> None:
            del pause
            if node.short_id == "login-send-code-btn":
                self.screen = "otp"
            elif node.short_id == "conv_1":
                self.screen = "gmail_detail"
            elif node.short_id == "login-verify-code-btn":
                assert self.entered.get("login-code-input") == "492817"
                self.screen = "home"

        def press_back(self, pause: float = 0.0) -> None:
            del pause
            if self.screen == "gmail_detail":
                self.screen = "gmail_inbox"

        def press_enter(self, pause: float = 0.0) -> None:
            del pause

    recipe = LoginRecipe(
        slug="formhealth",
        app_label="Form Health",
        package_name=FORM_PKG,
        identity_name="brad",
        otp_helper_package=GMAIL_PKG,
        authenticated_shell=[Locator(resource_id="tab-home")],
        steps=[
            LoginStep(
                step=1,
                when_screen_has=[Locator(resource_id="login-email-input")],
                action="fill_and_submit",
                fields=[FieldFillSpec(slot="identity.email", selector_chain=[Locator(resource_id="login-email-input")])],
                submit_selector_chain=[Locator(resource_id="login-send-code-btn")],
            ),
            LoginStep(
                step=2,
                when_screen_has=[Locator(resource_id="login-code-input")],
                action="otp_verify",
                selector_chain=[Locator(resource_id="login-code-input")],
                submit_selector_chain=[Locator(resource_id="login-verify-code-btn")],
                otp_kind="tablet_app",
                otp_helper_package=GMAIL_PKG,
                otp_sender_hint="Form Health",
            ),
        ],
    )

    # Zero OAuth tokens configured in RockyUserConfig!
    user_cfg = RockyUserConfig(
        identities={"brad": IdentityConfig(display_name="Brad", email="bradree13@gmail.com")},
    )
    dev = _TabletSimulator()
    # Use a fast 0s notification grace window for instant Stage B test execution
    provider = OnTabletOtpProvider(
        dev,  # type: ignore[arg-type]
        helper_package=GMAIL_PKG,
        target_package=FORM_PKG,
        keyword_hints=("Form Health",),
        notification_grace_seconds=0.0,
    )
    player = LoginPlayer(dev, recipe, user_config=user_cfg, otp_provider=provider)  # type: ignore[arg-type]
    res = await player.replay(acquire_lock=False, step_timeout=1.0)
    assert res.status == "logged_in"
    assert res.otp_source == f"tablet_app:{GMAIL_PKG}"
    assert dev.launched_order == [GMAIL_PKG, FORM_PKG]


def test_auto_detected_helper_package_compiles_to_tablet_app_recipe() -> None:
    session = WalkthroughSession(
        package_name=FORM_PKG,
        app_label="Form Health",
        frames=[RecordedFrame(index=0, timestamp=0.0, package_name=FORM_PKG, redacted_xml=_xml_doc(_xnode(pkg=FORM_PKG, rid="tab-home", text="Home")))],
        actions=[
            ObservedAction(
                step_index=1,
                kind="otp_entry",
                slot_guess="otp_code",
                target_resource_id="login-code-input",
                target_selector_chain=[Locator(resource_id="login-code-input")],
                screen_fingerprint=[Locator(resource_id="login-code-input")],
            )
        ],
        observed_slots=["otp_code"],
        observed_otp_helper_package=GMAIL_PKG,
    )
    clarified = prompt_observed_slots(session, slug="formhealth", user_config=RockyUserConfig(), non_interactive=True)
    assert clarified.otp_kind == "tablet_app"
    assert clarified.otp_helper_package == GMAIL_PKG

    recipe = compile_login_recipe(session, slug="formhealth", clarified=clarified)
    assert recipe.otp_helper_package == GMAIL_PKG
    assert recipe.steps[0].otp_kind == "tablet_app"
    assert recipe.steps[0].otp_helper_package == GMAIL_PKG


def test_gmail_stage_b_rejects_stale_emails_and_picks_newest_bottom_code_in_thread() -> None:
    """Strict freshness: reject older Gmail rows and extract the bottom-most newest code in a thread."""
    login_start = datetime(2026, 12, 20, 16, 36, 27)
    GVOICE_PKG = "com.google.android.apps.googlevoice"

    class _StackedGmailDevice:
        def __init__(self) -> None:
            self.active_pkg = FORM_PKG
            self.poll_count = 0
            self.screen = "inbox"

        def shell(self, cmd: str) -> str:
            # Stage A has ONLY a stale notification from 5 seconds BEFORE login started!
            if "dumpsys notification" in cmd:
                stale_ms = int(login_start.timestamp() * 1000) - 5_000
                return (
                    f"NotificationRecord(0x1: pkg={GMAIL_PKG} user=0 id=1)\n"
                    f"  mUpdateTimeMs={stale_ms}\n"
                    "  android.title=SpannableString (Form Health Notifications)\n"
                    "  android.bigText=SpannableString (Your login code is 111111)\n"
                )
            return ""

        def launch_app(self, pkg: str | None = None, *, stop_first: bool = False, wait: float = 0.0) -> None:
            del stop_first, wait
            if pkg == GMAIL_PKG:
                self.poll_count += 1
                self.screen = "inbox"
            self.active_pkg = pkg or self.active_pkg

        def swipe(self, *args, **kwargs) -> None:
            return None

        def tap_node(self, node: UiNode, pause: float = 0.0) -> None:
            del node, pause
            self.screen = "thread"

        def press_back(self, pause: float = 0.0) -> None:
            del pause
            self.screen = "inbox"

        def dump_nodes(self) -> list[UiNode]:
            if self.screen == "inbox":
                if self.poll_count == 1:
                    # First check: ONLY stale 16:30 email exists -> MUST be rejected!
                    xml = _xml_doc(
                        _xnode(pkg=GMAIL_PKG, cls="android.view.ViewGroup", rid="conv_old", text="Form Health Notifications | Your login code | 16:30", clickable=True, bounds="[20,150][780,260]")
                    )
                else:
                    # Second check: new 16:37 email arrived in the stacked thread!
                    xml = _xml_doc(
                        _xnode(pkg=GMAIL_PKG, cls="android.view.ViewGroup", rid="conv_new", text="Form Health Notifications | Your login code | 16:37", clickable=True, bounds="[20,150][780,260]")
                    )
                return parse_hierarchy(xml)
            # Thread view contains OLD message (16:30 -> 111111) at top AND NEW message (16:37 -> 998877) at bottom!
            thread_xml = _xml_doc(
                _xnode(pkg=GMAIL_PKG, text="Form Health Notifications 16:30", bounds="[20,160][780,210]")
                + _xnode(pkg=GMAIL_PKG, text="Your login code is 111111", bounds="[20,220][780,280]")
                + _xnode(pkg=GMAIL_PKG, text="Form Health Notifications 16:37", bounds="[20,520][780,570]")
                + _xnode(pkg=GMAIL_PKG, text="Your login code is 998877", bounds="[20,580][780,640]")
            )
            return parse_hierarchy(thread_xml)

    dev = _StackedGmailDevice()
    provider = OnTabletOtpProvider(
        dev,  # type: ignore[arg-type]
        helper_package=GMAIL_PKG,
        target_package=FORM_PKG,
        keyword_hints=("Form Health",),
        notification_grace_seconds=0.0,
    )
    # 1st Stage B check sees only 16:30 -> MUST return None (never 111111!)
    assert provider._check_notification_shade(since_epoch_ms=int(login_start.timestamp() * 1000)) is None
    assert provider._check_helper_app_ui(requested_at=login_start) is None

    # 2nd Stage B check sees 16:37 stacked thread -> MUST pick bottom-most newest code 998877!
    found = provider._check_helper_app_ui(requested_at=login_start)
    assert found is not None
    assert found.code == "998877"

    # Also verify Google Voice SMS provider strictly rejects codes from BEFORE login start
    from rocky_core.otp.google_voice import GoogleVoiceOtpProvider

    gv = GoogleVoiceOtpProvider(keyword_hints=("verification",))
    stale_threads = [
        {"sender": "98626", "preview": "Your verification code is 222222", "timestamp": "16:35"},
        {"sender": "98626", "preview": "Your verification code is 333333", "timestamp": "Yesterday"},
        {"sender": "98626", "preview": "Your verification code is 444444", "timestamp": None},
    ]
    assert gv.pick_code_from_threads(stale_threads, requested_at=login_start) is None

    fresh_threads = stale_threads + [
        {"sender": "98626", "preview": "Your verification code is 776655", "timestamp": "4:37 PM"},
    ]
    gv_found = gv.pick_code_from_threads(fresh_threads, requested_at=login_start)
    assert gv_found is not None
    assert gv_found.code == "776655"


def test_gmail_stuck_in_old_thread_backs_out_and_handles_new_messages_popup() -> None:
    """If Gmail resumes inside an old email or shows a 'New messages' popup, Rocky handles both and gets the fresh code."""
    login_start = datetime(2026, 12, 20, 17, 32, 0)

    class _StuckGmailDevice:
        def __init__(self) -> None:
            self.active_pkg = FORM_PKG
            self.state = "old_thread"  # Gmail was left open inside an old email from 16:30!
            self.refreshed = False

        def shell(self, cmd: str) -> str:
            return ""

        def current_app(self) -> tuple[str | None, str | None]:
            return self.active_pkg, ".Main"

        def launch_app(self, pkg: str | None = None, *, stop_first: bool = False, wait: float = 0.0) -> None:
            del stop_first, wait
            self.active_pkg = pkg or self.active_pkg

        def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: float = 0.35) -> None:
            del x1, x2, duration
            # Pull-to-refresh swipe (downward) on inbox triggers "New messages" / fresh row!
            if self.state == "inbox_stale" and y2 > y1:
                self.refreshed = True
                self.state = "inbox_banner"

        def tap_node(self, node: UiNode, pause: float = 0.0) -> None:
            del pause
            desc_low = (node.content_desc or "").lower()
            lbl_low = (node.label or "").lower()
            if desc_low == "navigate up":
                self.state = "inbox_stale"
            elif "show" in lbl_low or "new message" in lbl_low:
                self.state = "inbox_fresh"
            elif node.short_id == "conv_new":
                self.state = "fresh_thread"

        def press_back(self, pause: float = 0.0) -> None:
            del pause
            if self.state in ("old_thread", "fresh_thread"):
                self.state = "inbox_stale"

        def dump_nodes(self) -> list[UiNode]:
            if self.state == "old_thread":
                return parse_hierarchy(
                    _xml_doc(
                        _xnode(pkg=GMAIL_PKG, cls="android.widget.ImageButton", rid="up_btn", desc="Navigate up", clickable=True, bounds="[0,40][96,136]")
                        + _xnode(pkg=GMAIL_PKG, rid="subject_and_folder_view", text="Your Form Health login code", bounds="[20,160][780,220]")
                        + _xnode(pkg=GMAIL_PKG, text="Form Health Notifications 16:30", bounds="[20,240][780,290]")
                        + _xnode(pkg=GMAIL_PKG, text="Your login code is 111111", bounds="[20,300][780,360]")
                    )
                )
            if self.state == "inbox_stale":
                return parse_hierarchy(
                    _xml_doc(
                        _xnode(pkg=GMAIL_PKG, cls="android.view.ViewGroup", rid="conv_old", text="Form Health Notifications | Your login code | 16:30", clickable=True, bounds="[20,200][780,310]")
                    )
                )
            if self.state == "inbox_banner":
                return parse_hierarchy(
                    _xml_doc(
                        _xnode(pkg=GMAIL_PKG, text="New messages", bounds="[40,1080][400,1140]")
                        + _xnode(pkg=GMAIL_PKG, cls="android.widget.Button", rid="snackbar_action", text="Show", clickable=True, bounds="[560,1080][760,1140]")
                        + _xnode(pkg=GMAIL_PKG, cls="android.view.ViewGroup", rid="conv_old", text="Form Health Notifications | Your login code | 16:30", clickable=True, bounds="[20,200][780,310]")
                    )
                )
            if self.state == "inbox_fresh":
                return parse_hierarchy(
                    _xml_doc(
                        _xnode(pkg=GMAIL_PKG, cls="android.view.ViewGroup", rid="conv_new", text="Form Health Notifications | Your login code | 17:33", clickable=True, bounds="[20,200][780,310]")
                        + _xnode(pkg=GMAIL_PKG, cls="android.view.ViewGroup", rid="conv_old", text="Form Health Notifications | Your login code | 16:30", clickable=True, bounds="[20,330][780,440]")
                    )
                )
            return parse_hierarchy(
                _xml_doc(
                    _xnode(pkg=GMAIL_PKG, cls="android.widget.ImageButton", rid="up_btn", desc="Navigate up", clickable=True, bounds="[0,40][96,136]")
                    + _xnode(pkg=GMAIL_PKG, text="Form Health Notifications 17:33", bounds="[20,520][780,570]")
                    + _xnode(pkg=GMAIL_PKG, text="Your login code is 554433", bounds="[20,580][780,640]")
                )
            )

    dev = _StuckGmailDevice()
    provider = OnTabletOtpProvider(
        dev,  # type: ignore[arg-type]
        helper_package=GMAIL_PKG,
        target_package=FORM_PKG,
        keyword_hints=("Form Health",),
        notification_grace_seconds=0.0,
    )
    found = provider._check_helper_app_ui(requested_at=login_start)
    assert dev.refreshed is True
    assert found is not None
    assert found.code == "554433"
