"""Phase 1 tests: Show-Me-Once sign-in walkthrough -> LoginRecipe compile -> LoginPlayer replay & HITL."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from rocky_builder.recorder import (
    RecordedFrame,
    TouchEvent,
    WalkthroughSession,
    compile_login_recipe,
    correlate_touch_to_node,
    parse_getevent_calibration,
    prompt_observed_slots,
)
from rocky_builder.recorder.walkthrough import analyze_transition
from rocky_builder.redactor import LocalPhiRedactor
from rocky_core.device import UiNode, parse_hierarchy
from rocky_core.login_player import LoginPlayer
from rocky_core.login_recipe import LoginRecipe
from rocky_core.otp import OtpCode
from rocky_core.profiles import AppBindingConfig, IdentityConfig, OtpChannelConfig, RockyUserConfig
from rocky_core.secrets import LocalEncryptedVault, SecretStore

PKG = "org.dignityhealth.healthelife.chw_ca.play"


def _xml_doc(body: str) -> str:
    return f'<hierarchy rotation="0">{body}</hierarchy>'


def _xnode(
    *,
    pkg: str = PKG,
    cls: str = "android.widget.TextView",
    rid: str = "",
    text: str = "",
    desc: str = "",
    hint: str = "",
    clickable: bool = False,
    password: bool = False,
    bounds: str = "[20,120][780,180]",
) -> str:
    full_rid = f"{pkg}:id/{rid}" if rid and ":" not in rid else rid
    return (
        f'<node package="{pkg}" class="{cls}" resource-id="{full_rid}" '
        f'text="{text}" content-desc="{desc}" hint="{hint}" '
        f'clickable="{"true" if clickable else "false"}" '
        f'focusable="{"true" if clickable else "false"}" focused="false" enabled="true" '
        f'selected="false" password="{"true" if password else "false"}" scrollable="false" '
        f'bounds="{bounds}" />'
    )


def test_btab_getevent_calibration_and_touch_correlation() -> None:
    btab_getevent = """
add device 3: /dev/input/event4
  name:     "gslX680"
                0035  : value 0, min 0, max 1280, fuzz 0, flat 0, resolution 0
                0036  : value 0, min 0, max 800, fuzz 0, flat 0, resolution 0
