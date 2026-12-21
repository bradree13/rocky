"""Stage 3: Feature-by-Feature Two-Tier Approval CLI + Policy Configuration + Optional Show-Me-Once."""

from __future__ import annotations

from pathlib import Path

import questionary
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rocky_core.device import AndroidDevice
from rocky_core.policies import (
    DEFAULT_POLICIES_PATH,
    RockyPoliciesConfig,
    Tier2FeaturePolicy,
)

from ..discovery.models import ApprovedFeature, FeatureCandidate, FeatureCatalog, FeaturePlan
from ..recorder.walkthrough import PassiveWalkthroughRecorder
from ..redactor import LocalPhiRedactor


def render_feature_plan_markdown(plan: FeaturePlan) -> str:
    """Render human-readable `features.md` summarizing approved Tier 1 & Tier 2 features."""
    lines = [
        f"# {plan.app_label} — Approved MCP Feature Plan",
        f"- **APK Package:** `{plan.package_name}` | **MCP Server:** `{plan.mcp_name}`",
        "",
        "## Phase A — Approved Tier 1 Features (Safe Autonomous)",
    ]
    if plan.tier1_features:
        for f in plan.tier1_features:
            tag = "Safe Read" if f.bucket == "tier1_read" else "Safe Staging"
            wf = f" *(Workflow: `{f.workflow_playbook}`)*" if f.workflow_playbook else ""
            lines.append(f"- **`{f.tool_name}`** [{tag}] — {f.title}: {f.description}{wf}")
    else:
        lines.append("- *(None selected)*")

    lines.extend(["", "## Phase B — Approved Tier 2 Features (Human-Gated / Pre-Approved)"])
    if plan.tier2_features:
        for f in plan.tier2_features:
            mode = f.tier2_mode or "require_intervention"
            pol_bits: list[str] = []
            if f.tier2_policy:
                if f.tier2_policy.max_order_total_usd is not None:
                    pol_bits.append(f"max=${f.tier2_policy.max_order_total_usd:.2f}")
                if f.tier2_policy.allowed_recipients:
                    pol_bits.append(f"recipients={','.join(f.tier2_policy.allowed_recipients)}")
                if f.tier2_policy.max_executions_per_day is not None:
                    pol_bits.append(f"max/day={f.tier2_policy.max_executions_per_day}")
            pol_note = f" ({', '.join(pol_bits)})" if pol_bits else ""
            wf = f" *(Workflow: `{f.workflow_playbook}`)*" if f.workflow_playbook else ""
            lines.append(f"- **`{f.tool_name}`** [`{mode}`{pol_note}] — {f.title}: {f.description}{wf}")
    else:
        lines.append("- *(None selected)*")

    if plan.skipped_feature_ids:
        lines.extend(["", "## Skipped Features"])
        for sid in plan.skipped_feature_ids:
            lines.append(f"- `{sid}`")

    lines.append("")
    return "\n".join(lines)


def _prompt_tier2_policy(feat: FeatureCandidate) -> Tier2FeaturePolicy:
    """Configure explicit local pre-approval limits for an approved Tier 2 feature."""
    fid = feat.feature_id.lower()
    max_total: float | None = None
    recipients: list[str] = []
    max_per_day: int | None = None

    if any(w in fid for w in ("order", "checkout", "buy", "pay", "purchase")):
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
        mode="pre_approved_with_limits",
        max_order_total_usd=max_total,
        allowed_recipients=recipients,
        max_executions_per_day=max_per_day,
        require_intervention_if_exceeded=True,
        notes=f"Configured via Rocky Stage 3 feature review for {feat.title}",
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
    """Optional Show-Me-Once walkthrough for an approved staging or Tier 2 flow."""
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
                "## Server-Side Tier 2 Safety Boundary",
                f"- Pause BEFORE final commitment button (`{feat.boundary_label or 'Commit'}`) unless pre-approval policy in `~/.config/rocky/policies.yaml` permits execution.",
                "",
            ]
        )
    wf_path.write_text("\n".join(md_lines), encoding="utf-8")
    return wf_rel


