"""Rocky Bridge CLI (`rocky init | list | devices | inspect | enable | serve | index`)."""

from __future__ import annotations

import re
from pathlib import Path

import questionary
import typer
from rich.console import Console
from rich.table import Table
from rocky_core.device import AndroidDevice, parse_hierarchy
from rocky_core.gateway import build_multi_app_gateway, build_single_bridge_server
from rocky_core.library_loader import discover_bridges, rebuild_library_index
from rocky_core.pool import list_connected_devices
from rocky_core.profiles import (
    DEFAULT_CONFIG_PATH,
    AppBindingConfig,
    DeviceConfig,
    IdentityConfig,
    OtpChannelConfig,
    RockyUserConfig,
)
from rocky_core.secrets import SecretStore
from rocky_core.viewport import app_nodes, filter_non_system_nodes

from .auth_interview import capture_auth_trace, run_auth_interview
from .codegen import StaticBridgeValidator, generate_bridge
from .explorer import AppGraph, ExplorerConfig, LocalPhiRedactor, SafeAppExplorer
from .planner import propose_features, select_features_interactive
from .profiler import profile_foreground_app
from .registry import DEFAULT_MCP_CONFIG_PATH, register_bridge_in_mcp_config
from .verifier import generate_golden_tests, repair_bridge, run_offline_pytest

app = typer.Typer(
    name="rocky",
    help="Rocky Bridge — Android App-to-MCP Builder, Runtime & Library CLI.",
    no_args_is_help=True,
)
console = Console(stderr=False)
err_console = Console(stderr=True)


@app.command("list")
def cmd_list() -> None:
    """List all Android app bridges available in rocky/library/ and local user overlay."""
    bridges = discover_bridges()
    table = Table(title="Rocky Bridge App Library")
    table.add_column("Slug", style="cyan bold")
    table.add_column("App", style="white")
    table.add_column("MCP Server", style="green")
    table.add_column("Auth / OTP", style="yellow")
    table.add_column("Stack", style="magenta")
    table.add_column("Tools", justify="right")
    table.add_column("Source", style="dim")

    for slug, b in bridges.items():
        s = b.spec
        auth_summary = f"{s.auth_archetype}" + (f" ({s.otp_kind})" if s.otp_kind != "none" else "")
        table.add_row(
            slug,
            s.display_name,
            s.mcp_server_name,
            auth_summary,
            s.ui_stack,
            str(len(s.tools)),
            b.source,
        )
    console.print(table)


@app.command("devices")
def cmd_devices() -> None:
    """Inspect connected Android phones and tablets over ADB (Android 16/17 safe)."""
    attached = list_connected_devices()
    if not attached:
        console.print("[yellow]No Android devices detected via ADB.[/yellow]")
        raise typer.Exit(code=1)

    table = Table(title="Connected Android Devices")
    table.add_column("Serial", style="cyan bold")
    table.add_column("State")
    table.add_column("Model")
    table.add_column("Android")
    table.add_column("Resolution")
    table.add_column("Clock")
    table.add_column("Screen / Lock")
    table.add_column("Foreground App")

    for dev_info in attached:
        if dev_info.state != "device":
            table.add_row(dev_info.serial, dev_info.state, dev_info.model, "-", "-", "-", "-", "-")
            continue
        dev = AndroidDevice(package_name="", serial=dev_info.serial)
        try:
            model = dev.get_prop("ro.product.model") or dev_info.model
            ver = dev.get_prop("ro.build.version.release") or "?"
            w, h = dev.screen_size()
            clock = dev.clock_format()
            on = "ON" if dev.is_screen_on() else "OFF"
            locked = "LOCKED" if dev.is_locked() else "UNLOCKED"
            pkg, _ = dev.current_app()
            table.add_row(
                dev_info.serial,
                "[green]device[/green]",
                model,
                ver,
                f"{w}x{h}",
                clock,
                f"{on} / {locked}",
                pkg or "-",
            )
        except Exception as exc:
            table.add_row(dev_info.serial, f"[red]error: {exc}[/red]", dev_info.model, "-", "-", "-", "-", "-")

    console.print(table)