"""
    cal = parse_getevent_calibration(btab_getevent, screen_width=800, screen_height=1280)
    assert cal is not None
    assert cal.event_device == "/dev/input/event4"
    assert cal.swap_axes is True
    px, py = cal.raw_to_screen(640, 400)
    assert px == 400 and py == 640

    nodes = parse_hierarchy(
        _xml_doc(
            _xnode(pkg="com.android.launcher3", text="Dock", clickable=True, bounds="[0,1200][800,1280]")
            + _xnode(cls="android.view.ViewGroup", rid="root_box", clickable=True, bounds="[0,0][800,1200]")
            + _xnode(cls="android.widget.Button", rid="login_button_id", text="Sign In", clickable=True, bounds="[100,500][700,600]")
        )
    )
    hit = correlate_touch_to_node(350, 550, nodes, package_name=PKG)
    assert hit is not None and hit.short_id == "login_button_id"


class _FakeLoginAppDevice:
    """Simulates a 4-screen login flow (welcome -> credentials -> 2FA OTP -> home) for LoginPlayer replay."""

    def __init__(self, *, inject_captcha: bool = False) -> None:
        self.package_name = PKG
        self.serial = "BTAB_MOCK"
        self.state = "welcome"
        self.inject_captcha = inject_captcha
        self.entered_values: dict[str, str] = {}

        taskbar = _xnode(pkg="com.android.launcher3", text="Chrome", clickable=True, bounds="[0,1210][100,1280]")
        self.screens: dict[str, str] = {
            "welcome": _xml_doc(
                taskbar
                + _xnode(cls="android.widget.Button", rid="login_button_id", text="Sign in to your account", clickable=True, bounds="[80,600][720,690]")
            ),
            "credentials": _xml_doc(
                taskbar
                + _xnode(cls="android.widget.EditText", rid="txtEmailID", hint="Email", clickable=True, bounds="[60,260][740,340]")
                + _xnode(cls="android.widget.EditText", rid="password", hint="Password", clickable=True, password=True, bounds="[60,380][740,460]")
                + _xnode(cls="android.widget.Button", rid="signIn", text="Sign In", clickable=True, bounds="[60,520][740,600]")
            ),
            "otp": _xml_doc(
                taskbar
                + _xnode(text="Enter your 6-digit verification code", bounds="[40,140][760,200]")
                + _xnode(cls="android.widget.EditText", rid="otpInput", hint="Verification code", clickable=True, bounds="[60,260][740,340]")
                + _xnode(cls="android.widget.Button", rid="verifyBtn", text="Verify", clickable=True, bounds="[60,400][740,480]")
            ),
            "captcha": _xml_doc(
                taskbar
                + _xnode(text="Verify you are human (CAPTCHA)", bounds="[40,300][760,400]")
            ),
            "home": _xml_doc(
                taskbar
                + _xnode(rid="tab-home", text="Medications", clickable=True, bounds="[20,160][380,260]")
                + _xnode(rid="tab-appts", text="Appointments", clickable=True, bounds="[400,160][760,260]")
            ),
        }

    def resolved_serial(self) -> str:
        return self.serial

    def wake_screen(self) -> None:
        return None

    def is_locked(self) -> bool:
        return False

    def current_app(self) -> tuple[str | None, str | None]:
        return PKG, ".MainActivity"

    def launch_app(self, package_name: str | None = None, *, stop_first: bool = False, wait: float = 0.0) -> None:
        del package_name, stop_first, wait

    def open_url(self, url: str, package_name: str | None = None, *, wait: float = 0.0) -> None:
        del url, package_name, wait

    def dismiss_autofill_dialog(self) -> bool:
        return False

    def dump_xml(self) -> str:
        return self.screens[self.state]

    def dump_nodes(self) -> list[UiNode]:
        return parse_hierarchy(self.dump_xml())

    def set_field_text(self, node: UiNode, value: str, *, clear_first: bool = True) -> None:
        del clear_first
        self.entered_values[node.short_id] = value

    def tap_node(self, node: UiNode, pause: float = 0.0) -> None:
        del pause
        if node.short_id == "login_button_id":
            self.state = "captcha" if self.inject_captcha else "credentials"
        elif node.short_id == "signIn":
            assert self.entered_values.get("txtEmailID") == "bradree13@gmail.com"
            assert self.entered_values.get("password") == "UltraSecret99!"
            self.state = "otp"
        elif node.short_id == "verifyBtn":
            assert self.entered_values.get("otpInput") == "232249"
            self.state = "home"

    def press_enter(self, pause: float = 0.0) -> None:
        del pause
        if self.state == "otp" and self.entered_values.get("otpInput") == "232249":
            self.state = "home"


@pytest.mark.asyncio
async def test_show_me_once_walkthrough_compile_and_replay(tmp_path: Path) -> None:
    """Full Phase 1 Exit Gate: passive sign-in observation -> zero-secret login_recipe.yaml -> live LoginPlayer replay."""
    redactor = LocalPhiRedactor(known_names=["Brad Ree", "Brad"])

    # Simulate user stepping through 4 screens on the tablet while Rocky observes passively
    s0_xml = _xml_doc(
        _xnode(cls="android.widget.Button", rid="login_button_id", text="Sign in to your account", clickable=True, bounds="[80,600][720,690]")
    )
    s1_empty_xml = _xml_doc(
        _xnode(cls="android.widget.EditText", rid="txtEmailID", hint="Email", clickable=True, bounds="[60,260][740,340]")
        + _xnode(cls="android.widget.EditText", rid="password", hint="Password", clickable=True, password=True, bounds="[60,380][740,460]")
        + _xnode(cls="android.widget.Button", rid="signIn", text="Sign In", clickable=True, bounds="[60,520][740,600]")
    )
    s1_filled_xml = _xml_doc(
        _xnode(cls="android.widget.EditText", rid="txtEmailID", text="bradree13@gmail.com", hint="Email", clickable=True, bounds="[60,260][740,340]")
        + _xnode(cls="android.widget.EditText", rid="password", text="UltraSecret99!", hint="Password", clickable=True, password=True, bounds="[60,380][740,460]")
        + _xnode(cls="android.widget.Button", rid="signIn", text="Sign In", clickable=True, bounds="[60,520][740,600]")
    )
    s2_otp_xml = _xml_doc(
        _xnode(text="Enter your 6-digit verification code", bounds="[40,140][760,200]")
        + _xnode(cls="android.widget.EditText", rid="otpInput", text="232249", hint="Verification code", clickable=True, bounds="[60,260][740,340]")
        + _xnode(cls="android.widget.Button", rid="verifyBtn", text="Verify", clickable=True, bounds="[60,400][740,480]")
    )
    s3_home_xml = _xml_doc(
        _xnode(rid="tab-home", text="Medications", clickable=True, bounds="[20,160][380,260]")
        + _xnode(rid="tab-appts", text="Appointments", clickable=True, bounds="[400,160][760,260]")
    )

    actions = []
    # Transition 0 -> 1: user tapped Sign In on welcome screen
    a1 = analyze_transition(
        prev_nodes=parse_hierarchy(s0_xml),
        cur_nodes=parse_hierarchy(s1_empty_xml),
        prev_pkg=PKG,
        cur_pkg=PKG,
        touches=[TouchEvent(x=400, y=645, timestamp=1.0)],
        step_start=1,
        frame_before_index=0,
        frame_after_index=1,
        redactor=redactor,
    )
    actions.extend(a1)

    # Transition 1 (filled) -> 2 (OTP): user entered email + password and tapped signIn
    a2 = analyze_transition(
        prev_nodes=parse_hierarchy(s1_filled_xml),
        cur_nodes=parse_hierarchy(s2_otp_xml),
        prev_pkg=PKG,
        cur_pkg=PKG,
        touches=[TouchEvent(x=400, y=560, timestamp=2.0)],
        step_start=len(actions) + 1,
        frame_before_index=1,
        frame_after_index=2,
        redactor=redactor,
    )
    actions.extend(a2)

    # Transition 2 (OTP) -> 3 (Home): user entered 6-digit OTP and tapped Verify
    a3 = analyze_transition(
        prev_nodes=parse_hierarchy(s2_otp_xml),
        cur_nodes=parse_hierarchy(s3_home_xml),
        prev_pkg=PKG,
        cur_pkg=PKG,
        touches=[TouchEvent(x=400, y=440, timestamp=3.0)],
        step_start=len(actions) + 1,
        frame_before_index=2,
        frame_after_index=3,
        redactor=redactor,
    )
    actions.extend(a3)

    frames = [
        RecordedFrame(index=i, timestamp=float(i), package_name=PKG, redacted_xml=redactor.redact_xml(x))
        for i, x in enumerate([s0_xml, s1_filled_xml, s2_otp_xml, s3_home_xml])
    ]
    session = WalkthroughSession(
        package_name=PKG,
        app_label="Dignity Health",
        frames=frames,
        actions=actions,
        observed_slots=sorted({a.slot_guess for a in actions if a.slot_guess != "unknown"}),  # type: ignore[arg-type]
    )

    assert "identity.email" in session.observed_slots
    assert "secret.password" in session.observed_slots
    assert "otp_code" in session.observed_slots

    # Post-walkthrough slot clarification using shared config & encrypted vault
    vault = LocalEncryptedVault(vault_path=tmp_path / "secrets.enc", key_path=tmp_path / ".key")
    store = SecretStore(vault=vault)
    store.store("vault:dignity-health/brad", "UltraSecret99!")

    cfg_path = tmp_path / "config.yaml"
    user_cfg = RockyUserConfig(
        otp_channels={"gmail_brad": OtpChannelConfig(type="gmail_oauth", email="bradree13@gmail.com")},
        identities={"brad": IdentityConfig(display_name="Brad", email="bradree13@gmail.com", default_email_otp="gmail_brad")},
        apps={"dignity-health": AppBindingConfig(identity="brad", password_ref="vault:dignity-health/brad")},
    )
    user_cfg.save(cfg_path)

    clarified = prompt_observed_slots(
        session,
        slug="dignity-health",
        user_config=user_cfg,
        secret_store=store,
        non_interactive=True,
        otp_sender_hint="commonspirit.org",
    )
    out_dir = tmp_path / "dignity-work"
    recipe = compile_login_recipe(
        session,
        slug="dignity-health",
        clarified=clarified,
        out_dir=out_dir,
        bind_config_path=cfg_path,
    )

    # Verify ZERO raw password leaked into login_recipe.yaml or any saved fixture!
    recipe_raw = (out_dir / "login_recipe.yaml").read_text(encoding="utf-8")
    assert "UltraSecret99!" not in recipe_raw
    assert "bradree13@gmail.com" not in recipe_raw
    for fx in (out_dir / "fixtures").glob("*.xml"):
        fx_raw = fx.read_text(encoding="utf-8")
        assert "UltraSecret99!" not in fx_raw
        assert "bradree13@gmail.com" not in fx_raw

    # Reload recipe from YAML and replay via LoginPlayer!
    reloaded = LoginRecipe.load(out_dir / "login_recipe.yaml")
    assert len(reloaded.steps) >= 3

    class _FakeOtpProvider:
        async def wait_for_code(self, *, requested_at: datetime, timeout_seconds: int = 120, poll_interval_seconds: float = 3.0) -> OtpCode:
            del requested_at, timeout_seconds, poll_interval_seconds
            return OtpCode(code="232249", source="gmail_oauth")

    dev = _FakeLoginAppDevice()
    player = LoginPlayer(
        dev,  # type: ignore[arg-type]
        reloaded,
        user_config=RockyUserConfig.load(cfg_path),
        secret_store=store,
        otp_provider=_FakeOtpProvider(),
    )
    res = await player.replay(acquire_lock=False, step_timeout=1.0)
    assert res.status == "logged_in"
    assert res.otp_source == "gmail_oauth"
    assert dev.state == "home"

    # Verify HITL CAPTCHA gate halts cleanly without bypass attempts
    captcha_dev = _FakeLoginAppDevice(inject_captcha=True)
    player_captcha = LoginPlayer(
        captcha_dev,  # type: ignore[arg-type]
        reloaded,
        user_config=RockyUserConfig.load(cfg_path),
        secret_store=store,
        otp_provider=_FakeOtpProvider(),
    )
    res_captcha = await player_captcha.replay(acquire_lock=False, step_timeout=1.0)
    assert res_captcha.status == "manual_action_required"
