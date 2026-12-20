"""Rocky Bridge v2 CLI — Walkthrough-First Android App-to-MCP Builder (Phase 0 & Phase 1)."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import questionary
import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rocky_core.adb_doctor import run_adb_doctor
from rocky_core.device import AndroidDevice, parse_hierarchy
from rocky_core.login_player import LoginPlayer
from rocky_core.login_recipe import LoginRecipe
from rocky_core.pool import list_connected_devices
from rocky_core.profiles import (
    DEFAULT_CONFIG_PATH,
    DeviceConfig,
    IdentityConfig,
    OtpChannelConfig,
    RockyUserConfig,
)
from rocky_core.viewport import app_nodes, filter_non_system_nodes

from .recorder import PassiveWalkthroughRecorder, compile_login_recipe, prompt_observed_slots
from .redactor import LocalPhiRedactor

app = typer.Typer(
    name="rocky",
    help="Rocky Bridge v2 — Walkthrough-First Android App-to-MCP Builder.",
    no_args_is_help=True,
)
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
    console.print(table)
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
    out_dir: Path | None = typer.Option(None, "--out", help="Output directory for login_recipe.yaml & fixtures"),
    deep_link: str | None = typer.Option(None, "--deep-link", help="Optional ACTION_VIEW deep link to open first"),
    poll_interval: float = typer.Option(0.55, "--poll", help="UI snapshot polling interval (seconds)"),
    no_touch_stream: bool = typer.Option(False, "--no-touch-stream", help="Disable adb getevent touch capture"),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", help="Path to rocky config.yaml"),
) -> None:
    """Stage 1: Watch you sign into an Android app normally and compile a replayable login_recipe.yaml."""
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
    app_label = pkg.rsplit(".", 1)[-1].replace("_", " ").replace("-", " ").title()
    resolved_slug = slug or re.sub(r"[^a-z0-9]+", "-", app_label.lower()).strip("-") or "custom-app"
    target_dir = out_dir or (Path.cwd() / ".rocky-work" / resolved_slug)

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

    console.print(
        Panel.fit(
            f"[bold cyan]Watching {app_label}[/bold cyan] ([dim]{pkg}[/dim]) on "
            f"[bold]{report.model}[/bold] ({report.resolution}, {report.clock_format})\n\n"
            "Go ahead and sign into the app on your tablet like you normally do.\n"
            "Passwords are masked automatically and never stored in logs or traces.\n\n"
            "[bold green]Press ENTER here once you are signed in and on the main screen.[/bold green]",
            title="Rocky Bridge — Show Me How to Sign In",
        )
    )

    recorder = PassiveWalkthroughRecorder(
        dev,
        app_label=app_label,
        redactor=redactor,
        known_profile_names=known_names,
        poll_interval=poll_interval,
        enable_touch_stream=not no_touch_stream,
        on_event=lambda msg: console.print(f"[dim]{msg}[/dim]"),
    )
    session = recorder.record_until_enter()

    console.print(
        f"\n[bold green]Captured {len(session.frames)} screen(s) and {len(session.actions)} sign-in action(s).[/bold green]"
    )
    if not session.actions:
        console.print("[cyan]No login steps observed — recording authenticated shell for pre-authenticated access.[/cyan]")

    clarified = prompt_observed_slots(
        session,
        slug=resolved_slug,
        user_config=cfg,
        entry_intent_url=deep_link,
    )
    recipe = compile_login_recipe(
        session,
        slug=resolved_slug,
        clarified=clarified,
        out_dir=target_dir,
        bind_config_path=config_path,
    )
    recipe_file = target_dir / "login_recipe.yaml"
    console.print(
        f"[bold green]Compiled replayable LoginRecipe![/bold green] "
        f"steps={len(recipe.steps)}, shell_selectors={len(recipe.authenticated_shell)}"
    )
    console.print(f"[dim]Saved to {recipe_file} (verify anytime with: uv run rocky replay-login {recipe_file})[/dim]")


@app.command("replay-login")
def cmd_replay_login(
    recipe_path: Path = typer.Argument(..., help="Path to compiled login_recipe.yaml"),
    target: str | None = typer.Option(None, "--target", help="USB serial or Wi-Fi host:port"),
    no_auto_otp: bool = typer.Option(False, "--no-auto-otp", help="Pause for manual OTP code instead of auto-fetch"),
) -> None:
    """Replay and verify a compiled login_recipe.yaml on the connected tablet."""
    cfg = RockyUserConfig.load()
    resolved_target = _resolve_target_serial(target, cfg)
    report = run_adb_doctor(target=resolved_target, auto_fix=True)
    if not report.ok or not report.selected_serial:
        err_console.print(f"[red]ADB Doctor failed ({report.code}):[/red] {report.message}")
        raise typer.Exit(code=1)

    recipe = LoginRecipe.load(recipe_path)
    dev = AndroidDevice(package_name=recipe.package_name, serial=report.selected_serial)
    console.print(f"[cyan]Replaying {len(recipe.steps)} login step(s) for {recipe.app_label} ({recipe.package_name})...[/cyan]")
    player = LoginPlayer(dev, recipe, user_config=cfg, on_progress=lambda m: console.print(f"[dim]{m}[/dim]"))
    res = asyncio.run(player.replay(auto_fetch_otp=not no_auto_otp))

    color = "green" if res.status in {"logged_in", "already_logged_in"} else "yellow"
    console.print(f"[bold {color}]{res.status}:[/bold {color}] {res.message}")
    if res.recovery_hint:
        console.print(f"[dim]Hint: {res.recovery_hint}[/dim]")
    if res.status not in {"logged_in", "already_logged_in"}:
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
