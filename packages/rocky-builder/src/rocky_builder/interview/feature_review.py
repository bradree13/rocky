"""Stage 3: Missing-Feature Rescan Loop + Unified 3-State Agent Permission Review + Policy Persistence.

For EVERY discovered feature, the user configures one of:
1. Auto-approved for agent control (`auto_approved`)
2. Requires human approval — during operation (`require_approval_during`, live HITL)
3. Requires human approval — prior approval / bounded limits (`require_approval_prior`)
4. Forbidden for any agent to use (`forbidden`, never generated & denied server-side)
(plus optional Skip for now)
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import questionary
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rocky_core.device import AndroidDevice
from rocky_core.policies import (
    DEFAULT_POLICIES_PATH,
    FeaturePolicyMode,
    RockyPoliciesConfig,
    Tier2FeaturePolicy,
)

from ..discovery.models import AppGraph, ApprovedFeature, FeatureCandidate, FeatureCatalog, FeaturePlan
from ..recorder.walkthrough import PassiveWalkthroughRecorder
from ..redactor import LocalPhiRedactor

RescanCallback = Callable[[list[str], FeatureCatalog], FeatureCatalog]


def _render_catalog_table(catalog: FeatureCatalog, con: Console) -> None:
    t1_features = [f for f in catalog.features if f.runtime_tier == "tier1_safe"]
    t2_features = [f for f in catalog.features if f.runtime_tier == "tier2_gated"]

    table = Table(title=f"Discovered Features — {catalog.app_label} ({catalog.package_name})")
    table.add_column("Category", style="bold")
    table.add_column("Tool ID", style="cyan")
    table.add_column("Title")
    table.add_column("Description")
    for f in t1_features:
        badge = "[green]Tier 1A Read[/green]" if f.bucket == "tier1_read" else "[cyan]Tier 1B Stage[/cyan]"
        table.add_row(badge, f.feature_id, f.title, f.description)
    for f in t2_features:
        table.add_row("[yellow]Tier 2 Commit[/yellow]", f.feature_id, f.title, f.description)
    con.print(table)


def render_feature_plan_markdown(plan: FeaturePlan) -> str:
    """Render the human-editable `mcp_spec.md` blueprint for human review & agent codegen."""
    return plan.to_markdown()


def _legacy_render_feature_plan_markdown(plan: FeaturePlan) -> str:
    all_enabled = [*plan.tier1_features, *plan.tier2_features]
    auto_ok = [f for f in all_enabled if f.permission_mode == "auto_approved"]
    approval_req = [
        f
        for f in all_enabled
        if f.permission_mode in ("require_approval_during", "require_approval_prior", "require_intervention", "pre_approved_with_limits")
    ]

    def _fmt_feature(f: ApprovedFeature) -> str:
        bucket_lbl = {
            "tier1_read": "Safe Read",
            "tier1_stage": "Safe Staging",
            "tier2_commit": "Commitment",
        }[f.bucket]
        pol_bits: list[str] = []
        if f.approval_timing != "none":
            pol_bits.append(f"approval={f.approval_timing}")
        if f.tier2_policy:
            if f.tier2_policy.max_order_total_usd is not None:
                pol_bits.append(f"max=${f.tier2_policy.max_order_total_usd:.2f}")
            if f.tier2_policy.allowed_recipients:
                pol_bits.append(f"recipients={','.join(f.tier2_policy.allowed_recipients)}")
            if f.tier2_policy.max_executions_per_day is not None:
                pol_bits.append(f"max/day={f.tier2_policy.max_executions_per_day}")
        extra = f" ({', '.join(pol_bits)})" if pol_bits else ""
        wf = f" *(Workflow: `{f.workflow_playbook}`)*" if f.workflow_playbook else ""
        return f"- **`{f.tool_name}`** [{bucket_lbl}{extra}] — {f.title}: {f.description}{wf}"

    lines = [
        f"# {plan.app_label} — Approved MCP Feature & Agent Permission Plan",
        f"- **APK Package:** `{plan.package_name}` | **MCP Server:** `{plan.mcp_name}`",
        "",
        "## Auto-Approved for Agent Control",
    ]
    if auto_ok:
        lines.extend(_fmt_feature(f) for f in auto_ok)
    else:
        lines.append("- *(None)*")

    lines.extend(["", "## Requires Human Approval (Prior or During Operation)"])
    if approval_req:
        lines.extend(_fmt_feature(f) for f in approval_req)
    else:
        lines.append("- *(None)*")

    lines.extend(["", "## Forbidden for Any Agent to Use"])
    if plan.forbidden_features:
        for f in plan.forbidden_features:
            lines.append(f"- **`{f.feature_id}`** [FORBIDDEN] — {f.title}: {f.description}")
    else:
        lines.append("- *(None)*")

    if plan.skipped_feature_ids:
        lines.extend(["", "## Skipped Features (Not Implemented)"])
        for sid in plan.skipped_feature_ids:
            lines.append(f"- `{sid}`")

    lines.append("")
    return "\n".join(lines)


def _prompt_prior_approval_policy(feat: FeatureCandidate) -> Tier2FeaturePolicy:
    """Configure explicit prior-approval / bounded limits for a feature."""
    fid = feat.feature_id.lower()
    max_total: float | None = None
    recipients: list[str] = []
    max_per_day: int | None = None

    if any(w in fid for w in ("order", "checkout", "buy", "pay", "purchase", "cart")):
        raw_max = questionary.text(
            f"Max order/payment total in USD for `{feat.feature_id}` before requiring live approval (e.g. 35.00, blank for none):",
            default="35.00",
        ).ask()
        if raw_max and raw_max.strip():
            try:
                max_total = float(raw_max.strip().lstrip("$"))
            except ValueError:
                max_total = None

    if any(w in fid for w in ("message", "send", "sms", "text", "reply", "email")):
        raw_recips = questionary.text(
            f"Allowed pre-approved recipients for `{feat.feature_id}` (comma-separated names/numbers, blank to require approval for all):",
            default="",
        ).ask()
        if raw_recips and raw_recips.strip():
            recipients = [r.strip() for r in raw_recips.split(",") if r.strip()]

    raw_daily = questionary.text(
        f"Max executions per day for `{feat.feature_id}` (e.g. 1 or 5, blank for unlimited):",
        default="1",
    ).ask()
    if raw_daily and raw_daily.strip():
        try:
            max_per_day = int(raw_daily.strip())
        except ValueError:
            max_per_day = None

    return Tier2FeaturePolicy(
        mode="require_approval_prior",
        approval_timing="prior",
        max_order_total_usd=max_total,
        allowed_recipients=recipients,
        max_executions_per_day=max_per_day,
        require_intervention_if_exceeded=True,
        notes=f"Prior approval limits configured via Rocky Stage 3 for {feat.title}",
    )


def _record_workflow_playbook(
    device: AndroidDevice,
    *,
    feat: FeatureCandidate,
    app_label: str,
    out_dir: Path,
    redactor: LocalPhiRedactor,
    console: Console,
) -> str | None:
    """Optional Show-Me-Once walkthrough for an approved staging or commitment flow."""
    is_tier2 = feat.bucket == "tier2_commit"
    safety_banner = (
        "[bold red]STOP STRICTLY BEFORE TAPPING THE FINAL COMMIT BUTTON[/bold red] "
        f"(e.g., do NOT actually tap '{feat.boundary_label or 'Place Order / Send'}' — stop once that button is visible!)"
        if is_tier2
        else f"Demonstrate the reversible staging flow for '{feat.title}' on your tablet."
    )
    console.print(
        Panel.fit(
            f"[bold cyan]Show-Me-Once Flow: {feat.title}[/bold cyan] (`{feat.feature_id}`)\n\n"
            f"{safety_banner}\n\n"
            "[bold green]Press ENTER here once you reach the target screen.[/bold green]",
            title="Rocky Bridge — Optional Flow Recording",
        )
    )
    recorder = PassiveWalkthroughRecorder(
        device,
        app_label=app_label,
        redactor=redactor,
        enable_touch_stream=True,
        on_event=lambda m: console.print(f"[dim]{m}[/dim]"),
    )
    session = recorder.record_until_enter()

    workflows_dir = out_dir / "workflows"
    workflows_dir.mkdir(parents=True, exist_ok=True)
    wf_rel = f"workflows/{feat.feature_id}.md"
    wf_path = out_dir / wf_rel

    steps_lines = [
        f"{idx}. {a.note or a.kind} (`{a.target_resource_id or a.target_label}`)"
        for idx, a in enumerate(session.actions, start=1)
    ] or [f"1. Navigate via {' -> '.join(feat.nav_path or ['Home'])} to reach `{feat.boundary_label or feat.title}`."]

    md_lines = [
        "---",
        f"feature_id: {feat.feature_id}",
        f"bucket: {feat.bucket}",
        f"runtime_tier: {feat.runtime_tier}",
        f"package_name: {session.package_name}",
        f"boundary_label: {feat.boundary_label or ''}",
        "---",
        "",
        f"# {app_label} — {feat.title} Workflow",
        "",
        "## Steps",
        *steps_lines,
        "",
    ]
    if is_tier2:
        md_lines.extend(
            [
                "## Server-Side Safety Boundary",
                f"- Pause BEFORE final commitment button (`{feat.boundary_label or 'Commit'}`) unless `~/.config/rocky/policies.yaml` permits execution.",
                "",
            ]
        )
    wf_path.write_text("\n".join(md_lines), encoding="utf-8")
    return wf_rel


def _prompt_feature_permission(feat: FeatureCandidate) -> str:
    """Prompt the user to configure Auto-Approved, Human Approval (Prior/During), Forbidden, or Skip."""
    is_tier2 = feat.runtime_tier == "tier2_gated"
    tag = (
        "Tier 2 Commit"
        if is_tier2
        else ("Tier 1A Read" if feat.bucket == "tier1_read" else "Tier 1B Stage")
    )

    opt_auto = questionary.Choice(
        title="Auto-approved for agent control (agent runs autonomously)",
        value="auto_approved",
    )
    opt_during = questionary.Choice(
        title="Requires human approval — during operation (agent pauses live for approval)",
        value="require_approval_during",
    )
    opt_prior = questionary.Choice(
        title="Requires human approval — prior approval / bounded limits (configure rules now)",
        value="require_approval_prior",
    )
    opt_forbidden = questionary.Choice(
        title="Forbidden for any agent to use (blocked & never exposed to agents)",
        value="forbidden",
    )
    opt_skip = questionary.Choice(
        title="Skip (do not implement for now)",
        value="skip",
    )

    # Fail-closed ordering: Tier 2 defaults to live human approval first; Tier 1 defaults to auto-approved first
    choices = (
        [opt_during, opt_prior, opt_auto, opt_forbidden, opt_skip]
        if is_tier2
        else [opt_auto, opt_during, opt_prior, opt_forbidden, opt_skip]
    )

    picked = questionary.select(
        f"[{tag}] `{feat.feature_id}` — {feat.title} ({feat.description}):",
        choices=choices,
    ).ask()
    return picked or "skip"


def run_feature_review(
    catalog: FeatureCatalog,
    *,
    out_dir: Path,
    graph: AppGraph | None = None,
    policies_path: Path = DEFAULT_POLICIES_PATH,
    device: AndroidDevice | None = None,
    redactor: LocalPhiRedactor | None = None,
    rescan_fn: RescanCallback | None = None,
    record_flows: bool = False,
    non_interactive: bool = False,
    auto_approve_tier1: bool = True,
    auto_approve_tier2: bool = False,
    console: Console | None = None,
) -> tuple[FeaturePlan, Path]:
    """Run Stage 3: Missing-feature rescan loop -> per-feature 3-state permission review -> persist plan & policies."""
    con = console or Console(stderr=False)
    policies_cfg = RockyPoliciesConfig.load(policies_path)
    policies_dirty = False

    active_catalog = catalog
    _render_catalog_table(active_catalog, con)

    # ------------------------------------------------------------------
    # Step 1: Interactive Missing-Feature Rescan Loop
    # ------------------------------------------------------------------
    if not non_interactive and rescan_fn is not None:
        while True:
            raw_missing = questionary.text(
                "Are any features missing? Enter comma-separated feature hints to rescan "
                "(e.g. 'billing history, lab results, add to cart') or press Enter to continue:",
                default="",
            ).ask()
            if not raw_missing or not raw_missing.strip():
                break
            hints = [h.strip() for h in raw_missing.split(",") if h.strip()]
            if not hints:
                break
            before_ids = {f.feature_id for f in active_catalog.features}
            con.print(f"[cyan]Rescanning {active_catalog.app_label} for: {', '.join(hints)}...[/cyan]")
            active_catalog = rescan_fn(hints, active_catalog)
            added = [f for f in active_catalog.features if f.feature_id not in before_ids]
            if added:
                con.print(
                    f"[bold green]Added {len(added)} newly discovered feature(s):[/bold green] "
                    + ", ".join(f"`{f.feature_id}`" for f in added)
                )
            else:
                con.print(
                    "[yellow]No new features matched automatically during safe rescan.[/yellow] "
                    "(Tip: navigate to that screen manually on the tablet and re-run `rocky explore --rescan ...`.)"
                )
            _render_catalog_table(active_catalog, con)

    approved_t1: list[ApprovedFeature] = []
    approved_t2: list[ApprovedFeature] = []
    forbidden: list[ApprovedFeature] = []
    skipped: list[str] = []

    t1_features = [f for f in active_catalog.features if f.runtime_tier == "tier1_safe"]
    t2_features = [f for f in active_catalog.features if f.runtime_tier == "tier2_gated"]

    # ------------------------------------------------------------------
    # Step 2: Feature-by-Feature 3-State Agent Permission Review
    # ------------------------------------------------------------------
    ordered_groups = [
        ("Phase A — Tier 1 Features (Safe Read & Reversible Staging)", "green", t1_features),
        ("Phase B — Tier 2 Features (External / Irreversible Commitments)", "yellow", t2_features),
    ]

    for heading, color, group in ordered_groups:
        if not group:
            continue
        con.print(f"\n[bold {color}]{heading}[/bold {color}]")
        for feat in group:
            if non_interactive:
                if feat.runtime_tier == "tier1_safe":
                    choice = "auto_approved" if auto_approve_tier1 else "skip"
                else:
                    choice = "require_approval_during" if auto_approve_tier2 else "skip"
            else:
                choice = _prompt_feature_permission(feat)

            if choice == "skip":
                skipped.append(feat.feature_id)
                continue

            if choice == "forbidden":
                pol = Tier2FeaturePolicy(
                    mode="forbidden",
                    approval_timing="none",
                    notes=f"Explicitly forbidden for any agent by user during Stage 3 ({feat.title}).",
                )
                policies_cfg.set_feature_policy(
                    package_name=active_catalog.package_name,
                    feature_id=feat.feature_id,
                    policy=pol,
                )
                policies_dirty = True
                forbidden.append(
                    ApprovedFeature(
                        feature_id=feat.feature_id,
                        tool_name=feat.feature_id,
                        title=feat.title,
                        description=feat.description,
                        bucket=feat.bucket,
                        runtime_tier=feat.runtime_tier,
                        screen_ids=feat.screen_ids,
                        nav_path=feat.nav_path,
                        anchor_ids=feat.anchor_ids,
                        boundary_label=feat.boundary_label,
                        permission_mode="forbidden",
                        approval_timing="none",
                        tier2_mode="forbidden",
                        tier2_policy=pol,
                    )
                )
                continue

            # Map choice -> policy + approval_timing
            perm_mode: FeaturePolicyMode
            if choice == "auto_approved":
                perm_mode = "auto_approved"
                timing = "none"
                pol = Tier2FeaturePolicy(
                    mode="auto_approved",
                    approval_timing="none",
                    notes=f"Auto-approved for agent control ({feat.title}).",
                )
            elif choice in ("require_approval_prior", "pre_approved"):
                perm_mode = "require_approval_prior"
                timing = "prior"
                pol = (
                    _prompt_prior_approval_policy(feat)
                    if not non_interactive
                    else Tier2FeaturePolicy(mode="require_approval_prior", approval_timing="prior")
                )
            else:
                # require_approval_during / hitl
                perm_mode = "require_approval_during"
                timing = "during"
                pol = Tier2FeaturePolicy(
                    mode="require_approval_during",
                    approval_timing="during",
                    notes=f"Requires live human approval during operation ({feat.title}).",
                )

            policies_cfg.set_feature_policy(
                package_name=active_catalog.package_name,
                feature_id=feat.feature_id,
                policy=pol,
            )
            policies_dirty = True

            wf_rel: str | None = None
            if record_flows and feat.requires_show_me_once and device is not None and not non_interactive:
                want_rec = bool(
                    questionary.confirm(
                        f"Record a quick Show-Me-Once walkthrough for `{feat.feature_id}` now?",
                        default=False,
                    ).ask()
                )
                if want_rec:
                    wf_rel = _record_workflow_playbook(
                        device,
                        feat=feat,
                        app_label=active_catalog.app_label,
                        out_dir=out_dir,
                        redactor=redactor or LocalPhiRedactor(),
                        console=con,
                    )

            approved_item = ApprovedFeature(
                feature_id=feat.feature_id,
                tool_name=feat.feature_id,
                title=feat.title,
                description=feat.description,
                bucket=feat.bucket,
                runtime_tier=feat.runtime_tier,
                screen_ids=feat.screen_ids,
                nav_path=feat.nav_path,
                anchor_ids=feat.anchor_ids,
                boundary_label=feat.boundary_label,
                permission_mode=perm_mode,
                approval_timing=timing,  # type: ignore[arg-type]
                tier2_mode=perm_mode,
                tier2_policy=pol,
                workflow_playbook=wf_rel,
            )
            if feat.runtime_tier == "tier1_safe":
                approved_t1.append(approved_item)
            else:
                approved_t2.append(approved_item)

    if policies_dirty:
        policies_cfg.save(policies_path)

    screens_summary: list[str] = []
    if graph is not None:
        for s in graph.screens:
            path_txt = " -> ".join(s.nav_path) if s.nav_path else "Home"
            screens_summary.append(f"`{s.screen_id}` **{s.title}** (Path: {path_txt}; Fixture: `discovery/{s.fixture_file}`)")

    plan = FeaturePlan(
        package_name=active_catalog.package_name,
        mcp_name=active_catalog.mcp_name,
        app_label=active_catalog.app_label,
        tier1_features=approved_t1,
        tier2_features=approved_t2,
        forbidden_features=forbidden,
        skipped_feature_ids=skipped,
        user_guidance=active_catalog.user_guidance or (graph.user_guidance if graph else None),
        discovered_screens_summary=screens_summary,
    )
    spec_md_path = plan.save_markdown(out_dir / "mcp_spec.md")
    return plan, spec_md_path