@app.command("inspect")
def cmd_inspect(
    serial: str | None = typer.Option(None, "--serial", help="Target ADB device serial"),
    launch: str | None = typer.Option(None, "--launch", help="Package name to launch first"),
    open_url: str | None = typer.Option(None, "--open-url", help="Deep-link URL to open via ACTION_VIEW"),
    package: str | None = typer.Option(None, "--package", help="Filter output to one Android package"),
    stop_first: bool = typer.Option(False, "--stop-first", help="Force-stop package before launching"),
    nudge_webview: bool = typer.Option(False, "--nudge-webview", help="Nudge Chromium WebView tree"),
    include_system: bool = typer.Option(False, "--include-system", help="Include Android systemui/launcher taskbar"),
    include_empty: bool = typer.Option(False, "--all", help="Include empty non-clickable nodes"),
    wait: float = typer.Option(2.5, "--wait", help="Seconds to wait after launch/open-url"),
    xml_out: Path | None = typer.Option(None, "--xml-out", help="Optional path to save raw XML"),
) -> None:
    """Dump and inspect the current Android accessibility hierarchy (replaces dump_ui.py)."""
    dev = AndroidDevice(package_name=launch or package or "", serial=serial)
    if open_url:
        dev.open_url(open_url, package_name=launch or package or None, wait=wait)
    elif launch:
        dev.launch_app(launch, stop_first=stop_first, wait=wait)
    if nudge_webview:
        dev.nudge_webview()

    pkg, act = dev.current_app()
    w, h = dev.screen_size()
    xml_text = dev.dump_xml()
    if xml_out is not None:
        xml_out.write_text(xml_text, encoding="utf-8")
        console.print(f"[green]Saved raw XML to {xml_out}[/green]")

    nodes = parse_hierarchy(xml_text)
    if package:
        nodes = app_nodes(nodes, package)
    elif not include_system:
        nodes = filter_non_system_nodes(nodes)

    console.print(f"[bold]Foreground:[/bold] {pkg}/{act}  [bold]Size:[/bold] {w}x{h}  [bold]Clock:[/bold] {dev.clock_format()}")
    shown = 0
    for idx, n in enumerate(nodes):
        if not include_empty and not any([n.text, n.content_desc, n.hint, n.clickable, "EditText" in n.class_name]):
            continue
        shown += 1
        console.print(
            f"[{idx:03d}] {n.short_class} id={n.short_id!r} text={n.text!r} "
            f"desc={n.content_desc!r} click={n.clickable} sel={n.selected} bounds={n.bounds}"
        )
    console.print(f"[dim]Displayed {shown} nodes ({len(nodes)} after package/taskbar filter).[/dim]")


