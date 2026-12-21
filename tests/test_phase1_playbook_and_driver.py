"""Tests for v2.2 Option B: Markdown Playbook (`login.md`), `rocky driver` trace locking,
and Hybrid Replay (`login.lock.json` Fast-Path -> Antigravity Auto-Heal & Re-Lock)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from rocky_builder.recorder.playbook_synthesizer import synthesize_login_playbook
from rocky_builder.recorder.recipe_compiler import ClarifiedSlots
from rocky_builder.recorder.walkthrough import RecordedFrame, WalkthroughSession
from rocky_core.antigravity import HybridReplayResult, replay_playbook_hybrid
from rocky_core.models import LoginResult
from rocky_core.playbook import (
    DriverTraceEvent,
    LoginLockfile,
    LoginPlaybookMeta,
    append_driver_trace,
    build_recipe_from_driver_trace,
    create_lockfile_from_trace,
    is_lockfile_fresh,
    parse_login_playbook,
    render_login_playbook,
)
from rocky_core.selectors import Locator

FORM_PHONE_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="" resource-id="co.formhealth:id/login-phone-input" class="android.widget.EditText" package="co.formhealth" content-desc="Phone number" clickable="true" password="false" bounds="[80,500][720,600]" />
  <node index="1" text="Send Login Code" resource-id="co.formhealth:id/login-send-code-btn" class="android.view.ViewGroup" package="co.formhealth" content-desc="Send Login Code" clickable="true" password="false" bounds="[80,650][720,740]" />
  <node index="2" text="Use Email" resource-id="co.formhealth:id/login-use-email-link" class="android.widget.TextView" package="co.formhealth" content-desc="Use Email" clickable="true" password="false" bounds="[250,780][550,840]" />
</hierarchy>"""

FORM_EMAIL_FILLED_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="brad@example.com" resource-id="co.formhealth:id/login-email-input" class="android.widget.EditText" package="co.formhealth" content-desc="Email address" clickable="true" password="false" bounds="[80,500][720,600]" />
  <node index="1" text="Send Login Code" resource-id="co.formhealth:id/login-send-code-btn" class="android.view.ViewGroup" package="co.formhealth" content-desc="Send Login Code" clickable="true" password="false" bounds="[80,650][720,740]" />
  <node index="2" text="Use Phone" resource-id="co.formhealth:id/login-use-phone-link" class="android.widget.TextView" package="co.formhealth" content-desc="Use Phone" clickable="true" password="false" bounds="[250,780][550,840]" />
</hierarchy>"""

FORM_OTP_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="123456" resource-id="co.formhealth:id/login-code-input" class="android.widget.EditText" package="co.formhealth" content-desc="One-time code" clickable="true" password="false" bounds="[80,500][720,600]" />
  <node index="1" text="Verify Code" resource-id="co.formhealth:id/login-verify-code-btn" class="android.view.ViewGroup" package="co.formhealth" content-desc="Verify Code" clickable="true" password="false" bounds="[80,650][720,740]" />
</hierarchy>"""

FORM_HOME_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="Home" resource-id="co.formhealth:id/tab-home" class="android.view.ViewGroup" package="co.formhealth" content-desc="Home" clickable="true" password="false" bounds="[0,1180][200,1280]" />
  <node index="1" text="Vitals" resource-id="co.formhealth:id/tab-vitals" class="android.view.ViewGroup" package="co.formhealth" content-desc="Vitals" clickable="true" password="false" bounds="[600,1180][800,1280]" />