def run_feature_review(
    catalog: FeatureCatalog,
    *,
    out_dir: Path,
    policies_path: Path = DEFAULT_POLICIES_PATH,
    device: AndroidDevice | None = None,
    redactor: LocalPhiRedactor | None = None,
    record_flows: bool = False,
    non_interactive: bool = False,
    auto_approve_tier1: bool = True,
    auto_approve_tier2: bool = False,
    console: Console | None = None,
) -> tuple[FeaturePlan, Path, Path]:
    """Run Stage 3 feature-by-feature two-tier review and persist `feature_plan.yaml`, `features.md`, & `policies.yaml`."""
    con = console or Console(stderr=False)
    policies_cfg = RockyPoliciesConfig.load(policies_path)
    policies_dirty = False

    t1_features = [f for f in catalog.features if f.runtime_tier == "tier1_safe"]
    t2_features = [f for f in catalog.features if f.runtime_tier == "tier2_gated"]

    # Summary Table
    table = Table(title=f"Discovered Features — {catalog.app_label} ({catalog.package_name})")
    table.add_column("Tier", style="bold")
    table.add_column("Tool ID", style="cyan")
    table.add_column("Title")
    table.add_column("Description")
    for f in t1_features:
        badge = "[green]Tier 1A Read[/green]" if f.bucket == "tier1_read" else "[cyan]Tier 1B Stage[/cyan]"
        table.add_row(badge, f.feature_id, f.title, f.description)
    for f in t2_features:
        table.add_row("[yellow]Tier 2 Gated[/yellow]", f.feature_id, f.title, f.description)
    con.print(table)

    approved_t1: list[ApprovedFeature] = []
    approved_t2: list[ApprovedFeature] = []
    skipped: list[str] = []

    # ------------------------------------------------------------------
    # Phase A: Tier 1 Safe Autonomous Review (Read + Reversible Staging)
    # ------------------------------------------------------------------
    if t1_features:
        con.print("\n[bold green]Phase A — Tier 1 (Safe Autonomous Features: Read Status & Reversible Staging)[/bold green]")
    for feat in t1_features:
        tag = "Safe Read" if feat.bucket == "tier1_read" else "Safe Staging"
        if non_interactive:
            keep = auto_approve_tier1
        else:
            keep = bool(
                questionary.confirm(
                    f"[{tag}] Implement `{feat.feature_id}` — {feat.title}? ({feat.description})",
                    default=True,
                ).ask()
            )
        if not keep:
            skipped.append(feat.feature_id)
            continue

        wf_rel: str | None = None
        if record_flows and feat.requires_show_me_once and device is not None and not non_interactive:
            want_rec = bool(
                questionary.confirm(
                    f"Record a quick Show-Me-Once walkthrough for safe staging flow `{feat.feature_id}` now?",
                    default=False,
                ).ask()
            )
            if want_rec:
                wf_rel = _record_workflow_playbook(
                    device,
                    feat=feat,
                    app_label=catalog.app_label,
                    out_dir=out_dir,
                    redactor=redactor or LocalPhiRedactor(),
                    console=con,
                )

        approved_t1.append(
            ApprovedFeature(
                feature_id=feat.feature_id,
                tool_name=feat.feature_id,
                title=feat.title,
                description=feat.description,
                bucket=feat.bucket,
                runtime_tier="tier1_safe",
                screen_ids=feat.screen_ids,
                nav_path=feat.nav_path,
                anchor_ids=feat.anchor_ids,
                boundary_label=feat.boundary_label,
                workflow_playbook=wf_rel,
            )
        )

    # ------------------------------------------------------------------
    # Phase B: Tier 2 Human-Gated / Pre-Approved Commitments Review
    # ------------------------------------------------------------------
    if t2_features:
        con.print("\n[bold yellow]Phase B — Tier 2 (Human-Gated / Pre-Approved Commitments)[/bold yellow]")
    for feat in t2_features:
        if non_interactive:
            choice = "hitl" if auto_approve_tier2 else "skip"
        else:
            choice = questionary.select(
                f"[Tier 2 Commit] `{feat.feature_id}` — {feat.title} ({feat.description}):",
                choices=[
                    questionary.Choice(
                        title="1. Implement — Require live user approval before final action (Interactive HITL)",
                        value="hitl",
                    ),
                    questionary.Choice(
                        title="2. Implement — Allow under explicit pre-approval policy (configure limits now)",
                        value="pre_approved",
                    ),
                    questionary.Choice(title="3. Skip", value="skip"),
                ],
            ).ask() or "skip"

        if choice == "skip":
            skipped.append(feat.feature_id)
            continue

        if choice == "pre_approved":
            pol = _prompt_tier2_policy(feat) if not non_interactive else Tier2FeaturePolicy(mode="pre_approved_with_limits")
            mode = "pre_approved_with_limits"
        else:
            pol = Tier2FeaturePolicy(
                mode="require_intervention",
                notes=f"Always require live user confirmation before final '{feat.boundary_label or feat.title}' tap.",
            )
            mode = "require_intervention"

        policies_cfg.set_feature_policy(
            package_name=catalog.package_name,
            feature_id=feat.feature_id,
            policy=pol,
        )
        policies_dirty = True

        wf_rel = None
        if record_flows and feat.requires_show_me_once and device is not None and not non_interactive:
            want_rec = bool(
                questionary.confirm(
                    f"Record a Show-Me-Once walkthrough for `{feat.feature_id}` (stopping BEFORE the final commit button)?",
                    default=False,
                ).ask()
            )
            if want_rec:
                wf_rel = _record_workflow_playbook(
                    device,
                    feat=feat,
                    app_label=catalog.app_label,
                    out_dir=out_dir,
                    redactor=redactor or LocalPhiRedactor(),
                    console=con,
                )

        approved_t2.append(
            ApprovedFeature(
                feature_id=feat.feature_id,
                tool_name=feat.feature_id,
                title=feat.title,
                description=feat.description,
                bucket="tier2_commit",
                runtime_tier="tier2_gated",
                screen_ids=feat.screen_ids,
                nav_path=feat.nav_path,
                anchor_ids=feat.anchor_ids,
                boundary_label=feat.boundary_label,
                tier2_mode=mode,  # type: ignore[arg-type]
                tier2_policy=pol,
                workflow_playbook=wf_rel,
            )
        )

    if policies_dirty:
        policies_cfg.save(policies_path)

    plan = FeaturePlan(
        package_name=catalog.package_name,
        mcp_name=catalog.mcp_name,
        app_label=catalog.app_label,
        tier1_features=approved_t1,
        tier2_features=approved_t2,
        skipped_feature_ids=skipped,
    )
    yaml_path = plan.save(out_dir / "feature_plan.yaml")
    md_path = out_dir / "features.md"
    md_path.write_text(render_feature_plan_markdown(plan), encoding="utf-8")
    return plan, yaml_path, md_path
