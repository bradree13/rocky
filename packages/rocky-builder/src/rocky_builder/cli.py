"""Rocky Bridge v2 CLI — Walkthrough-First Android App-to-MCP Builder (Phase 0 & Phase 1)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Literal

import questionary
import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rocky_core.adb_doctor import run_adb_doctor
from rocky_core.antigravity import check_agy_auth, replay_playbook_hybrid
from rocky_core.device import AndroidDevice, parse_hierarchy
from rocky_core.driver import RockyTabletDriver
from rocky_core.login_recipe import FieldSlot
from rocky_core.pool import list_connected_devices
from rocky_core.profiles import (
    DEFAULT_CONFIG_PATH,
    DeviceConfig,
    IdentityConfig,
    OtpChannelConfig,
    RockyUserConfig,
)
from rocky_core.viewport import app_nodes, filter_non_system_nodes

from rocky_core.playbook import parse_login_playbook
from rocky_core.library_loader import (
    find_repo_library_dir,
    list_library_bridges,
    load_bridge_module,
    resolve_bridge_dir,
)
from rocky_core.policies import DEFAULT_POLICIES_PATH, RockyPoliciesConfig, Tier2FeaturePolicy

from .codegen import StaticBridgeValidator, scaffold_tier1_bridge
from .verifier import run_bounded_repair, run_live_smoke_test

from .discovery import AppGraph, DiscoveryGuidance, FeatureCatalog, SafeAppExplorer, build_feature_catalog
from .interview import run_feature_review
from .recorder import (
    PassiveWalkthroughRecorder,
    get_login_pattern,
    prompt_login_pattern,
    prompt_observed_slots,
    synthesize_login_playbook,
)
from .redactor import LocalPhiRedactor

app = typer.Typer(
    name="rocky",
    help="Rocky Bridge v2.2 — Markdown Playbook & Antigravity Android App-to-MCP Builder.",
    no_args_is_help=True,
)
policy_app = typer.Typer(help="Inspect and configure ~/.config/rocky/policies.yaml server-side Tier 2 rules.")
app.add_typer(policy_app, name="policy")

driver_app = typer.Typer(
    name="driver",
    help="Secret-safe atomic Android tablet driver invoked by Antigravity during live replay & healing.",
    no_args_is_help=True,
)
app.add_typer(driver_app, name="driver")
console = Console(stderr=False)
err_console = Console(stderr=True)


def _resolve_target_serial(target: str | None, cfg: RockyUserConfig) -> str | None:
    if target:
        return target
    for dev in cfg.devices.values():
        if dev.role == "default" and dev.serial:
            return dev.serial
    return None


@app.command("doctor")
def cmd_doctor(
    target: str | None = typer.Option(None, "--target", help="USB serial or Wi-Fi host:port (e.g. 192.168.1.251:5555)"),
    fix: bool = typer.Option(False, "--fix", help="Attempt `adb kill-server` + reconnect if Wi-Fi ADB fails"),
) -> None:
    """Stage 0: Diagnose USB/Wi-Fi ADB connectivity, macOS Local Network locks, and tablet readiness."""
    cfg = RockyUserConfig.load()
    resolved_target = _resolve_target_serial(target, cfg)
    report = run_adb_doctor(target=resolved_target, auto_fix=fix)

    status_badge = "[bold green]READY[/bold green]" if report.ok else f"[bold red]{report.code}[/bold red]"
    table = Table(title="Rocky Bridge — Stage 0 ADB Doctor")
    table.add_column("Check", style="cyan bold")
    table.add_column("Result", style="white")
    table.add_row("Status", status_badge)
    table.add_row("ADB Binary", report.adb_path)
    table.add_row("Connected Devices", ", ".join(report.connected_devices) or "none")
    if report.selected_serial:
        table.add_row("Selected Device", f"{report.model} (Android {report.android_version}, serial={report.selected_serial})")
        table.add_row("Viewport / Clock", f"{report.resolution} ({report.clock_format})")
        table.add_row("Screen / Lock", f"{'ON' if report.screen_on else 'OFF'} / {'LOCKED' if report.locked else 'UNLOCKED'}")
        table.add_row("Foreground App", report.foreground_package or "-")
        table.add_row("Taskbar Packages", ", ".join(report.taskbar_packages) or "none")
    agy_auth = check_agy_auth()
    table.add_row(
        "Antigravity (`agy`)",
        f"[green]{agy_auth.detail}[/green]" if agy_auth.ok else f"[yellow]{agy_auth.detail}[/yellow]",
    )
    console.print(table)
    if not agy_auth.ok and agy_auth.fix_hint:
        console.print(f"[yellow]Antigravity Auth Hint:[/yellow]\n{agy_auth.fix_hint}")
    console.print(f"[bold]Summary:[/bold] {report.message}")

    if report.fix_steps:
        console.print("\n[yellow]Recommended Next Steps:[/yellow]")
        for i, step in enumerate(report.fix_steps, start=1):
            console.print(f"  {i}. {step}")

    if not report.ok:
        raise typer.Exit(code=1)


@app.command("init")
def cmd_init(
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", help="Path to rocky config.yaml"),
    identity_id: str | None = typer.Option(None, "--identity", help="Identity key (e.g. brad)"),
    display_name: str | None = typer.Option(None, "--display-name", help="Profile display name"),
    email: str | None = typer.Option(None, "--email", help="Default email / username"),
    gmail_token: str | None = typer.Option(None, "--gmail-token", help="Path to Gmail OAuth token JSON"),
    device_serial: str | None = typer.Option(None, "--serial", help="Default tablet serial or Wi-Fi host:port"),
    non_interactive: bool = typer.Option(False, "--non-interactive", help="Skip interactive prompts"),
) -> None:
    """One-time setup for shared Rocky identities, OTP channels, and default tablet."""
    cfg = RockyUserConfig.load(config_path)

    if not non_interactive:
        identity_id = identity_id or questionary.text("Identity key (e.g. brad):", default="brad").ask()
        display_name = display_name or questionary.text("Display name (for profile pickers):", default="Brad").ask()
        email = email or questionary.text("Default email / username:", default="bradree13@gmail.com").ask()
        gmail_token = gmail_token or questionary.text(
            "Optional desktop Gmail OAuth token JSON (leave blank to use 100% on-tablet Gmail app):",
            default="",
        ).ask()
        attached = [d.serial for d in list_connected_devices() if d.state == "device"]
        default_serial = device_serial or (attached[0] if attached else "192.168.1.251:5555")
        device_serial = questionary.text(
            "Default Android tablet serial or Wi-Fi IP:port:",
            default=default_serial,
        ).ask()

    identity_id = identity_id or "default"
    display_name = display_name or identity_id.title()

    cfg.otp_channels.setdefault(
        "tablet_gmail",
        OtpChannelConfig(type="tablet_app", helper_package="com.google.android.gm"),
    )
    cfg.otp_channels.setdefault(
        "tablet_google_voice",
        OtpChannelConfig(type="tablet_app", helper_package="com.google.android.apps.googlevoice"),
    )
    cfg.otp_channels.setdefault(
        "tablet_messages",
        OtpChannelConfig(type="tablet_app", helper_package="com.google.android.apps.messaging"),
    )
    email_otp_key = "tablet_gmail"
    if gmail_token and gmail_token.strip():
        email_otp_key = f"gmail_{identity_id}"
        cfg.otp_channels[email_otp_key] = OtpChannelConfig(
            type="gmail_oauth",
            email=email,
            token_path=gmail_token.strip(),
        )

    cfg.identities[identity_id] = IdentityConfig(
        display_name=display_name,
        username=email,
        email=email,
        default_email_otp=email_otp_key,
        default_sms_otp="tablet_google_voice",
    )

    if device_serial:
        cfg.devices["b_tab"] = DeviceConfig(serial=device_serial, role="default", label="Primary Tablet")

    saved = cfg.save(config_path)
    console.print(f"[green]Saved Rocky Bridge shared config to {saved}[/green]")


@app.command("watch-login")
def cmd_watch_login(
    target: str | None = typer.Option(None, "--target", help="USB serial or Wi-Fi host:port"),
    slug: str | None = typer.Option(None, "--slug", help="App bridge slug (auto-inferred if omitted)"),
    out_dir: Path | None = typer.Option(None, "--out", help="Output directory for login.md & fixtures"),
    deep_link: str | None = typer.Option(None, "--deep-link", help="Optional ACTION_VIEW deep link to open first"),
    poll_interval: float = typer.Option(0.55, "--poll", help="UI snapshot polling interval (seconds)"),
    no_touch_stream: bool = typer.Option(False, "--no-touch-stream", help="Disable adb getevent touch capture"),
    pattern: str | None = typer.Option(
        None,
        "--pattern",
        help="General login pattern (password|email_gmail|phone_gvoice|username_gvoice|pre_authenticated|custom)",
    ),
    no_agent: bool = typer.Option(False, "--no-agent", help="Synthesize login.md offline without Antigravity"),
    tier1_only: bool = typer.Option(False, "--tier1-only", help="Phase A only: skip Tier 2 gated tools"),
    model: str | None = typer.Option(None, "--model", help="Optional Antigravity model override"),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", help="Path to rocky config.yaml"),
) -> None:
    """Stage 1: Watch you sign into an Android app normally and synthesize a human-editable login.md."""
    cfg = RockyUserConfig.load(config_path)
    resolved_target = _resolve_target_serial(target, cfg)

    # Stage 0 preflight automatically!
    report = run_adb_doctor(target=resolved_target, auto_fix=True)
    if not report.ok or not report.selected_serial:
        err_console.print(f"[red]Stage 0 ADB Doctor failed ({report.code}):[/red] {report.message}")
        for i, step in enumerate(report.fix_steps, start=1):
            err_console.print(f"  {i}. {step}")
        raise typer.Exit(code=1)

    pkg = report.foreground_package or "unknown"
    # Build a smarter suggested MCP server name (avoid 1-letter suffixes like `.m` in `com.grandroundshealth.m`)
    pkg_parts = [p for p in pkg.split(".") if p and p.lower() not in {"com", "org", "net", "io", "co", "android", "app", "mobile"}]
    best_part = pkg_parts[-1] if pkg_parts else pkg
    if len(best_part) <= 2 and len(pkg_parts) >= 2:
        best_part = pkg_parts[-2]
    existing_cfg = cfg.apps.get(pkg)
    suggested_name = (
        (existing_cfg.mcp_name if existing_cfg and existing_cfg.mcp_name else None)
        or re.sub(r"[^a-z0-9-]+", "-", best_part.lower()).strip("-")
        or "custom-app"
    )
    console.print(f"[bold cyan]Detected Android APK:[/bold cyan] [bold white]{pkg}[/bold white]")
    if slug:
        raw_mcp_name = slug
    else:
        entered_name = questionary.text(
            f"Enter a name for this MCP server (saved under APK '{pkg}'):",
            default=suggested_name,
        ).ask()
        raw_mcp_name = (entered_name or suggested_name).strip()

    resolved_slug = re.sub(r"[^a-z0-9-]+", "-", raw_mcp_name.lower()).strip("-") or suggested_name
    app_label = raw_mcp_name.replace("-", " ").replace("_", " ").title()
    # Save all configuration & work artifacts keyed by canonical APK package name
    target_dir = out_dir or (Path.cwd() / ".rocky-work" / pkg)

    dev = AndroidDevice(package_name=pkg, serial=report.selected_serial)
    if deep_link:
        console.print(f"[cyan]Opening deep link {deep_link} inside {pkg}...[/cyan]")
        dev.open_url(deep_link, pkg, wait=2.5)

    known_names = [
        n
        for ident in cfg.identities.values()
        for n in (ident.display_name, ident.full_name)
        if n
    ]
    redactor = LocalPhiRedactor(known_names=known_names)

    chosen_pattern = get_login_pattern(pattern) if pattern else prompt_login_pattern(app_label)
    if chosen_pattern is None:
        err_console.print(
            f"[red]Unknown --pattern {pattern!r}.[/red] "
            "Valid: password, email_gmail, phone_gvoice, username_gvoice, pre_authenticated, custom"
        )
        raise typer.Exit(code=2)

    recorder = PassiveWalkthroughRecorder(
        dev,
        app_label=app_label,
        redactor=redactor,
        known_profile_names=known_names,
        poll_interval=poll_interval,
        enable_touch_stream=not no_touch_stream,
        on_event=lambda msg: console.print(f"[dim]{msg}[/dim]"),
    )

    if not chosen_pattern.requires_login_steps:
        console.print(
            f"[cyan]Capturing currently open authenticated screen for [bold]{app_label}[/bold] ([dim]{pkg}[/dim]) — no login steps needed...[/cyan]"
        )
        session = recorder.capture_authenticated_shell(login_pattern=chosen_pattern.pattern_id)
        console.print(
            "[bold green]Captured authenticated shell (no login steps required).[/bold green]"
        )
    else:
        console.print(
            Panel.fit(
                f"[bold cyan]Watching {app_label}[/bold cyan] ([dim]{pkg}[/dim]) on "
                f"[bold]{report.model}[/bold] ({report.resolution}, {report.clock_format})\n"
                f"[bold]Selected Direction:[/bold] {chosen_pattern.label}\n\n"
                "Go ahead and sign into the app on your tablet — Rocky will monitor every screen\n"
                "to capture extra steps (like mode toggles, popups, or additional verification).\n"
                "Passwords are masked automatically and never stored in logs or traces.\n\n"
                "[bold green]Press ENTER here once you are signed in and on the main screen.[/bold green]",
                title="Rocky Bridge — Show Me How to Sign In",
            )
        )
        session = recorder.record_until_enter()
        session.login_pattern = chosen_pattern.pattern_id
        console.print(
            f"\n[bold green]Captured {len(session.frames)} screen(s) and {len(session.actions)} sign-in action(s).[/bold green]"
        )

    clarified = prompt_observed_slots(
        session,
        slug=resolved_slug,
        user_config=cfg,
        entry_intent_url=deep_link,
        pattern=chosen_pattern,
    )
    md_path, md_text, synth_by = synthesize_login_playbook(
        session,
        slug=resolved_slug,
        clarified=clarified,
        out_dir=target_dir,
        redactor=redactor,
        pattern=chosen_pattern,
        use_agy=not no_agent,
        model=model,
        bind_config_path=config_path,
        on_progress=lambda m: console.print(f"[dim]{m}[/dim]"),
    )
    console.print(
        Panel(
            md_text.strip(),
            title=f"Generated Login Playbook ({synth_by}) — {md_path}",
            border_style="green",
        )
    )
    target_flag = f" --target {report.selected_serial}" if report.selected_serial else ""
    console.print(
        f"[bold green]Saved editable playbook to {md_path}[/bold green]\n"
        f"[dim]Review or edit {md_path} in plain English, then sign out on the tablet and verify + lock with:[/dim]\n"
        f"  [cyan]uv run rocky replay-login {md_path}{target_flag}[/cyan]"
    )


@app.command("replay-login")
def cmd_replay_login(
    playbook_path: Path = typer.Argument(
        ...,
        help="Path to login.md, app work directory, login.lock.json, or legacy login_recipe.yaml",
    ),
    target: str | None = typer.Option(None, "--target", help="USB serial or Wi-Fi host:port"),
    agent: bool = typer.Option(
        False,
        "--agent",
        "--heal",
        help="Force Antigravity direct replay on login.md and refresh login.lock.json",
    ),
    fast_only: bool = typer.Option(
        False,
        "--fast-only",
        help="Run zero-token deterministic login.lock.json only (never invoke Antigravity)",
    ),
    no_auto_otp: bool = typer.Option(False, "--no-auto-otp", help="Pause for manual OTP code instead of auto-fetch"),
    model: str | None = typer.Option(None, "--model", help="Optional Antigravity model override"),
) -> None:
    """Option B Hybrid Replay: Fast-Path login.lock.json (0 tokens) -> Antigravity Auto-Heal & Lock."""
    if agent and fast_only:
        err_console.print("[red]Cannot pass both --agent/--heal and --fast-only.[/red]")
        raise typer.Exit(code=2)

    cfg = RockyUserConfig.load()
    resolved_target = _resolve_target_serial(target, cfg)
    report = run_adb_doctor(target=resolved_target, auto_fix=True)
    if not report.ok or not report.selected_serial:
        err_console.print(f"[red]ADB Doctor failed ({report.code}):[/red] {report.message}")
        raise typer.Exit(code=1)

    mode: Literal["auto", "agent", "fast"] = "agent" if agent else ("fast" if fast_only else "auto")
    res = replay_playbook_hybrid(
        playbook_path,
        target_serial=report.selected_serial,
        mode=mode,
        no_auto_otp=no_auto_otp,
        model=model,
        on_progress=lambda m: console.print(f"[dim]{m}[/dim]"),
    )

    color = "green" if res.ok else "red"
    badge = f"{res.mode_used.upper()} {'OK' if res.ok else 'FAILED'}"
    console.print(f"[bold {color}][{badge}][/bold {color}] {res.message}")
    if res.lockfile_updated and res.lockfile_path:
        console.print(
            f"[dim]Next replay will use fast zero-token deterministic mode via {res.lockfile_path} "
            "unless login.md is edited or UI drifts.[/dim]"
        )
    if not res.ok:
        raise typer.Exit(code=1)


# ---------------------------------------------------------------------------
# Secret-safe `rocky driver` primitives invoked by Antigravity (`agy`)
# ---------------------------------------------------------------------------

def _emit_driver_json(payload: dict) -> None:
    typer.echo(json.dumps(payload, indent=2))
    if not payload.get("ok", False):
        raise typer.Exit(code=1)


@driver_app.command("inspect")
def cmd_driver_inspect(
    target: str = typer.Option(..., "--target", help="Target ADB serial"),
    trace_log: Path | None = typer.Option(None, "--trace-log", help="Optional JSONL trace log path"),
    max_elements: int = typer.Option(45, "--max-elements", help="Max elements to return"),
) -> None:
    """Inspect current tablet screen elements (compact JSON, passwords masked)."""
    drv = RockyTabletDriver(serial=target, trace_log=trace_log)
    _emit_driver_json(drv.inspect(max_elements=max_elements))


@driver_app.command("launch")
def cmd_driver_launch(
    target: str = typer.Option(..., "--target", help="Target ADB serial"),
    pkg: str = typer.Option(..., "--pkg", help="Android package name"),
    url: str | None = typer.Option(None, "--url", help="Optional deep-link URL"),
    wait: float = typer.Option(2.0, "--wait", help="Seconds to wait after launch"),
    trace_log: Path | None = typer.Option(None, "--trace-log", help="JSONL trace log path"),
) -> None:
    """Launch an Android package or ACTION_VIEW deep link."""
    drv = RockyTabletDriver(serial=target, package_name=pkg, trace_log=trace_log)
    _emit_driver_json(drv.launch(package_name=pkg, url=url, wait=wait))


@driver_app.command("tap")
def cmd_driver_tap(
    target: str = typer.Option(..., "--target", help="Target ADB serial"),
    resource_id: str | None = typer.Option(None, "--id", help="Element resource-id (short or full)"),
    content_desc: str | None = typer.Option(None, "--desc", help="Element content-desc"),
    text: str | None = typer.Option(None, "--text", help="Element text"),
    xy: str | None = typer.Option(None, "--xy", help="Fallback x,y coordinates"),
    pause: float = typer.Option(1.2, "--pause", help="Seconds to pause after tap"),
    trace_log: Path | None = typer.Option(None, "--trace-log", help="JSONL trace log path"),
) -> None:
    """Tap an element by semantic selector (or fallback x,y) and record its SelectorChain."""
    parsed_xy: tuple[int, int] | None = None
    if xy:
        parts = [p.strip() for p in xy.split(",")]
        if len(parts) != 2:
            _emit_driver_json({"ok": False, "error": f"Invalid --xy format: {xy!r}. Expected 'x,y'."})
        parsed_xy = (int(parts[0]), int(parts[1]))
    drv = RockyTabletDriver(serial=target, trace_log=trace_log)
    _emit_driver_json(
        drv.tap(
            resource_id=resource_id,
            content_desc=content_desc,
            text=text,
            xy=parsed_xy,
            pause=pause,
        )
    )


@driver_app.command("fill-slot")
def cmd_driver_fill_slot(
    target: str = typer.Option(..., "--target", help="Target ADB serial"),
    slug: str = typer.Option(..., "--slug", help="App bridge slug / MCP server name"),
    pkg: str | None = typer.Option(None, "--pkg", help="Android APK package name (config lookup key)"),
    slot: str = typer.Option(..., "--slot", help="identity.email|identity.phone|identity.username|identity.display_name|secret.password"),
    identity: str | None = typer.Option(None, "--identity", help="Named identity from config.yaml"),
    resource_id: str | None = typer.Option(None, "--id", help="Input resource-id"),
    content_desc: str | None = typer.Option(None, "--desc", help="Input content-desc"),
    text: str | None = typer.Option(None, "--text", help="Input hint/text"),
    trace_log: Path | None = typer.Option(None, "--trace-log", help="JSONL trace log path"),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", help="Path to rocky config.yaml"),
) -> None:
    """Fill an input field from shared identity/vault slot WITHOUT exposing raw values to LLM."""
    drv = RockyTabletDriver(serial=target, package_name=pkg or "", trace_log=trace_log, config_path=config_path)
    _emit_driver_json(
        drv.fill_slot(
            slot=slot,  # type: ignore[arg-type]
            slug=slug,
            identity_name=identity,
            package_name=pkg,
            resource_id=resource_id,
            content_desc=content_desc,
            text=text,
        )
    )




@driver_app.command("fill-form")
def cmd_driver_fill_form(
    target: str = typer.Option(..., "--target", help="Target ADB serial"),
    slug: str = typer.Option(..., "--slug", help="App bridge slug / MCP server name"),
    pkg: str | None = typer.Option(None, "--pkg", help="Android APK package name (config lookup key)"),
    identity: str | None = typer.Option(None, "--identity", help="Named identity from config.yaml"),
    user_slot: str | None = typer.Option(None, "--user-slot", help="identity.email|identity.username|identity.phone"),
    user_id: str | None = typer.Option(None, "--user-id", help="Username/email input resource-id"),
    user_desc: str | None = typer.Option(None, "--user-desc", help="Username/email input content-desc"),
    user_text: str | None = typer.Option(None, "--user-text", help="Username/email input text/hint"),
    fill_password: bool = typer.Option(False, "--fill-password", help="Fill secret.password from encrypted vault"),
    password_id: str | None = typer.Option(None, "--password-id", help="Password input resource-id"),
    password_desc: str | None = typer.Option(None, "--password-desc", help="Password input content-desc"),
    submit_id: str | None = typer.Option(None, "--submit-id", help="Submit button resource-id"),
    submit_desc: str | None = typer.Option(None, "--submit-desc", help="Submit button content-desc"),
    submit_text: str | None = typer.Option(None, "--submit-text", help="Submit button text"),
    wait_after: float = typer.Option(2.5, "--wait-after", help="Seconds to wait after tapping submit"),
    trace_log: Path | None = typer.Option(None, "--trace-log", help="JSONL trace log path"),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", help="Path to rocky config.yaml"),
) -> None:
    """Fill username/email + password + tap submit in ONE fast call and return updated screen."""
    drv = RockyTabletDriver(serial=target, package_name=pkg or "", trace_log=trace_log, config_path=config_path)
    _emit_driver_json(
        drv.fill_form(
            slug=slug,
            package_name=pkg,
            identity_name=identity,
            user_slot=user_slot,  # type: ignore[arg-type]
            user_id=user_id,
            user_desc=user_desc,
            user_text=user_text,
            fill_password=fill_password,
            password_id=password_id,
            password_desc=password_desc,
            submit_id=submit_id,
            submit_desc=submit_desc,
            submit_text=submit_text,
            wait_after=wait_after,
        )
    )


@driver_app.command("fetch-otp")
def cmd_driver_fetch_otp(
    target: str = typer.Option(..., "--target", help="Target ADB serial"),
    helper: str = typer.Option("com.google.android.gm", "--helper", help="On-tablet helper package (e.g. com.google.android.gm)"),
    target_pkg: str | None = typer.Option(None, "--target-pkg", help="Target app package to return to"),
    sender: str = typer.Option("", "--sender", help="Optional sender/subject hint"),
    resource_id: str | None = typer.Option(None, "--id", help="OTP input resource-id"),
    content_desc: str | None = typer.Option(None, "--desc", help="OTP input content-desc"),
    submit_id: str | None = typer.Option(None, "--submit-id", help="Verify button resource-id"),
    submit_desc: str | None = typer.Option(None, "--submit-desc", help="Verify button content-desc"),
    submit_text: str | None = typer.Option(None, "--submit-text", help="Verify button text"),
    timeout: float = typer.Option(90.0, "--timeout", help="OTP wait timeout in seconds"),
    since_epoch: float | None = typer.Option(None, "--since-epoch", help="Reject OTPs older than this Unix epoch timestamp (login start)"),
    trace_log: Path | None = typer.Option(None, "--trace-log", help="JSONL trace log path"),
) -> None:
    """Fetch OTP 100% on-tablet (Notification Shade -> Helper App) and enter/submit it."""
    drv = RockyTabletDriver(serial=target, package_name=target_pkg or "", trace_log=trace_log)
    _emit_driver_json(
        drv.fetch_otp(
            helper_package=helper,
            target_package=target_pkg,
            sender_hint=sender,
            resource_id=resource_id,
            content_desc=content_desc,
            submit_id=submit_id,
            submit_desc=submit_desc,
            submit_text=submit_text,
            timeout_s=timeout,
            since_epoch=since_epoch,
        )
    )


@driver_app.command("verify-logged-in")
def cmd_driver_verify_logged_in(
    target: str = typer.Option(..., "--target", help="Target ADB serial"),
    pkg: str = typer.Option(..., "--pkg", help="Target app package"),
    expect_id: list[str] = typer.Option([], "--expect-id", help="Expected logged-in resource-id(s)"),
    trace_log: Path | None = typer.Option(None, "--trace-log", help="JSONL trace log path"),
) -> None:
    """Verify the authenticated app shell is visible and lock authenticated_shell selectors."""
    drv = RockyTabletDriver(serial=target, package_name=pkg, trace_log=trace_log)
    _emit_driver_json(drv.verify_logged_in(package_name=pkg, expected_ids=expect_id or None))


@driver_app.command("back")
def cmd_driver_back(
    target: str = typer.Option(..., "--target", help="Target ADB serial"),
    trace_log: Path | None = typer.Option(None, "--trace-log", help="JSONL trace log path"),
) -> None:
    """Press Android Back."""
    drv = RockyTabletDriver(serial=target, trace_log=trace_log)
    _emit_driver_json(drv.back())


@driver_app.command("wait")
def cmd_driver_wait(
    target: str = typer.Option(..., "--target", help="Target ADB serial"),
    seconds: float = typer.Option(2.0, "--seconds", help="Seconds to wait"),
    trace_log: Path | None = typer.Option(None, "--trace-log", help="JSONL trace log path"),
) -> None:
    """Pause briefly while a screen loads."""
    drv = RockyTabletDriver(serial=target, trace_log=trace_log)
    _emit_driver_json(drv.wait(seconds=seconds))




def _resolve_work_dir_and_meta(
    app_ref: str | None,
    *,
    foreground_pkg: str | None,
    cfg: RockyUserConfig,
) -> tuple[Path, str, str, str]:
    """Resolve `(work_dir, package_name, mcp_name, app_label)` from a path, APK name, or foreground app."""
    if app_ref:
        p = Path(app_ref)
        if p.exists():
            work_dir = p.parent if p.is_file() else p
            md = work_dir / "login.md"
            if md.exists():
                pb = parse_login_playbook(md)
                return work_dir, pb.meta.package_name, pb.meta.mcp_name or pb.meta.slug, pb.meta.app_label
            pkg = work_dir.name
            binding = cfg.apps.get(pkg)
            mcp_name = (binding.mcp_name if binding and binding.mcp_name else None) or pkg.rsplit(".", 1)[-1]
            return work_dir, pkg, mcp_name, mcp_name.replace("-", " ").title()
        # Treat app_ref as APK package name or mcp_name
        candidate_dir = Path.cwd() / ".rocky-work" / app_ref
        if candidate_dir.exists():
            md = candidate_dir / "login.md"
            if md.exists():
                pb = parse_login_playbook(md)
                return candidate_dir, pb.meta.package_name, pb.meta.mcp_name or pb.meta.slug, pb.meta.app_label
        # Check config.yaml by APK or mcp_name
        if app_ref in cfg.apps:
            binding = cfg.apps[app_ref]
            pkg = binding.package_name or app_ref
            mcp_name = binding.mcp_name or pkg.rsplit(".", 1)[-1]
            return Path.cwd() / ".rocky-work" / pkg, pkg, mcp_name, mcp_name.replace("-", " ").title()
        for apk_key, binding in cfg.apps.items():
            if binding.mcp_name == app_ref:
                pkg = binding.package_name or apk_key
                return Path.cwd() / ".rocky-work" / pkg, pkg, app_ref, app_ref.replace("-", " ").title()
        # Fall back to treating app_ref directly as APK package name
        pkg = app_ref
        mcp_name = pkg.rsplit(".", 1)[-1]
        return Path.cwd() / ".rocky-work" / pkg, pkg, mcp_name, mcp_name.replace("-", " ").title()

    pkg = foreground_pkg or "unknown"
    work_dir = Path.cwd() / ".rocky-work" / pkg
    md = work_dir / "login.md"
    if md.exists():
        pb = parse_login_playbook(md)
        return work_dir, pb.meta.package_name, pb.meta.mcp_name or pb.meta.slug, pb.meta.app_label
    binding = cfg.apps.get(pkg)
    mcp_name = (binding.mcp_name if binding and binding.mcp_name else None) or pkg.rsplit(".", 1)[-1]
    return work_dir, pkg, mcp_name, mcp_name.replace("-", " ").title()



def _collect_discovery_guidance(
    *,
    app_label: str,
    disc_dir: Path,
    about: str | None = None,
    goals: str | None = None,
    interactive: bool = True,
) -> DiscoveryGuidance:
    """Initial Step: ask the user what the app is and what features they want supported."""
    existing_path = (disc_dir / "guidance.md") if (disc_dir / "guidance.md").is_file() else (disc_dir / "guidance.yaml")
    existing = DiscoveryGuidance.load(existing_path) if existing_path.is_file() else DiscoveryGuidance()

    if about is not None or goals is not None or not interactive:
        desc = (about if about is not None else existing.app_description).strip()
        goal_list = (
            [g.strip() for g in goals.split(",") if g.strip()]
            if goals is not None
            else list(existing.desired_features)
        )
        return DiscoveryGuidance(app_description=desc, desired_features=goal_list)

    console.print(
        Panel.fit(
            f"[bold cyan]Tell Rocky about {app_label}[/bold cyan]\n\n"
            "Give a quick description of what this app does and what features you'd like supported.\n"
            "Rocky will use this to guide its safe scan before reviewing every feature with you.",
            title="Rocky Bridge — Initial App Guidance",
        )
    )
    entered_desc = questionary.text(
        f"What is {app_label}? (1-line summary, or press Enter to skip):",
        default=existing.app_description,
    ).ask()
    entered_goals = questionary.text(
        "What features or tasks would you like supported? (comma-separated, e.g. 'check orders, add to cart, view prescriptions' — Enter for all):",
        default=", ".join(existing.desired_features),
    ).ask()
    return DiscoveryGuidance(
        app_description=(entered_desc or "").strip(),
        desired_features=[g.strip() for g in (entered_goals or "").split(",") if g.strip()],
    )


@app.command("explore")
def cmd_explore(
    app_ref: str | None = typer.Argument(
        None,
        help="APK package name, MCP server name, or .rocky-work/<apk> path (auto-detects foreground app if omitted)",
    ),
    target: str | None = typer.Option(None, "--target", help="USB serial or Wi-Fi host:port"),
    max_screens: int = typer.Option(14, "--max-screens", help="Maximum unique screens to discover"),
    max_depth: int = typer.Option(2, "--max-depth", help="Maximum read-only navigation depth"),
    max_taps: int = typer.Option(22, "--max-taps", help="Maximum safe read-only taps"),
    ensure_login: bool = typer.Option(False, "--ensure-login", help="Replay login.md before exploring"),
    about: str | None = typer.Option(None, "--about", "--app-description", help="Short description of what this app does"),
    goals: str | None = typer.Option(None, "--goals", "--want", help="Comma-separated features you want supported"),
    no_prompt: bool = typer.Option(False, "--no-prompt", help="Skip initial guidance prompts"),
    rescan: str | None = typer.Option(None, "--rescan", help="Comma-separated missing feature hints for a targeted safe rescan"),
    no_agent: bool = typer.Option(False, "--no-agent", help="Catalog features offline without Antigravity"),
    model: str | None = typer.Option(None, "--model", help="Optional Antigravity model override"),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", help="Path to rocky config.yaml"),
) -> None:
    """Stage 2: Autonomous safe read-only app discovery crawler + Two-Tier feature catalog."""
    cfg = RockyUserConfig.load(config_path)
    resolved_target = _resolve_target_serial(target, cfg)
    report = run_adb_doctor(target=resolved_target, auto_fix=True)
    if not report.ok or not report.selected_serial:
        err_console.print(f"[red]Stage 0 ADB Doctor failed ({report.code}):[/red] {report.message}")
        raise typer.Exit(code=1)

    work_dir, pkg, mcp_name, app_label = _resolve_work_dir_and_meta(
        app_ref,
        foreground_pkg=report.foreground_package,
        cfg=cfg,
    )
    login_md = work_dir / "login.md"
    if ensure_login and login_md.exists():
        console.print(f"[cyan]Ensuring {app_label} is logged in via {login_md}...[/cyan]")
        login_res = replay_playbook_hybrid(
            login_md,
            target_serial=report.selected_serial,
            mode="auto",
            model=model,
            on_progress=lambda m: console.print(f"[dim]{m}[/dim]"),
        )
        if not login_res.ok:
            err_console.print(f"[red]Pre-discovery login failed:[/red] {login_res.message}")
            raise typer.Exit(code=1)

    known_names = [
        n
        for ident in cfg.identities.values()
        for n in (ident.display_name, ident.full_name)
        if n
    ]
    redactor = LocalPhiRedactor(known_names=known_names)
    dev = AndroidDevice(package_name=pkg, serial=report.selected_serial)
    disc_dir = work_dir / "discovery"
    guidance = _collect_discovery_guidance(
        app_label=app_label,
        disc_dir=disc_dir,
        about=about,
        goals=goals,
        interactive=(not no_prompt and not (isinstance(rescan, str) and bool(rescan.strip()))),
    )

    console.print(
        Panel.fit(
            f"[bold cyan]Safe App Discovery: {app_label}[/bold cyan] ([dim]{pkg}[/dim] -> MCP `[bold]{mcp_name}[/bold]`)\n\n"
            "Discovery Firewall active: [green]Read-only navigation ONLY[/green].\n"
            "All staging buttons (Add to Cart, Save Draft) and commitment buttons (Place Order, Send, Checkout, Sign Out) are [bold red]HARD-BLOCKED[/bold red].",
            title="Rocky Bridge — Stage 2 Autonomous Safe Explorer",
        )
    )

    explorer = SafeAppExplorer(
        dev,
        package_name=pkg,
        mcp_name=mcp_name,
        app_label=app_label,
        out_dir=disc_dir,
        redactor=redactor,
        guidance=guidance,
        max_screens=max_screens,
        max_depth=max_depth,
        max_taps=max_taps,
        on_progress=lambda m: console.print(f"[dim]{m}[/dim]"),
    )
    graph_path = disc_dir / "app_graph.json"
    cat_path = disc_dir / "catalog.json"
    rescan_str = rescan if isinstance(rescan, str) else ""
    missing_hints = [h.strip() for h in rescan_str.split(",") if h.strip()]
    existing_cat = FeatureCatalog.load(cat_path) if (missing_hints and cat_path.is_file()) else None

    if missing_hints and graph_path.is_file():
        existing_graph = AppGraph.load(graph_path)
        graph = explorer.rescan_for_features(missing_hints, existing_graph=existing_graph)
    else:
        graph = explorer.explore()
        if missing_hints:
            graph = explorer.rescan_for_features(missing_hints, existing_graph=graph)

    catalog, cat_md = build_feature_catalog(
        graph,
        out_dir=disc_dir,
        use_agy=not no_agent,
        model=model,
        missing_hints=missing_hints or None,
        existing_catalog=existing_cat,
        on_progress=lambda m: console.print(f"[dim]{m}[/dim]"),
    )

    t1_cnt = sum(1 for f in catalog.features if f.runtime_tier == "tier1_safe")
    t2_cnt = sum(1 for f in catalog.features if f.runtime_tier == "tier2_gated")
    console.print(
        f"\n[bold green]Discovery complete![/bold green] "
        f"screens={len(graph.screens)}, safe_taps={graph.taps_executed}, "
        f"blocked_staging={graph.blocked_staging_count}, blocked_commit={graph.blocked_commit_count}"
    )
    console.print(
        f"[bold cyan]Cataloged {len(catalog.features)} feature(s)[/bold cyan] "
        f"(Tier 1 Safe: {t1_cnt}, Tier 2 Gated: {t2_cnt}) -> [dim]{cat_md}[/dim]\n"
        f"[dim]Next: review & approve features with:[/dim] [cyan]uv run rocky review {work_dir}[/cyan]"
    )


@app.command("review")
def cmd_review(
    app_ref: str = typer.Argument(..., help="APK package name, MCP server name, or .rocky-work/<apk> path"),
    target: str | None = typer.Option(None, "--target", help="Optional ADB target (needed only if recording Show-Me-Once flows)"),
    record_flows: bool = typer.Option(False, "--record-flows", help="Offer Show-Me-Once flow recording for approved staging/Tier 2 features"),
    non_interactive: bool = typer.Option(False, "--non-interactive", help="Auto-approve Tier 1 and skip Tier 2 without prompts"),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", help="Path to rocky config.yaml"),
    policies_path: Path = typer.Option(DEFAULT_POLICIES_PATH, "--policies", help="Path to local Tier 2 policies.yaml"),
) -> None:
    """Stage 3: Feature-by-feature Two-Tier Approval CLI (Tier 1 Safe vs. Tier 2 Human-Gated/Pre-Approved)."""
    cfg = RockyUserConfig.load(config_path)
    work_dir, pkg, _, _ = _resolve_work_dir_and_meta(app_ref, foreground_pkg=None, cfg=cfg)
    cat_path = work_dir / "discovery" / "catalog.json"
    if not cat_path.is_file():
        err_console.print(
            f"[red]No discovery catalog found at {cat_path}.[/red] Run `uv run rocky explore {app_ref}` first."
        )
        raise typer.Exit(code=1)

    catalog = FeatureCatalog.load(cat_path)
    dev: AndroidDevice | None = None
    if not non_interactive:
        resolved_target = _resolve_target_serial(target, cfg)
        report = run_adb_doctor(target=resolved_target, auto_fix=True)
        if report.ok and report.selected_serial:
            dev = AndroidDevice(package_name=pkg, serial=report.selected_serial)

    known_names = [
        n
        for ident in cfg.identities.values()
        for n in (ident.display_name, ident.full_name)
        if n
    ]
    redactor = LocalPhiRedactor(known_names=known_names)
    disc_dir = work_dir / "discovery"

    def _live_rescan(hints: list[str], cur_catalog: FeatureCatalog) -> FeatureCatalog:
        if dev is None:
            console.print("[yellow]No tablet connected for live rescan — pass `--target` to enable rescanning.[/yellow]")
            return cur_catalog
        graph_file = disc_dir / "app_graph.json"
        existing_graph = AppGraph.load(graph_file) if graph_file.is_file() else None
        explorer = SafeAppExplorer(
            dev,
            package_name=cur_catalog.package_name,
            mcp_name=cur_catalog.mcp_name,
            app_label=cur_catalog.app_label,
            out_dir=disc_dir,
            redactor=redactor,
            on_progress=lambda m: console.print(f"[dim]{m}[/dim]"),
        )
        updated_graph = explorer.rescan_for_features(hints, existing_graph=existing_graph)
        new_cat, _ = build_feature_catalog(
            updated_graph,
            out_dir=disc_dir,
            use_agy=True,
            missing_hints=hints,
            existing_catalog=cur_catalog,
            on_progress=lambda m: console.print(f"[dim]{m}[/dim]"),
        )
        return new_cat

    graph_file = disc_dir / "app_graph.json"
    loaded_graph = AppGraph.load(graph_file) if graph_file.is_file() else None
    plan, spec_md_path = run_feature_review(
        catalog,
        out_dir=work_dir,
        graph=loaded_graph,
        policies_path=policies_path,
        device=dev,
        redactor=redactor,
        rescan_fn=_live_rescan if dev is not None else None,
        record_flows=record_flows,
        non_interactive=non_interactive,
        console=console,
    )
    console.print(
        f"\n[bold green]Saved Editable MCP Server Spec (`mcp_spec.md`)![/bold green] "
        f"Tier 1={len(plan.tier1_features)}, Tier 2={len(plan.tier2_features)}, "
        f"Forbidden={len(plan.forbidden_features)}, Skipped={len(plan.skipped_feature_ids)}"
    )
    console.print(
        f"[cyan]Review or edit:[/cyan] {spec_md_path}\n"
        f"[dim]The builder agent reads `mcp_spec.md` directly to implement your MCP server. "
        f"Local agent policies saved at: {policies_path}[/dim]"
    )


@app.command("discover")
def cmd_discover(
    app_ref: str | None = typer.Argument(
        None,
        help="APK package name, MCP server name, or .rocky-work/<apk> path (auto-detects foreground app if omitted)",
    ),
    target: str | None = typer.Option(None, "--target", help="USB serial or Wi-Fi host:port"),
    max_screens: int = typer.Option(14, "--max-screens", help="Maximum unique screens to discover"),
    max_depth: int = typer.Option(2, "--max-depth", help="Maximum read-only navigation depth"),
    max_taps: int = typer.Option(22, "--max-taps", help="Maximum safe read-only taps"),
    ensure_login: bool = typer.Option(False, "--ensure-login", help="Replay login.md before exploring"),
    about: str | None = typer.Option(None, "--about", "--app-description", help="Short description of what this app does"),
    goals: str | None = typer.Option(None, "--goals", "--want", help="Comma-separated features you want supported"),
    no_prompt: bool = typer.Option(False, "--no-prompt", help="Skip initial guidance prompts"),
    record_flows: bool = typer.Option(False, "--record-flows", help="Offer Show-Me-Once flow recording for approved staging/Tier 2 features"),
    no_agent: bool = typer.Option(False, "--no-agent", help="Catalog features offline without Antigravity"),
    model: str | None = typer.Option(None, "--model", help="Optional Antigravity model override"),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", help="Path to rocky config.yaml"),
    policies_path: Path = typer.Option(DEFAULT_POLICIES_PATH, "--policies", help="Path to local Tier 2 policies.yaml"),
) -> None:
    """Stages 2 + 3 combined: Safely discover app features on the tablet, then review & approve Tier 1 / Tier 2."""
    cfg = RockyUserConfig.load(config_path)
    resolved_target = _resolve_target_serial(target, cfg)
    report = run_adb_doctor(target=resolved_target, auto_fix=True)
    if not report.ok or not report.selected_serial:
        err_console.print(f"[red]Stage 0 ADB Doctor failed ({report.code}):[/red] {report.message}")
        raise typer.Exit(code=1)

    work_dir, pkg, mcp_name, app_label = _resolve_work_dir_and_meta(
        app_ref,
        foreground_pkg=report.foreground_package,
        cfg=cfg,
    )
    cmd_explore(
        app_ref=str(work_dir),
        target=report.selected_serial,
        max_screens=max_screens,
        max_depth=max_depth,
        max_taps=max_taps,
        ensure_login=ensure_login,
        about=about,
        goals=goals,
        no_prompt=no_prompt,
        rescan=None,
        no_agent=no_agent,
        model=model,
        config_path=config_path,
    )
    cmd_review(
        app_ref=str(work_dir),
        target=report.selected_serial,
        record_flows=record_flows,
        non_interactive=False,
        config_path=config_path,
        policies_path=policies_path,
    )




def _resolve_spec_md_path(app_ref: str, cfg: RockyUserConfig) -> Path:
    p = Path(app_ref)
    if p.is_file():
        return p
    if p.is_dir() and (p / "mcp_spec.md").is_file():
        return p / "mcp_spec.md"
    work_dir, _, _, _ = _resolve_work_dir_and_meta(app_ref, foreground_pkg=None, cfg=cfg)
    cand = work_dir / "mcp_spec.md"
    if cand.is_file():
        return cand
    raise FileNotFoundError(
        f"No mcp_spec.md found for {app_ref!r} (checked {cand}). Run `uv run rocky discover` first."
    )


@app.command("build")
def cmd_build(
    app_ref: str = typer.Argument(
        ...,
        help="Path to mcp_spec.md, .rocky-work/<apk>, APK package name, or MCP server name",
    ),
    library_dir: Path | None = typer.Option(None, "--library-dir", help="Target Rocky library/ directory"),
    tier1_only: bool = typer.Option(False, "--tier1-only", help="Phase A only: skip Tier 2 gated tools"),
    refine: bool = typer.Option(False, "--refine", help="Use Antigravity to refine domain-specific parsers in tier1_safe.py"),
    no_agent: bool = typer.Option(False, "--no-agent", help="Disable Antigravity refinement and auto-repair"),
    smoke: bool = typer.Option(False, "--smoke", help="Also run live read-only smoke test on the connected tablet"),
    target: str | None = typer.Option(None, "--target", help="USB serial or Wi-Fi host:port (for --smoke)"),
    model: str | None = typer.Option(None, "--model", help="Optional Antigravity model override"),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", help="Path to rocky config.yaml"),
) -> None:
    """Stage 4 (Build Phase A+B): Generate, validate, test, and register a Tier 1 + Tier 2 Gated MCP server from mcp_spec.md."""
    cfg = RockyUserConfig.load(config_path)
    try:
        spec_md = _resolve_spec_md_path(app_ref, cfg)
    except FileNotFoundError as exc:
        err_console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1)

    target_lib = library_dir or find_repo_library_dir()
    phase_txt = "Tier 1 (Phase A)" if tier1_only else "Tier 1 + Tier 2 Gated (Phase B)"
    console.print(f"[cyan]Building {phase_txt} MCP bridge from[/cyan] {spec_md} -> [bold]{target_lib}[/bold]")

    scaffold_res = scaffold_tier1_bridge(
        spec_md,
        library_dir=target_lib,
        include_tier2=not tier1_only,
        use_agy_refine=(refine and not no_agent),
        model=model,
        on_progress=lambda m: console.print(f"[dim]{m}[/dim]"),
    )
    console.print(
        f"[green]Scaffolded[/green] `{scaffold_res.mcp_name}` ({scaffold_res.apk_package}) -> "
        f"{scaffold_res.bridge_dir} "
        f"(tier1_tools={len(scaffold_res.tier1_tools)}, tier2_gated={len(scaffold_res.tier2_tools)}, forbidden_excluded={len(scaffold_res.skipped_forbidden)}, "
        f"fixtures={scaffold_res.fixtures_copied}, loc={scaffold_res.total_python_loc})"
    )

    verify_res = run_bounded_repair(
        scaffold_res.bridge_dir,
        max_iterations=3,
        allow_agy_repair=not no_agent,
        model=model,
        on_progress=lambda m: console.print(f"[dim]{m}[/dim]"),
    )
    if not verify_res.ok:
        err_console.print(
            f"[red]Build verification FAILED after {verify_res.iterations_used} iteration(s).[/red]"
        )
        for issue in verify_res.validation.errors:
            err_console.print(f"  - [{issue.code}] {issue.file}:{issue.line or '?'}: {issue.message}")
        if not verify_res.pytest_ok:
            err_console.print(verify_res.pytest_output[-1500:])
        raise typer.Exit(code=1)

    console.print(
        f"[bold green]Static AST + Flat-Schema + Golden Pytest PASSED![/bold green] "
        f"(tools={len(verify_res.validation.registered_tools)}, loc={verify_res.validation.total_loc}, "
        f"iterations={verify_res.iterations_used})"
    )

    if smoke:
        resolved_target = _resolve_target_serial(target, cfg)
        report = run_adb_doctor(target=resolved_target, auto_fix=True)
        if not report.ok or not report.selected_serial:
            err_console.print(f"[red]Smoke test ADB Doctor failed ({report.code}):[/red] {report.message}")
            raise typer.Exit(code=1)
        console.print(f"[cyan]Running live read-only smoke test on {report.selected_serial}...[/cyan]")
        smoke_res = run_live_smoke_test(scaffold_res.bridge_dir, serial=report.selected_serial)
        for item in smoke_res.results:
            badge = "[green]PASS[/green]" if item.ok else "[red]FAIL[/red]"
            console.print(f"  {badge} {item.tool_name}: [dim]{item.summary}[/dim]")
        if not smoke_res.ok:
            raise typer.Exit(code=1)

    console.print(
        f"\n[bold cyan]Bridge registered in {target_lib / 'index.yaml'}![/bold cyan]\n"
        f"Run over MCP stdio with: [green]uv run rocky serve {scaffold_res.mcp_name}[/green]"
    )


@app.command("list")
def cmd_list(
    library_dir: Path | None = typer.Option(None, "--library-dir", help="Optional Rocky library/ directory"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON (including policies) for Gotabot UI"),
) -> None:
    """List all registered MCP bridges in the Rocky Bridge library catalog."""
    entries = list_library_bridges(library_dir=library_dir)
    if as_json:
        pol_cfg = RockyPoliciesConfig.load()
        repo_lib = (library_dir or find_repo_library_dir()).resolve()
        out = {
            "library_dir": str(repo_lib),
            "default_tier2_mode": pol_cfg.default_tier2_mode,
            "bridges": [
                {
                    **e.model_dump(exclude_none=True),
                    "policies": {
                        fid: fpol.model_dump(exclude_none=True)
                        for fid, fpol in (
                            pol_cfg.apps.get(e.apk_package)
                            or pol_cfg.apps.get(e.mcp_name)
                            or {}
                        ).items()
                    },
                }
                for e in entries
            ],
        }
        print(json.dumps(out, indent=2))
        return
    if not entries:
        console.print("[yellow]No MCP bridges registered yet. Run `uv run rocky build <mcp_spec.md>` first.[/yellow]")
        return
    table = Table(title="Rocky Bridge — Registered MCP Server Library")
    table.add_column("MCP Server", style="cyan bold", no_wrap=True)
    table.add_column("APK Package", style="white")
    table.add_column("Tier 1 Tools", justify="right")
    table.add_column("Tier 2 Gated", justify="right")
    table.add_column("Forbidden", justify="right")
    table.add_column("Status", style="green")
    for e in entries:
        table.add_row(
            e.mcp_name,
            e.apk_package,
            str(e.tier1_tool_count),
            str(e.tier2_tool_count),
            str(e.forbidden_count),
            e.status,
        )
    console.print(table)


@app.command("serve")
def cmd_serve(
    bridge_name: str = typer.Argument(..., help="Registered MCP server name or APK package name"),
    target: str | None = typer.Option(None, "--target", help="Optional ADB serial override"),
    library_dir: Path | None = typer.Option(None, "--library-dir", help="Optional Rocky library/ directory"),
) -> None:
    """Serve a generated Rocky Bridge MCP server over stdio (stdout strictly JSON-RPC only)."""
    bridge_dir = resolve_bridge_dir(bridge_name, library_dir=library_dir)
    if bridge_dir is None:
        err_console.print(f"[red]No registered Rocky bridge found for {bridge_name!r}.[/red]")
        raise typer.Exit(code=1)
    mod = load_bridge_module(bridge_dir)
    app_inst = mod.create_bridge_app(serial=target)
    app_inst.run_stdio()


@app.command("repair")
def cmd_repair(
    bridge_name: str = typer.Argument(..., help="Registered MCP server name, APK package, or bridge directory path"),
    library_dir: Path | None = typer.Option(None, "--library-dir", help="Optional Rocky library/ directory"),
    max_iterations: int = typer.Option(3, "--max-iterations", help="Maximum bounded repair iterations"),
    no_agent: bool = typer.Option(False, "--no-agent", help="Validate & test only without Antigravity repair"),
    model: str | None = typer.Option(None, "--model", help="Optional Antigravity model override"),
) -> None:
    """Run Static AST + Flat-Schema validation, golden pytest, and bounded 3-iteration self-repair."""
    p = Path(bridge_name)
    bridge_dir = p if (p.is_dir() and (p / "bridge.py").is_file()) else resolve_bridge_dir(bridge_name, library_dir=library_dir)
    if bridge_dir is None:
        err_console.print(f"[red]Bridge not found for {bridge_name!r}.[/red]")
        raise typer.Exit(code=1)
    res = run_bounded_repair(
        bridge_dir,
        max_iterations=max_iterations,
        allow_agy_repair=not no_agent,
        model=model,
        on_progress=lambda m: console.print(f"[dim]{m}[/dim]"),
    )
    if res.ok:
        console.print(
            f"[bold green]Bridge `{bridge_dir.name}` verified clean![/bold green] "
            f"(iterations={res.iterations_used}, tools={len(res.validation.registered_tools)})"
        )
    else:
        err_console.print(f"[red]Repair failed after {res.iterations_used} iteration(s).[/red]")
        for issue in res.validation.errors:
            err_console.print(f"  - [{issue.code}] {issue.file}:{issue.line or '?'}: {issue.message}")
        if not res.pytest_ok:
            err_console.print(res.pytest_output[-1500:])
        raise typer.Exit(code=1)


@app.command("devices")
def cmd_devices() -> None:
    """List attached USB and Wi-Fi Android devices."""
    attached = list_connected_devices()
    if not attached:
        console.print("[yellow]No Android devices detected via ADB. Try `uv run rocky doctor`.[/yellow]")
        raise typer.Exit(code=1)

    table = Table(title="Connected Android Devices")
    table.add_column("Serial", style="cyan bold")
    table.add_column("State")
    table.add_column("Model")
    for d in attached:
        table.add_row(d.serial, d.state, d.model)
    console.print(table)


@app.command("inspect")
def cmd_inspect(
    serial: str | None = typer.Option(None, "--serial", help="Target ADB device serial"),
    package: str | None = typer.Option(None, "--package", help="Filter output to one package"),
    include_system: bool = typer.Option(False, "--include-system", help="Include systemui/launcher taskbar"),
) -> None:
    """Inspect current Android screen accessibility nodes (taskbar-filtered by default)."""
    dev = AndroidDevice(package_name=package or "", serial=serial)
    pkg, act = dev.current_app()
    nodes = parse_hierarchy(dev.dump_xml())
    nodes = app_nodes(nodes, package) if package else (nodes if include_system else filter_non_system_nodes(nodes))
    console.print(f"[bold]Foreground:[/bold] {pkg}/{act}")
    for idx, n in enumerate(nodes):
        if any([n.text, n.content_desc, n.hint, n.clickable, "EditText" in n.class_name]):
            console.print(
                f"[{idx:03d}] {n.short_class} id={n.short_id!r} text={n.text!r} "
                f"desc={n.content_desc!r} click={n.clickable} pw={n.password} bounds={n.bounds}"
            )


def main() -> None:
    app()


if __name__ == "__main__":
    main()


@policy_app.command("show")
def cmd_policy_show(
    package_or_app: str | None = typer.Argument(None, help="Optional APK package or MCP name filter"),
    policies_path: Path = typer.Option(DEFAULT_POLICIES_PATH, "--policies", help="Path to policies.yaml"),
) -> None:
    """Show local server-side Tier 2 approval and pre-approval policies."""
    cfg = RockyPoliciesConfig.load(policies_path)
    console.print(f"[cyan]Policies file:[/cyan] {policies_path} (default_tier2_mode={cfg.default_tier2_mode})")
    table = Table(title="Rocky Server-Side Feature Policies")
    table.add_column("APK Package", style="cyan")
    table.add_column("Feature", style="white bold")
    table.add_column("Mode", style="green")
    table.add_column("Limits")
    rows = 0
    for pkg, feats in sorted(cfg.apps.items()):
        if package_or_app and package_or_app.lower() not in pkg.lower():
            continue
        for fid, pol in sorted(feats.items()):
            limits: list[str] = []
            if pol.max_order_total_usd is not None:
                limits.append(f"max_usd=${pol.max_order_total_usd:.2f}")
            if pol.max_executions_per_day is not None:
                limits.append(f"max_day={pol.max_executions_per_day}")
            if pol.allowed_recipients:
                limits.append(f"recipients={len(pol.allowed_recipients)}")
            table.add_row(pkg, fid, pol.mode, ", ".join(limits) or "-")
            rows += 1
    if rows == 0:
        console.print("[yellow]No app policies configured yet (fail-closed default applies).[/yellow]")
    else:
        console.print(table)


@policy_app.command("set")
def cmd_policy_set(
    apk_package: str = typer.Argument(..., help="Canonical Android APK package name (e.g. co.formhealth)"),
    feature_id: str = typer.Argument(..., help="Feature / tool name (e.g. request_medication_refill)"),
    mode: str = typer.Option(
        "require_approval_during",
        "--mode",
        help="auto_approved | require_approval_during | require_approval_prior | forbidden",
    ),
    max_usd: float | None = typer.Option(None, "--max-usd", help="Optional max_order_total_usd limit"),
    max_per_day: int | None = typer.Option(None, "--max-per-day", help="Optional max_executions_per_day limit"),
    allow_recipient: list[str] = typer.Option([], "--allow-recipient", help="Repeatable pre-approved recipient"),
    policies_path: Path = typer.Option(DEFAULT_POLICIES_PATH, "--policies", help="Path to policies.yaml"),
) -> None:
    """Set or update a server-side policy rule in ~/.config/rocky/policies.yaml."""
    timing = "none"
    if mode in ("require_approval_prior", "pre_approved_with_limits"):
        timing = "prior"
    elif mode in ("require_approval_during", "require_intervention"):
        timing = "during"
    cfg = RockyPoliciesConfig.load(policies_path)
    cfg.set_feature_policy(
        package_name=apk_package,
        feature_id=feature_id,
        policy=Tier2FeaturePolicy(
            mode=mode,  # type: ignore[arg-type]
            approval_timing=timing,  # type: ignore[arg-type]
            max_order_total_usd=max_usd,
            max_executions_per_day=max_per_day,
            allowed_recipients=list(allow_recipient),
        ),
    )
    saved = cfg.save(policies_path)
    console.print(f"[green]Updated policy[/green] {apk_package}.{feature_id} -> {mode} in {saved}")


@app.command("export-gotabot")
def cmd_export_gotabot(
    library_dir: Path | None = typer.Option(None, "--library-dir", help="Optional Rocky library/ directory"),
    target: str | None = typer.Option(None, "--target", help="Optional default ADB serial (e.g. 192.168.1.251:5555)"),
    apply: bool = typer.Option(False, "--apply", help="Merge exported MCP servers into target mcp_config.json"),
    mcp_config_path: Path = typer.Option(
        Path.home() / ".gemini" / "config" / "mcp_config.json",
        "--mcp-config",
        help="Target Gotabot/Antigravity mcp_config.json path when using --apply",
    ),
) -> None:
    """Export registered Rocky Bridge MCP servers as Gotabot/Antigravity mcp_config.json entries."""
    repo_lib = (library_dir or find_repo_library_dir()).resolve()
    repo_root = repo_lib.parent
    entries = list_library_bridges(library_dir=repo_lib)
    if not entries:
        console.print("[yellow]No registered Rocky bridges found.[/yellow]")
        raise typer.Exit(code=1)

    servers: dict[str, dict] = {}
    for e in entries:
        args = ["--directory", str(repo_root), "run", "rocky", "serve", e.mcp_name]
        if target:
            args.extend(["--target", target])
        servers[e.mcp_name] = {
            "command": "uv",
            "args": args,
        }

    payload = {"mcpServers": servers}
    if not apply:
        console.print(json.dumps(payload, indent=2))
        return

    existing: dict = {}
    if mcp_config_path.is_file():
        try:
            existing = json.loads(mcp_config_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing = {}
    mcp_servers = existing.setdefault("mcpServers", {})
    if not isinstance(mcp_servers, dict):
        mcp_servers = {}
        existing["mcpServers"] = mcp_servers
    mcp_servers.update(servers)
    mcp_config_path.parent.mkdir(parents=True, exist_ok=True)
    mcp_config_path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    console.print(
        f"[bold green]Synced {len(servers)} Rocky Bridge MCP server(s)[/bold green] into {mcp_config_path}"
    )


@app.command("web")
def cmd_web(
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host (use 0.0.0.0 for LAN access)"),
    port: int = typer.Option(8765, "--port", help="HTTP port for Rocky Studio web UI"),
    open_browser: bool = typer.Option(False, "--open", help="Open Rocky Studio in your default browser"),
    library_dir: Path | None = typer.Option(None, "--library-dir", help="Optional Rocky library/ directory"),
) -> None:
    """Launch Rocky Studio — local Web UI for MCP servers, onboarding phases, Markdown editing & live runs."""
    import threading
    import webbrowser
    import uvicorn

    from .web.server import create_web_app

    url = f"http://{host if host != '0.0.0.0' else '127.0.0.1'}:{port}"
    console.print(f"[bold cyan]Rocky Studio[/bold cyan] starting at [green]{url}[/green]")
    console.print("[dim]Press Ctrl+C to stop.[/dim]")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    asgi_app = create_web_app(library_dir=library_dir)
    uvicorn.run(asgi_app, host=host, port=port, log_level="warning")