@app.command("init")
def cmd_init(
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", help="Path to rocky config.yaml"),
    identity_id: str | None = typer.Option(None, "--identity", help="Identity key (e.g. brad)"),
    display_name: str | None = typer.Option(None, "--display-name", help="Profile display name"),
    email: str | None = typer.Option(None, "--email", help="Default email/username"),
    gmail_token: str | None = typer.Option(None, "--gmail-token", help="Path to Gmail OAuth token JSON"),
    device_serial: str | None = typer.Option(None, "--serial", help="Default Android tablet serial"),
    non_interactive: bool = typer.Option(False, "--non-interactive", help="Skip interactive prompts"),
) -> None:
    """Initialize shared identities, OTP channels, and default tablet in ~/.config/rocky/config.yaml."""
    cfg = RockyUserConfig.load(config_path)

    if not non_interactive:
        identity_id = identity_id or questionary.text("Identity key (e.g. brad):", default="brad").ask()
        display_name = display_name or questionary.text("Display name (for profile pickers):", default="Brad").ask()
        email = email or questionary.text("Default email / username:", default="bradree13@gmail.com").ask()
        gmail_token = gmail_token or questionary.text(
            "Gmail OAuth token JSON path (blank to skip):",
            default="~/.google-mcp/tokens/bradree13.json",
        ).ask()
        attached = [d.serial for d in list_connected_devices() if d.state == "device"]
        default_serial = device_serial or (attached[0] if attached else "")
        device_serial = questionary.text(
            "Default Android tablet serial (blank for auto-detect):",
            default=default_serial,
        ).ask()

    identity_id = identity_id or "default"
    display_name = display_name or identity_id.title()

    email_otp_key: str | None = None
    if gmail_token:
        email_otp_key = f"gmail_{identity_id}"
        cfg.otp_channels[email_otp_key] = OtpChannelConfig(
            type="gmail_oauth",
            email=email,
            token_path=gmail_token,
        )

    sms_otp_key = "sms_google_voice"
    cfg.otp_channels.setdefault(
        sms_otp_key,
        OtpChannelConfig(type="rocky_bridge_sms", bridge="google-voice", supports_24h_clock=True),
    )

    cfg.identities[identity_id] = IdentityConfig(
        display_name=display_name,
        username=email,
        email=email,
        default_email_otp=email_otp_key,
        default_sms_otp=sms_otp_key,
    )

    if device_serial:
        cfg.devices["tablet_primary"] = DeviceConfig(serial=device_serial, role="default")

    saved = cfg.save(config_path)
    console.print(f"[green]Saved Rocky Bridge profile config to {saved}[/green]")


@app.command("enable")
def cmd_enable(
    slug: str = typer.Argument(..., help="Bridge slug from `rocky list`"),
    identity: str = typer.Option("brad", "--identity", help="Identity key from ~/.config/rocky/config.yaml"),
    password: str | None = typer.Option(None, "--password", help="Optional account password (stored encrypted in vault)"),
    register: bool = typer.Option(False, "--register", help="Also register into ~/.gemini/config/mcp_config.json"),
    mcp_config: Path = typer.Option(DEFAULT_MCP_CONFIG_PATH, "--mcp-config", help="Target mcp_config.json path"),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", help="Path to rocky config.yaml"),
) -> None:
    """Bind a library bridge to a shared identity and optionally register it in mcp_config.json."""
    bridges = discover_bridges()
    if slug not in bridges:
        err_console.print(f"[red]Unknown bridge '{slug}'. Run `rocky list` to view available bridges.[/red]")
        raise typer.Exit(code=1)

    bridge = bridges[slug]
    cfg = RockyUserConfig.load(config_path)
    binding = cfg.apps.get(slug, AppBindingConfig())
    binding.identity = identity

    if password is not None:
        secret_ref = f"vault:{slug}/{identity}"
        SecretStore().store(secret_ref, password)
        binding.password_ref = secret_ref
        console.print(f"[green]Stored password securely at {secret_ref}[/green]")

    cfg.apps[slug] = binding
    saved = cfg.save(config_path)
    console.print(f"[green]Bound '{slug}' -> identity '{identity}' in {saved}[/green]")

    if register:
        cfg_file, bak = register_bridge_in_mcp_config(
            server_name=bridge.spec.mcp_server_name,
            slug=slug,
            mcp_config_path=mcp_config,
        )
        msg = f"[green]Registered MCP server '{bridge.spec.mcp_server_name}' in {cfg_file}[/green]"
        if bak:
            msg += f" [dim](backup: {bak})[/dim]"
        console.print(msg)


@app.command("index")
def cmd_index() -> None:
    """Rebuild rocky/library/index.yaml from all built-in bridge spec.yaml manifests."""
    path = rebuild_library_index()
    console.print(f"[green]Updated library catalog at {path}[/green]")