</hierarchy>"""


def _write_sample_playbook(tmp_path: Path) -> Path:
    meta = LoginPlaybookMeta(
        slug="formhealth",
        app_label="Form Health",
        package_name="co.formhealth",
        identity_name="brad",
        otp_helper_package="com.google.android.gm",
        otp_sender_hint="Form Health Notifications",
        authenticated_shell_ids=["tab-home", "tab-vitals"],
    )
    md = render_login_playbook(
        meta,
        logged_in_check="Tabs `tab-home` and `tab-vitals` are visible.",
        steps=[
            "If phone login is shown, tap **Use Email** (`login-use-email-link`).",
            "Enter `{{identity.email}}` into `login-email-input` and tap `login-send-code-btn`.",
            "Fetch OTP from Gmail (`com.google.android.gm`), enter into `login-code-input`, and tap `login-verify-code-btn`.",
        ],
    )
    md_path = tmp_path / "login.md"
    md_path.write_text(md, encoding="utf-8")
    return md_path


def test_playbook_roundtrip_and_trace_locking(tmp_path: Path) -> None:
    md_path = _write_sample_playbook(tmp_path)
    pb = parse_login_playbook(md_path)
    assert pb.meta.slug == "formhealth"
    assert pb.meta.otp_helper_package == "com.google.android.gm"
    assert pb.meta.authenticated_shell_ids == ["tab-home", "tab-vitals"]

    # Simulate verified `rocky driver` trace emitted by an Antigravity live run
    trace_path = tmp_path / "trace.jsonl"
    append_driver_trace(
        trace_path,
        DriverTraceEvent(
            action="tap",
            package_name="co.formhealth",
            when_screen_has=[Locator(resource_id="login-phone-input"), Locator(resource_id="login-use-email-link")],
            selector_chain=[Locator(resource_id="login-use-email-link", clickable_only=True)],
            note="Tapped 'Use Email'",
        ),
    )
    append_driver_trace(
        trace_path,
        DriverTraceEvent(
            action="fill_slot",
            package_name="co.formhealth",
            when_screen_has=[Locator(resource_id="login-email-input"), Locator(resource_id="login-send-code-btn")],
            selector_chain=[Locator(resource_id="login-email-input", clickable_only=False)],
            slot="identity.email",
        ),
    )
    append_driver_trace(
        trace_path,
        DriverTraceEvent(
            action="tap",
            package_name="co.formhealth",
            when_screen_has=[Locator(resource_id="login-email-input"), Locator(resource_id="login-send-code-btn")],
            selector_chain=[Locator(resource_id="login-send-code-btn", clickable_only=True)],
            note="Tapped 'Send Login Code'",
        ),
    )
    append_driver_trace(
        trace_path,
        DriverTraceEvent(
            action="otp_verify",
            package_name="co.formhealth",
            when_screen_has=[Locator(resource_id="login-code-input")],
            selector_chain=[Locator(resource_id="login-code-input", clickable_only=False)],
            submit_selector_chain=[Locator(resource_id="login-verify-code-btn", clickable_only=True)],
            otp_kind="tablet_app",
            otp_helper_package="com.google.android.gm",
            otp_sender_hint="Form Health Notifications",
        ),
    )
    append_driver_trace(
        trace_path,
        DriverTraceEvent(
            action="verified_shell",
            package_name="co.formhealth",
            authenticated_shell=[Locator(resource_id="tab-home"), Locator(resource_id="tab-vitals")],
        ),
    )

    lock = create_lockfile_from_trace(md_path, trace_path, verified_by="antigravity")
    lock_path = tmp_path / "login.lock.json"
    assert lock_path.exists()
    assert [s.action for s in lock.recipe.steps] == ["tap", "fill_and_submit", "otp_verify"]
    assert lock.recipe.steps[0].selector_chain[0].resource_id == "login-use-email-link"
    assert lock.recipe.steps[1].fields[0].slot == "identity.email"
    assert lock.recipe.steps[1].submit_selector_chain[0].resource_id == "login-send-code-btn"
    assert lock.recipe.steps[2].otp_helper_package == "com.google.android.gm"
    assert [l.resource_id for l in lock.recipe.authenticated_shell] == ["tab-home", "tab-vitals"]

    # Fresh lockfile check passes
    fresh, loaded, _ = is_lockfile_fresh(md_path, lock_path)
    assert fresh is True
    assert loaded is not None

    # Editing one line of login.md immediately invalidates lockfile
    md_path.write_text(md_path.read_text(encoding="utf-8") + "\n- User tweak\n", encoding="utf-8")
    fresh_after, _, reason = is_lockfile_fresh(md_path, lock_path)
    assert fresh_after is False
    assert "edited" in reason.lower()


def test_hybrid_replay_fast_path_then_auto_heal_on_edit_and_drift(tmp_path: Path) -> None:
    md_path = _write_sample_playbook(tmp_path)
    pb = parse_login_playbook(md_path)
    recipe = build_recipe_from_driver_trace(
        [
            DriverTraceEvent(
                action="tap",
                package_name="co.formhealth",
                selector_chain=[Locator(resource_id="login-use-email-link", clickable_only=True)],
            ),
            DriverTraceEvent(
                action="verified_shell",
                package_name="co.formhealth",
                authenticated_shell=[Locator(resource_id="tab-home")],
            ),
        ],
        pb,
    )
    lock_path = tmp_path / "login.lock.json"
    LoginLockfile(
        playbook_sha256=pb.sha256,
        verified_at="2026-12-20T00:00:00+00:00",
        verified_by="antigravity",
        recipe=recipe,
    ).save(lock_path)

    async def _fast_ok(*args, **kwargs) -> LoginResult:
        return LoginResult(status="logged_in", message="Fast path ok", detected_screen="authenticated_shell")

    async def _fast_drift(*args, **kwargs) -> LoginResult:
        return LoginResult(status="error", message="Selector login-use-email-link not found", detected_screen="login_phone")

    fake_agy_ok = HybridReplayResult(
        ok=True,
        mode_used="antigravity",
        message="Healed by Antigravity",
        lockfile_updated=True,
        lockfile_path=lock_path,
        steps_executed=3,
    )

    # 1. Fresh lockfile -> Fast-Path runs with 0 Antigravity calls
    with (
        patch("rocky_core.antigravity.AndroidDevice", MagicMock()),
        patch("rocky_core.antigravity.LoginPlayer.replay", side_effect=_fast_ok),
        patch("rocky_core.antigravity.run_playbook_with_agy") as mock_agy,
    ):
        res = replay_playbook_hybrid(md_path, target_serial="192.168.1.251:5555", mode="auto")
        assert res.ok is True
        assert res.mode_used == "fast_path"
        mock_agy.assert_not_called()

    # 2. Fast-Path fails (UI drift) -> Auto-escalates to Antigravity self-heal!
    with (
        patch("rocky_core.antigravity.AndroidDevice", MagicMock()),
        patch("rocky_core.antigravity.LoginPlayer.replay", side_effect=_fast_drift),
        patch("rocky_core.antigravity.run_playbook_with_agy", return_value=fake_agy_ok) as mock_agy,
    ):
        res = replay_playbook_hybrid(md_path, target_serial="192.168.1.251:5555", mode="auto")
        assert res.ok is True
        assert res.mode_used == "antigravity"
        assert res.healed_from_error is not None
        mock_agy.assert_called_once()

    # 3. User edits login.md -> --fast-only refuses cleanly without calling Antigravity
    md_path.write_text(md_path.read_text(encoding="utf-8") + "\n# edited\n", encoding="utf-8")
    with patch("rocky_core.antigravity.run_playbook_with_agy") as mock_agy:
        res = replay_playbook_hybrid(md_path, target_serial="192.168.1.251:5555", mode="fast")
        assert res.ok is False
        assert "edited" in res.message.lower()
        mock_agy.assert_not_called()


def test_offline_playbook_synthesizer_catches_use_email_toggle(tmp_path: Path) -> None:
    session = WalkthroughSession(
        app_label="Form Health",
        package_name="co.formhealth",
        frames=[
            RecordedFrame(index=0, timestamp=1.0, package_name="co.formhealth", activity=".Main", redacted_xml=FORM_PHONE_XML),
            RecordedFrame(index=1, timestamp=2.0, package_name="co.formhealth", activity=".Main", redacted_xml=FORM_EMAIL_FILLED_XML),
            RecordedFrame(index=2, timestamp=3.0, package_name="co.formhealth", activity=".Main", redacted_xml=FORM_OTP_XML),
            RecordedFrame(index=3, timestamp=4.0, package_name="co.formhealth", activity=".Main", redacted_xml=FORM_HOME_XML),
        ],
        observed_otp_helper_package="com.google.android.gm",
    )
    clarified = ClarifiedSlots(
        identity_name="brad",
        otp_helper_package="com.google.android.gm",
        otp_sender_hint="Form Health Notifications",
    )
    md_path, md_text, synth_by = synthesize_login_playbook(
        session,
        slug="formhealth",
        clarified=clarified,
        out_dir=tmp_path / "formhealth",
        use_agy=False,
    )
    assert synth_by == "deterministic"
    assert md_path.exists()
    assert "login-use-email-link" in md_text
    assert "{{identity.email}}" in md_text
    assert "com.google.android.gm" in md_text
    assert "brad@example.com" not in md_text  # PII masked!


def test_upfront_login_patterns_guide_clarification_and_playbook(tmp_path: Path) -> None:
    from rocky_builder.recorder import LOGIN_PATTERNS, prompt_observed_slots

    # 1. Option 5: pre_authenticated -> zero login steps, instant authenticated shell
    pre_session = WalkthroughSession(
        app_label="Home App",
        package_name="com.example.home",
        frames=[
            RecordedFrame(index=0, timestamp=1.0, package_name="com.example.home", activity=".Main", redacted_xml=FORM_HOME_XML),
        ],
        login_pattern="pre_authenticated",
    )
    pre_pat = LOGIN_PATTERNS["pre_authenticated"]
    clarified_pre = prompt_observed_slots(pre_session, slug="home", non_interactive=True, pattern=pre_pat)
    assert clarified_pre.otp_kind == "none"
    md_path, md_text, synth_by = synthesize_login_playbook(
        pre_session,
        slug="home",
        clarified=clarified_pre,
        out_dir=tmp_path / "home",
        pattern=pre_pat,
        use_agy=True,  # still instant deterministic because pre_authenticated requires no login steps
    )
    assert synth_by == "deterministic"
    assert "login_pattern: pre_authenticated" in md_text
    assert "already authenticated" in md_text.lower()

    # 2. Option 4: username_gvoice -> binds Google Voice helper & uses {{identity.username}}
    generic_user_xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="brad_user" resource-id="com.example.portal:id/account-input" class="android.widget.EditText" package="com.example.portal" content-desc="Account" clickable="true" password="false" bounds="[80,500][720,600]" />
  <node index="1" text="Continue" resource-id="com.example.portal:id/continue-btn" class="android.widget.Button" package="com.example.portal" content-desc="Continue" clickable="true" password="false" bounds="[80,650][720,740]" />
</hierarchy>"""
    gv_session = WalkthroughSession(
        app_label="Portal",
        package_name="com.example.portal",
        frames=[
            RecordedFrame(index=0, timestamp=1.0, package_name="com.example.portal", activity=".Login", redacted_xml=generic_user_xml),
            RecordedFrame(index=1, timestamp=2.0, package_name="com.example.portal", activity=".Home", redacted_xml=FORM_HOME_XML),
        ],
        login_pattern="username_gvoice",
    )
    gv_pat = LOGIN_PATTERNS["username_gvoice"]
    clarified_gv = prompt_observed_slots(gv_session, slug="portal", non_interactive=True, pattern=gv_pat)
    assert clarified_gv.otp_kind == "tablet_app"
    assert clarified_gv.otp_helper_package == "com.google.android.apps.googlevoice"
    _, gv_md, _ = synthesize_login_playbook(
        gv_session,
        slug="portal",
        clarified=clarified_gv,
        out_dir=tmp_path / "portal",
        pattern=gv_pat,
        use_agy=False,
    )
    assert "login_pattern: username_gvoice" in gv_md
    assert "otp_helper_package: com.google.android.apps.googlevoice" in gv_md
    assert "{{identity.username}}" in gv_md


def test_rocky_tablet_driver_fetch_otp_uses_otp_code_and_records_trace(tmp_path: Path) -> None:
    from rocky_core.device import parse_hierarchy
    from rocky_core.driver import RockyTabletDriver
    from rocky_core.otp.base import OtpCode

    trace_path = tmp_path / "driver_trace.jsonl"
    otp_nodes = parse_hierarchy(FORM_OTP_XML)
    home_nodes = parse_hierarchy(FORM_HOME_XML)

    fake_dev = MagicMock()
    fake_dev.current_app.return_value = ("co.formhealth", ".Main")
    fake_dev.dump_nodes.side_effect = [otp_nodes, otp_nodes, otp_nodes, home_nodes]

    with (
        patch("rocky_core.driver.AndroidDevice", return_value=fake_dev),
        patch(
            "rocky_core.driver.OnTabletOtpProvider.wait_for_code_sync",
            return_value=OtpCode(code="847291", source="tablet_notification:com.google.android.gm"),
        ),
    ):
        drv = RockyTabletDriver(serial="192.168.1.251:5555", package_name="co.formhealth", trace_log=trace_path)
        res = drv.fetch_otp(
            helper_package="com.google.android.gm",
            target_package="co.formhealth",
            sender_hint="Form Health Notifications",
            resource_id="login-code-input",
            submit_id="login-verify-code-btn",
        )
        assert res["ok"] is True
        assert res["code_length"] == 6
        assert res["submitted"] is True
        fake_dev.set_field_text.assert_called_once()
        assert fake_dev.set_field_text.call_args.args[1] == "847291"

        v_res = drv.verify_logged_in(package_name="co.formhealth", expected_ids=["tab-home", "tab-vitals"])
        assert v_res["ok"] is True

    # Verify JSONL trace recorded both otp_verify and verified_shell cleanly
    from rocky_core.playbook import load_driver_trace
    events = load_driver_trace(trace_path)
    assert [e.action for e in events] == ["otp_verify", "verified_shell"]
    assert events[0].submit_selector_chain[0].resource_id == "login-verify-code-btn"