@app.command("serve")
def cmd_serve(
    slug: str | None = typer.Argument(None, help="Single bridge slug to serve over stdio MCP"),
    apps: str | None = typer.Option(None, "--apps", help="Comma-separated slugs for multi-app gateway"),
) -> None:
    """Run a single Rocky Bridge MCP server or a consolidated multi-app gateway over stdio."""
    if apps:
        slugs = [s.strip() for s in apps.split(",") if s.strip()]
        server = build_multi_app_gateway(slugs)
        server.run(transport="stdio")
        return
    if not slug:
        err_console.print("[red]Provide either a bridge <slug> or --apps slug1,slug2.[/red]")
        raise typer.Exit(code=2)
    server = build_single_bridge_server(slug)
    server.run(transport="stdio")




@app.command("profile")
def cmd_profile(
    serial: str | None = typer.Option(None, "--serial", help="Target ADB device serial"),
    json_out: Path | None = typer.Option(None, "--json-out", help="Optional path to save AppProfile JSON"),
) -> None:
    """Stage 1: Profile the connected Android device and foreground application."""
    dev = AndroidDevice(package_name="", serial=serial)
    profile = profile_foreground_app(dev)

    table = Table(title=f"Rocky Stage 1 App Profile — {profile.app_label}")
    table.add_column("Field", style="cyan bold")
    table.add_column("Value", style="white")
    table.add_row("Device", f"{profile.model} (Android {profile.android_version}, serial={profile.serial})")
    table.add_row("Viewport & Clock", f"{profile.screen_width}x{profile.screen_height} ({profile.clock_format})")
    table.add_row("Package", f"{profile.package_name} (v{profile.version_name or '?'})")
    table.add_row("Activity", profile.activity or "-")
    table.add_row("UI Stack", f"{profile.ui_stack} (density={profile.accessibility_density:.2f})")
    table.add_row("Initial Screen", profile.initial_screen_kind)
    table.add_row("Tablet Banner", "YES" if profile.tablet_unsupported_banner else "no")
    table.add_row("Taskbar Packages", ", ".join(profile.taskbar_packages) or "none")
    table.add_row("Existing Library Match", profile.existing_library_match or "none (new app)")
    console.print(table)

    for warn in profile.warnings:
        console.print(f"[yellow]Warning:[/yellow] {warn}")

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(profile.model_dump_json(indent=2) + "\n", encoding="utf-8")
        console.print(f"[green]Saved AppProfile to {json_out}[/green]")