def test_password_pattern_prompts_and_saves_both_username_and_password(tmp_path: Path) -> None:
    from rocky_builder.recorder import LOGIN_PATTERNS, prompt_observed_slots
    from rocky_core.profiles import IdentityConfig, RockyUserConfig
    from rocky_core.secrets import LocalEncryptedVault, SecretStore

    cfg_path = tmp_path / "config.yaml"
    cfg = RockyUserConfig(identities={"brad": IdentityConfig(display_name="Brad", username="brad@default.com", email="brad@default.com")})
    cfg.save(cfg_path)

    vault = LocalEncryptedVault(vault_path=tmp_path / "secrets.enc", key_path=tmp_path / ".vault.key")
    store = SecretStore(vault=vault)

    session = WalkthroughSession(
        app_label="PortalApp",
        package_name="com.example.portal",
        frames=[
            RecordedFrame(index=0, timestamp=1.0, package_name="com.example.portal", activity=".Main", redacted_xml=FORM_HOME_XML),
        ],
        login_pattern="password",
    )

    fake_text = MagicMock()
    fake_text.ask.return_value = "custom_portal_user@work.com"
    fake_pw = MagicMock()
    fake_pw.ask.return_value = "SuperSecret!123"

    with (
        patch("rocky_builder.recorder.recipe_compiler.questionary.text", return_value=fake_text) as mock_text,
        patch("rocky_builder.recorder.recipe_compiler.questionary.password", return_value=fake_pw) as mock_pw,
    ):
        clarified = prompt_observed_slots(
            session,
            slug="portalapp",
            user_config=cfg,
            secret_store=store,
            non_interactive=False,
            pattern=LOGIN_PATTERNS["password"],
        )

    mock_text.assert_called_once()
    mock_pw.assert_called_once()
    assert clarified.app_username == "custom_portal_user@work.com"
    assert clarified.app_email == "custom_portal_user@work.com"
    assert clarified.password_secret_ref == "vault:com.example.portal/brad"
    assert store.resolve("vault:com.example.portal/brad") == "SuperSecret!123"

    # Synthesize playbook and verify config.yaml persisted BOTH username/email and password_ref (zero raw password!)
    md_path, md_text, _ = synthesize_login_playbook(
        session,
        slug="portalapp",
        clarified=clarified,
        out_dir=tmp_path / "portalapp",
        pattern=LOGIN_PATTERNS["password"],
        use_agy=False,
        bind_config_path=cfg_path,
    )
    assert "SuperSecret!123" not in md_text
    assert "SuperSecret!123" not in cfg_path.read_text(encoding="utf-8")
    reloaded = RockyUserConfig.load(cfg_path)
    assert reloaded.apps["com.example.portal"].mcp_name == "portalapp"
    assert reloaded.apps["com.example.portal"].package_name == "com.example.portal"
    assert reloaded.apps["com.example.portal"].username == "custom_portal_user@work.com"
    assert reloaded.apps["com.example.portal"].email == "custom_portal_user@work.com"
    assert reloaded.apps["com.example.portal"].password_ref == "vault:com.example.portal/brad"


def test_driver_fill_form_completes_username_password_submit_in_one_call(tmp_path: Path) -> None:
    from rocky_core.device import parse_hierarchy
    from rocky_core.driver import RockyTabletDriver
    from rocky_core.playbook import create_lockfile_from_trace
    from rocky_core.profiles import AppBindingConfig, IdentityConfig, RockyUserConfig
    from rocky_core.secrets import LocalEncryptedVault, SecretStore

    cfg_path = tmp_path / "config.yaml"
    vault = LocalEncryptedVault(vault_path=tmp_path / "secrets.enc", key_path=tmp_path / ".vault.key")
    store = SecretStore(vault=vault)
    store.store("vault:com.example.auth/brad", "MyPass!99")

    cfg = RockyUserConfig(
        identities={"brad": IdentityConfig(display_name="Brad", username="brad@example.com", email="brad@example.com")},
        apps={
            "com.example.auth": AppBindingConfig(
                mcp_name="example-auth",
                package_name="com.example.auth",
                identity="brad",
                password_ref="vault:com.example.auth/brad",
            )
        },
    )
    cfg.save(cfg_path)

    login_form_xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="" resource-id="com.example.auth:id/email_in" class="android.widget.EditText" package="com.example.auth" content-desc="Email" clickable="true" password="false" bounds="[80,300][720,380]" />
  <node index="1" text="" resource-id="com.example.auth:id/pass_in" class="android.widget.EditText" package="com.example.auth" content-desc="Password" clickable="true" password="true" bounds="[80,420][720,500]" />
  <node index="2" text="Log in" resource-id="com.example.auth:id/btn_login" class="android.widget.Button" package="com.example.auth" content-desc="Log in" clickable="true" password="false" bounds="[80,560][720,640]" />