@app.command("explore")
def cmd_explore(
    serial: str | None = typer.Option(None, "--serial", help="Target ADB device serial"),
    slug: str | None = typer.Option(None, "--slug", help="App bridge slug (auto-inferred if omitted)"),
    out_dir: Path | None = typer.Option(None, "--out", help="Output directory for app_graph.json & redacted XML"),
    max_screens: int = typer.Option(25, "--max-screens", help="Max unique screens to explore"),
    max_seconds: float = typer.Option(180.0, "--max-seconds", help="Max exploration time in seconds"),
    confirm_taps: bool = typer.Option(False, "--confirm-taps", help="Paranoid mode: ask before every tap"),
    skip_auth: bool = typer.Option(False, "--skip-auth", help="Skip Stage 2 auth interview (already signed in)"),
    deep_link: str | None = typer.Option(None, "--deep-link", help="Optional ACTION_VIEW deep-link entry URL"),
) -> None:
    """Stages 1-3: Profile app, run auth interview, and execute safe read-only exploration."""
    cfg = RockyUserConfig.load()
    dev = AndroidDevice(package_name="", serial=serial)
    profile = profile_foreground_app(dev)
    dev.package_name = profile.package_name

    resolved_slug = slug or profile.app_label.lower().replace(" ", "-")
    target_dir = out_dir or (Path.cwd() / ".rocky-work" / resolved_slug)
    target_dir.mkdir(parents=True, exist_ok=True)

    console.print(
        f"[bold cyan]Profiling complete:[/bold cyan] {profile.app_label} "
        f"({profile.package_name}, stack={profile.ui_stack}, {profile.screen_width}x{profile.screen_height})"
    )
    if profile.existing_library_match:
        console.print(
            f"[yellow]Note:[/yellow] Bridge '{profile.existing_library_match}' already exists in rocky/library/."
        )

    known_names: list[str] = []
    for ident in cfg.identities.values():
        if ident.display_name:
            known_names.append(ident.display_name)
        if ident.full_name:
            known_names.append(ident.full_name)
    redactor = LocalPhiRedactor(known_names=known_names)

    entry_url = deep_link
    if not skip_auth:
        auth_spec = run_auth_interview(
            profile,
            slug=resolved_slug,
            user_config=cfg,
            entry_intent_url=deep_link,
        )
        auth_spec = capture_auth_trace(dev, auth_spec, redactor=redactor)
        entry_url = auth_spec.entry_intent_url
        (target_dir / "auth_capture.json").write_text(
            auth_spec.model_dump_json(indent=2) + "\n",
            encoding="utf-8",
        )
        console.print(f"[green]Saved redacted Stage 2 auth trace to {target_dir / 'auth_capture.json'}[/green]")

    confirm_cb = (lambda prompt: bool(questionary.confirm(prompt, default=True).ask())) if confirm_taps else None
    explorer = SafeAppExplorer(
        dev,
        profile,
        redactor=redactor,
        config=ExplorerConfig(
            max_screens=max_screens,
            max_seconds=max_seconds,
            confirm_taps=confirm_taps,
            entry_intent_url=entry_url,
        ),
        confirm_callback=confirm_cb,
    )
    graph = explorer.explore(out_dir=target_dir)

    wb_count = sum(len(s.write_boundaries) for s in graph.screens)
    console.print(
        f"[bold green]Exploration complete![/bold green] "
        f"Discovered {len(graph.screens)} screens, {len(graph.edges)} nav edges, "
        f"{wb_count} write boundaries (blocked safely). "
        f"Matched patterns: {graph.matched_patterns or ['none']}."
    )
    console.print(f"[dim]AppGraph saved to {target_dir / 'app_graph.json'}[/dim]")




@app.command("new")
def cmd_new(
    serial: str | None = typer.Option(None, "--serial", help="Target ADB device serial"),
    slug: str | None = typer.Option(None, "--slug", help="Bridge slug (auto-inferred from app label)"),
    mcp_name: str | None = typer.Option(None, "--mcp-name", help="MCP server name (defaults to slug)"),
    from_graph: Path | None = typer.Option(None, "--from-graph", help="Skip Stages 1-3 and generate from an existing app_graph.json"),
    max_screens: int = typer.Option(25, "--max-screens", help="Max unique screens to explore"),
    max_seconds: float = typer.Option(180.0, "--max-seconds", help="Max exploration wall-clock seconds"),
    confirm_taps: bool = typer.Option(False, "--confirm-taps", help="Paranoid mode: approve every tap"),
    deep_link: str | None = typer.Option(None, "--deep-link", help="Optional ACTION_VIEW deep-link URL"),
    manifest_only: bool = typer.Option(False, "--manifest-only", help="Generate pure spec.yaml bridge (0 Python)"),
    private: bool = typer.Option(False, "--private", help="Write bridge to ~/.config/rocky/library/ overlay"),
    live_verify: bool = typer.Option(False, "--live-verify", help="Run live read-only smoke test + 3-iter self-repair"),
    register: bool = typer.Option(False, "--register", help="Register generated bridge in mcp_config.json"),
    non_interactive: bool = typer.Option(False, "--non-interactive", help="Use defaults without prompts"),
    mcp_config: Path = typer.Option(DEFAULT_MCP_CONFIG_PATH, "--mcp-config", help="Target mcp_config.json path"),
    config_path: Path = typer.Option(DEFAULT_CONFIG_PATH, "--config", help="Path to rocky config.yaml"),
) -> None:
    """Stages 1-5: Connect tablet, explore app safely, select features, generate & test MCP bridge."""
    cfg = RockyUserConfig.load(config_path)
    known_names: list[str] = []
    for ident in cfg.identities.values():
        if ident.display_name:
            known_names.append(ident.display_name)
        if ident.full_name:
            known_names.append(ident.full_name)
    redactor = LocalPhiRedactor(known_names=known_names)

    dev: AndroidDevice | None = None
    auth_spec = None
    work_dir: Path | None = None

    if from_graph is not None:
        graph = AppGraph.load(from_graph)
        work_dir = from_graph.parent
        resolved_slug = slug or re.sub(r"[^a-z0-9]+", "-", graph.app_label.lower()).strip("-") or "custom-app"
        console.print(f"[cyan]Loaded AppGraph for {graph.app_label} ({len(graph.screens)} screens)[/cyan]")
    else:
        dev = AndroidDevice(package_name="", serial=serial)
        profile = profile_foreground_app(dev)
        dev.package_name = profile.package_name
        resolved_slug = slug or re.sub(r"[^a-z0-9]+", "-", profile.app_label.lower()).strip("-") or "custom-app"

        console.print(
            f"[bold cyan]Stage 1 Profile:[/bold cyan] {profile.app_label} "
            f"({profile.package_name}, stack={profile.ui_stack}, "
            f"{profile.screen_width}x{profile.screen_height}, clock={profile.clock_format})"
        )
        if profile.existing_library_match:
            console.print(
                f"[yellow]Notice:[/yellow] Bridge '{profile.existing_library_match}' already exists in rocky/library/."
            )

        work_dir = Path.cwd() / ".rocky-work" / resolved_slug
        work_dir.mkdir(parents=True, exist_ok=True)

        auth_spec = run_auth_interview(
            profile,
            slug=resolved_slug,
            user_config=cfg,
            non_interactive=non_interactive,
            entry_intent_url=deep_link,
        )
        auth_spec = capture_auth_trace(dev, auth_spec, redactor=redactor)
        (work_dir / "auth_capture.json").write_text(
            auth_spec.model_dump_json(indent=2) + "\n",
            encoding="utf-8",
        )

        confirm_cb = (lambda prompt: bool(questionary.confirm(prompt, default=True).ask())) if confirm_taps else None
        explorer = SafeAppExplorer(
            dev,
            profile,
            redactor=redactor,
            config=ExplorerConfig(
                max_screens=max_screens,
                max_seconds=max_seconds,
                confirm_taps=confirm_taps,
                entry_intent_url=auth_spec.entry_intent_url,
            ),
            confirm_callback=confirm_cb,
        )
        graph = explorer.explore(out_dir=work_dir)
        console.print(
            f"[green]Stage 3 Exploration:[/green] {len(graph.screens)} screens, "
            f"{len(graph.edges)} edges, matched patterns={graph.matched_patterns or ['none']}"
        )

    # Stage 4: Workflow Feature Proposal & Selection
    proposals = propose_features(graph)
    selected = select_features_interactive(proposals, non_interactive=non_interactive)
    if not selected:
        err_console.print("[yellow]No features selected — aborting code generation.[/yellow]")
        raise typer.Exit(code=1)

    server_name = mcp_name or resolved_slug
    artifact = generate_bridge(
        slug=resolved_slug,
        mcp_server_name=server_name,
        graph=graph,
        auth=auth_spec,
        selected_tools=selected,
        source_work_dir=work_dir,
        private_overlay=private,
        manifest_only=manifest_only,
    )
    generate_golden_tests(
        bridge_dir=artifact.bridge_dir,
        slug=resolved_slug,
        package_name=graph.package_name,
        manifest_only=manifest_only,
    )

    # Stage 5 Gate A: Static AST, Selector Grounding, Form-Factor & MCP Schema Validator
    val_report = StaticBridgeValidator().validate_directory(artifact.bridge_dir, check_mcp_schemas=True)
    if not val_report.passed:
        err_console.print("[red]Static Bridge Validator failed:[/red]")
        for v in val_report.violations:
            err_console.print(f"  - [{v.rule}] {v.file}:{v.line} — {v.message}")
        raise typer.Exit(code=1)

    # Stage 5 Gate B: Golden-Fixture Multi-Condition pytest
    pytest_ok, pytest_out = run_offline_pytest(artifact.bridge_dir)
    if not pytest_ok:
        err_console.print(f"[red]Generated golden pytest suite failed:[/red]\n{pytest_out}")
        raise typer.Exit(code=1)

    # Stage 5 Gate C: Optional Live Read-Only Smoke Test + Bounded 3-Iteration Repair
    if live_verify and dev is not None:
        rep = repair_bridge(
            bridge_dir=artifact.bridge_dir,
            device=dev,
            redactor=redactor,
            max_iterations=3,
        )
        if not rep.smoke_passed:
            err_console.print(f"[yellow]Live smoke verification reported issues:[/yellow] {rep.remaining_errors}")
        else:
            console.print(f"[green]Live read-only smoke verification passed (iterations={rep.iterations_used}).[/green]")

    # Bind app in ~/.config/rocky/config.yaml
    binding = cfg.apps.get(resolved_slug, AppBindingConfig())
    if auth_spec and auth_spec.identity_name:
        binding.identity = auth_spec.identity_name
    if auth_spec and auth_spec.password_secret_ref:
        binding.password_ref = auth_spec.password_secret_ref
    if auth_spec and auth_spec.otp_channel_name:
        binding.otp_channel = auth_spec.otp_channel_name
    cfg.apps[resolved_slug] = binding
    cfg.save(config_path)

    if register:
        cfg_file, bak = register_bridge_in_mcp_config(
            server_name=server_name,
            slug=resolved_slug,
            mcp_config_path=mcp_config,
            device_serial=serial,
        )
        console.print(f"[green]Registered '{server_name}' in {cfg_file}[/green]" + (f" (backup: {bak})" if bak else ""))

    console.print(
        f"[bold green]Rocky Bridge forged successfully![/bold green] "
        f"slug={resolved_slug}, dir={artifact.bridge_dir}, "
        f"loc={artifact.total_python_loc}, tools={val_report.tools_validated}, pytest=PASS"
    )
    console.print(f"[dim]Run it anytime via: uv run rocky serve {resolved_slug}[/dim]")