</hierarchy>"""

    form_nodes = parse_hierarchy(login_form_xml)
    home_nodes = parse_hierarchy(FORM_HOME_XML.replace("co.formhealth", "com.example.auth"))

    fake_dev = MagicMock()
    fake_dev.current_app.return_value = ("com.example.auth", ".Login")
    fake_dev.dump_nodes.side_effect = [form_nodes, form_nodes, form_nodes, home_nodes, home_nodes]

    trace_path = tmp_path / "trace.jsonl"
    with (
        patch("rocky_core.driver.AndroidDevice", return_value=fake_dev),
        patch("rocky_core.driver.SecretStore", return_value=store),
    ):
        drv = RockyTabletDriver(
            serial="192.168.1.251:5555",
            package_name="com.example.auth",
            trace_log=trace_path,
            config_path=cfg_path,
        )
        res = drv.fill_form(
            slug="example-auth",
            package_name="com.example.auth",
            identity_name="brad",
            user_slot="identity.email",
            user_id="email_in",
            fill_password=True,
            password_id="pass_in",
            submit_text="Log in",
            wait_after=0.0,
        )
        assert res["ok"] is True
        assert res["actions_done"] == ["filled:identity.email", "filled:secret.password", "tapped:btn_login"]
        assert "screen" in res  # post-action screen auto-returned (no extra inspect turn!)
        assert drv.verify_logged_in(package_name="com.example.auth", expected_ids=["tab-home"])["ok"] is True

    md_path = tmp_path / "login.md"
    md_path.write_text(
        render_login_playbook(
            LoginPlaybookMeta(
                slug="example-auth",
                mcp_name="example-auth",
                app_label="Example Auth",
                package_name="com.example.auth",
                identity_name="brad",
                authenticated_shell_ids=["tab-home"],
            ),
            logged_in_check="tab-home visible",
            steps=["Fill email and password and tap Log in."],
        ),
        encoding="utf-8",
    )
    lock = create_lockfile_from_trace(md_path, trace_path, verified_by="antigravity")
    assert len(lock.recipe.steps) == 1
    assert lock.recipe.steps[0].action == "fill_and_submit"
    assert [f.slot for f in lock.recipe.steps[0].fields] == ["identity.email", "secret.password"]
    assert lock.recipe.steps[0].submit_selector_chain[0].resource_id == "btn_login"


def test_capture_authenticated_shell_pre_authenticated_no_crash() -> None:
    from rocky_builder.recorder import PassiveWalkthroughRecorder

    fake_dev = MagicMock()
    fake_dev.package_name = "com.example.alreadysignedin"
    fake_dev.current_app.return_value = ("com.example.alreadysignedin", ".Main")
    fake_dev.dump_xml.return_value = FORM_HOME_XML.replace("co.formhealth", "com.example.alreadysignedin")

    rec = PassiveWalkthroughRecorder(fake_dev, app_label="Already Signed In", enable_touch_stream=False)
    session = rec.capture_authenticated_shell(login_pattern="pre_authenticated")
    assert session.package_name == "com.example.alreadysignedin"
    assert session.login_pattern == "pre_authenticated"
    assert len(session.frames) == 1
    assert session.actions == []