@app.command("repair")
def cmd_repair(
    slug: str = typer.Argument(..., help="Bridge slug to repair after an app update or tablet swap"),
    serial: str | None = typer.Option(None, "--serial", help="Target ADB device serial"),
    max_iterations: int = typer.Option(3, "--max-iterations", help="Bounded self-repair iterations (max 3)"),
) -> None:
    """Run live read-only smoke verification and bounded selector repair on an existing bridge."""
    bridges = discover_bridges()
    if slug not in bridges:
        err_console.print(f"[red]Unknown bridge '{slug}'. Run `rocky list` to view available bridges.[/red]")
        raise typer.Exit(code=1)

    bridge = bridges[slug]
    cfg = RockyUserConfig.load()
    known_names = [
        n
        for ident in cfg.identities.values()
        for n in (ident.display_name, ident.full_name)
        if n
    ]
    dev = AndroidDevice(package_name=bridge.spec.package_name, serial=serial)
    report = repair_bridge(
        bridge_dir=bridge.directory,
        device=dev,
        redactor=LocalPhiRedactor(known_names=known_names),
        max_iterations=min(max_iterations, 3),
    )

    for ch in report.changes_made:
        console.print(f"[cyan]•[/cyan] {ch}")
    if report.smoke_passed and report.pytest_passed:
        console.print(
            f"[bold green]Repair verified![/bold green] "
            f"smoke=PASS, pytest=PASS (iterations={report.iterations_used})"
        )
    else:
        err_console.print(
            f"[yellow]Repair incomplete after {report.iterations_used} iteration(s):[/yellow] "
            f"{report.remaining_errors}"
        )
        raise typer.Exit(code=1)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
