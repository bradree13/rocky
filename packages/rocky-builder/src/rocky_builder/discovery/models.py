"""Data models for Stage 2 (Safe App Discovery) and Stage 3 (Two-Tier Feature Plan)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field
from rocky_core.policies import FeaturePolicyMode, Tier2FeaturePolicy, Tier2PolicyMode

CapabilityBucket = Literal["tier1_read", "tier1_stage", "tier2_commit"]
RuntimeTier = Literal["tier1_safe", "tier2_gated"]



class DiscoveryGuidance(BaseModel):
    """Upfront plain-English context provided by the user before Stage 2 scanning."""

    app_description: str = ""
    desired_features: list[str] = Field(default_factory=list)

    def keywords(self) -> set[str]:
        import re as _re
        text = " ".join(self.desired_features) if self.desired_features else self.app_description
        return {
            tok
            for tok in _re.findall(r"[a-z0-9]{3,}", text.lower())
            if tok not in {"the", "and", "for", "with", "app", "this", "that", "from", "into", "want", "need", "like", "check", "view", "read", "use"}
        }

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix.lower() == ".md":
            fm = yaml.safe_dump(self.model_dump(exclude_none=True), sort_keys=False, allow_unicode=False).strip()
            lines = [
                "---",
                fm,
                "---",
                "",
                "# App Discovery Guidance",
                "",
                f"**What this app does:** {self.app_description or '(Not provided)'}",
                "",
                "## Requested Features",
                *([f"- {g}" for g in self.desired_features] or ["- *(Discover all available features)*"]),
                "",
            ]
            path.write_text("\n".join(lines), encoding="utf-8")
            return path
        path.write_text(
            yaml.safe_dump(self.model_dump(exclude_none=True), sort_keys=False, allow_unicode=False),
            encoding="utf-8",
        )
        return path

    @classmethod
    def load(cls, path: Path) -> DiscoveryGuidance:
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".md" and text.startswith("---"):
            parts = text.split("---", 2)
            if len(parts) >= 3:
                raw = yaml.safe_load(parts[1])
                return cls.model_validate(raw) if isinstance(raw, dict) else cls()
        raw = yaml.safe_load(text)
        return cls.model_validate(raw) if isinstance(raw, dict) else cls()


class DiscoveredElement(BaseModel):
    """Redacted interactive element captured during safe discovery."""

    short_id: str = ""
    label: str = ""
    class_name: str = ""
    clickable: bool = False
    editable: bool = False
    bounds: tuple[int, int, int, int] = (0, 0, 0, 0)
    bucket: Literal["tier1_read", "tier1_stage", "tier2_commit", "system_blocked"] = "tier1_read"
    firewall_reason: str = ""


class BoundaryAction(BaseModel):
    """A staging or commitment button detected (and strictly NOT tapped) during discovery."""

    screen_id: str
    screen_title: str
    bucket: Literal["tier1_stage", "tier2_commit"]
    label: str
    short_id: str = ""
    class_name: str = ""
    nav_path: list[str] = Field(default_factory=list)
    reason: str = ""


class DiscoveredEdge(BaseModel):
    """Safe read-only navigation transition observed during BFS exploration."""

    from_screen: str
    to_screen: str
    via_label: str
    via_id: str = ""


class DiscoveredScreen(BaseModel):
    """PHI-redacted snapshot of a discovered authenticated screen."""

    screen_id: str
    title: str
    package_name: str
    activity: str = ""
    depth: int = 0
    nav_path: list[str] = Field(default_factory=list)
    signature: list[str] = Field(default_factory=list)
    fixture_file: str = ""
    visible_headings: list[str] = Field(default_factory=list)
    interactive_elements: list[DiscoveredElement] = Field(default_factory=list)
    staging_boundaries: list[BoundaryAction] = Field(default_factory=list)
    commit_boundaries: list[BoundaryAction] = Field(default_factory=list)
    has_scrollable_list: bool = False
    has_webview: bool = False
    has_form_inputs: bool = False


class AppGraph(BaseModel):
    """Complete PHI-redacted exploration map produced by Stage 2 SafeAppExplorer."""

    schema_version: str = "2.2"
    package_name: str
    mcp_name: str
    app_label: str
    discovered_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    screens: list[DiscoveredScreen] = Field(default_factory=list)
    edges: list[DiscoveredEdge] = Field(default_factory=list)
    staging_boundaries: list[BoundaryAction] = Field(default_factory=list)
    commit_boundaries: list[BoundaryAction] = Field(default_factory=list)
    taps_executed: int = 0
    blocked_staging_count: int = 0
    blocked_commit_count: int = 0
    external_escapes_recovered: int = 0
    user_guidance: DiscoveryGuidance | None = None
    rescan_hints: list[str] = Field(default_factory=list)

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.model_dump(exclude_none=True), indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    @classmethod
    def load(cls, path: Path) -> AppGraph:
        return cls.model_validate(json.loads(path.read_text(encoding="utf-8")))


class FeatureCandidate(BaseModel):
    """A plain-English capability discovered in the app, classified into Tier 1 or Tier 2."""

    feature_id: str
    title: str
    description: str
    bucket: CapabilityBucket
    runtime_tier: RuntimeTier
    screen_ids: list[str] = Field(default_factory=list)
    nav_path: list[str] = Field(default_factory=list)
    anchor_ids: list[str] = Field(default_factory=list)
    boundary_label: str | None = None
    requires_show_me_once: bool = False


class FeatureCatalog(BaseModel):
    """Complete catalog of discovered Tier 1 & Tier 2 capabilities awaiting user review."""

    schema_version: str = "2.2"
    package_name: str
    mcp_name: str
    app_label: str
    synthesized_by: Literal["antigravity", "deterministic"] = "deterministic"
    user_guidance: DiscoveryGuidance | None = None
    features: list[FeatureCandidate] = Field(default_factory=list)

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.model_dump(exclude_none=True), indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    @classmethod
    def load(cls, path: Path) -> FeatureCatalog:
        return cls.model_validate(json.loads(path.read_text(encoding="utf-8")))


class ApprovedFeature(BaseModel):
    """User-approved feature entry saved into `feature_plan.yaml` for Phase 3/4 codegen."""

    feature_id: str
    tool_name: str
    title: str
    description: str
    bucket: CapabilityBucket
    runtime_tier: RuntimeTier
    screen_ids: list[str] = Field(default_factory=list)
    nav_path: list[str] = Field(default_factory=list)
    anchor_ids: list[str] = Field(default_factory=list)
    boundary_label: str | None = None
    permission_mode: FeaturePolicyMode = 'auto_approved'
    approval_timing: Literal['none', 'prior', 'during'] = 'none'
    tier2_mode: Tier2PolicyMode | None = None
    tier2_policy: Tier2FeaturePolicy | None = None
    workflow_playbook: str | None = None


class FeaturePlan(BaseModel):
    """Finalized two-tier build plan produced by Stage 3 Feature-by-Feature Review."""

    schema_version: str = "2.2"
    package_name: str
    mcp_name: str
    app_label: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    tier1_features: list[ApprovedFeature] = Field(default_factory=list)
    tier2_features: list[ApprovedFeature] = Field(default_factory=list)
    forbidden_features: list[ApprovedFeature] = Field(default_factory=list)
    skipped_feature_ids: list[str] = Field(default_factory=list)

    user_guidance: DiscoveryGuidance | None = None
    discovered_screens_summary: list[str] = Field(default_factory=list)
    implementation_notes: list[str] = Field(default_factory=list)

    def to_markdown(self) -> str:
        """Render the single human-editable `mcp_spec.md` blueprint for human review & agent codegen."""
        fm = yaml.safe_dump(
            {
                "schema_version": self.schema_version,
                "apk_package": self.package_name,
                "mcp_server_name": self.mcp_name,
                "app_label": self.app_label,
                "login_playbook": "login.md",
                "created_at": self.created_at,
            },
            sort_keys=False,
            allow_unicode=False,
        ).strip()

        all_enabled = [*self.tier1_features, *self.tier2_features]
        auto_ok = [f for f in all_enabled if f.permission_mode == "auto_approved"]
        approval_req = [
            f
            for f in all_enabled
            if f.permission_mode
            in ("require_approval_during", "require_approval_prior", "require_intervention", "pre_approved_with_limits")
        ]

        def _render_feature_block(f: ApprovedFeature) -> list[str]:
            bucket_label = {
                "tier1_read": "Safe Read",
                "tier1_stage": "Safe Reversible Staging",
                "tier2_commit": "External / Irreversible Commitment",
            }[f.bucket]
            block = [
                f"### `{f.tool_name}` — {f.title}",
                f"- **Description:** {f.description}",
                f"- **Capability Type:** `{f.bucket}` ({bucket_label})",
                f"- **Agent Permission:** `{f.permission_mode}` (approval_timing: `{f.approval_timing}`)",
            ]
            if f.nav_path:
                block.append(f"- **Navigation Path:** {' -> '.join(f.nav_path)}")
            if f.screen_ids:
                block.append(f"- **Grounded Screens:** {', '.join(f'`{s}`' for s in f.screen_ids)}")
            if f.anchor_ids:
                block.append(f"- **Observed UI Anchors:** {', '.join(f'`{a}`' for a in f.anchor_ids)}")
            if f.boundary_label:
                block.append(f"- **Safety Boundary Button:** `{f.boundary_label}`")
            if f.tier2_policy:
                limits: list[str] = []
                if f.tier2_policy.max_order_total_usd is not None:
                    limits.append(f"max_order_total_usd={f.tier2_policy.max_order_total_usd:.2f}")
                if f.tier2_policy.allowed_recipients:
                    limits.append(f"allowed_recipients={','.join(f.tier2_policy.allowed_recipients)}")
                if f.tier2_policy.max_executions_per_day is not None:
                    limits.append(f"max_executions_per_day={f.tier2_policy.max_executions_per_day}")
                if limits:
                    block.append(f"- **Policy Limits:** {', '.join(limits)}")
            if f.workflow_playbook:
                block.append(f"- **Workflow Playbook:** `{f.workflow_playbook}`")
            block.append("")
            return block

        lines: list[str] = [
            "---",
            fm,
            "---",
            "",
            f"# {self.app_label} — MCP Server Implementation Specification",
            "",
            "> **How to use this file:** Review or edit any section below in plain English. "
            "The Rocky Bridge builder agent reads this Markdown file directly to implement, validate, "
            "and test your MCP server in `rocky/library/" + self.mcp_name + "/`.",
            "",
            "## App Overview & User Goals",
            f"- **Android APK Package:** `{self.package_name}`",
            f"- **MCP Server Name:** `{self.mcp_name}`",
            f"- **Login Playbook:** `login.md` (with `login.lock.json` fast-path)",
        ]
        if self.user_guidance and self.user_guidance.app_description:
            lines.append(f"- **App Description:** {self.user_guidance.app_description}")
        if self.user_guidance and self.user_guidance.desired_features:
            lines.append(f"- **Requested Goals:** {', '.join(self.user_guidance.desired_features)}")

        lines.extend(["", "## 1. Auto-Approved for Agent Control"])
        if auto_ok:
            lines.append("")
            for f in auto_ok:
                lines.extend(_render_feature_block(f))
        else:
            lines.extend(["- *(None configured)*", ""])

        lines.extend(["## 2. Requires Human Approval (Prior or During Operation)"])
        if approval_req:
            lines.append("")
            for f in approval_req:
                lines.extend(_render_feature_block(f))
        else:
            lines.extend(["- *(None configured)*", ""])

        lines.extend(["## 3. Forbidden for Any Agent to Use"])
        if self.forbidden_features:
            lines.append("")
            for f in self.forbidden_features:
                lines.extend(_render_feature_block(f))
        else:
            lines.extend(["- *(None configured)*", ""])

        if self.skipped_feature_ids:
            lines.extend(["## 4. Skipped Features (Not Implemented)"])
            for sid in self.skipped_feature_ids:
                lines.append(f"- `{sid}`")
            lines.append("")

        if self.discovered_screens_summary:
            lines.extend(["## 5. Discovered Screen Reference (Redacted Fixtures)"])
            for sline in self.discovered_screens_summary:
                lines.append(f"- {sline}")
            lines.append("")

        lines.extend(
            [
                "## 6. Builder Agent Implementation Rules",
                "- Use `rocky-core` shared primitives (`AndroidDevice`, `ViewportMetrics`, `SelectorChain`, `LoginPlayer`, `MCPServer`).",
                "- Zero hardcoded pixel coordinates; strip Android 16 launcher taskbar (`filter_non_system_nodes`).",
                "- Keep MCP tool schemas flat (no recursive `$ref` / complex `oneOf`); return domain errors via `CallToolResult(is_error=True)`.",
                "- Enforce all `Requires Human Approval` and `Forbidden` rules server-side against `~/.config/rocky/policies.yaml` (keyed by APK `" + self.package_name + "`).",
                "- NEVER expose any feature listed in Section 3 (`Forbidden for Any Agent to Use`) as an MCP tool.",
            ]
        )
        for note in self.implementation_notes:
            lines.append(f"- {note}")
        lines.append("")
        return "\n".join(lines)

    def save_markdown(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_markdown(), encoding="utf-8")
        return path

    @classmethod
    def load_markdown(cls, path: Path) -> FeaturePlan:
        """Parse a human-edited `mcp_spec.md` back into a structured `FeaturePlan`."""
        import re as _re

        text = path.read_text(encoding="utf-8")
        if not text.startswith("---"):
            raise ValueError(f"{path} is missing YAML frontmatter (`--- ... ---`).")
        parts = text.split("---", 2)
        if len(parts) < 3:
            raise ValueError(f"{path} has malformed YAML frontmatter.")
        fm = yaml.safe_load(parts[1]) or {}
        body = parts[2]

        pkg = str(fm.get("apk_package") or fm.get("package_name") or "")
        mcp_name = str(fm.get("mcp_server_name") or fm.get("mcp_name") or pkg.rsplit(".", 1)[-1])
        app_label = str(fm.get("app_label") or mcp_name.title())

        tier1: list[ApprovedFeature] = []
        tier2: list[ApprovedFeature] = []
        forbidden: list[ApprovedFeature] = []
        skipped: list[str] = []
        screens_summary: list[str] = []
        app_desc = ""
        desired: list[str] = []

        current_section = ""
        current_feat: dict | None = None

        def _flush_feat() -> None:
            nonlocal current_feat
            if not current_feat:
                return
            bucket = current_feat.get("bucket", "tier1_read")
            if bucket not in ("tier1_read", "tier1_stage", "tier2_commit"):
                bucket = "tier1_read"
            rt = "tier2_gated" if bucket == "tier2_commit" else "tier1_safe"
            perm = current_feat.get("permission_mode")
            if not perm:
                if current_section == "forbidden":
                    perm = "forbidden"
                elif current_section == "approval":
                    perm = "require_approval_during"
                else:
                    perm = "auto_approved"
            timing = current_feat.get("approval_timing") or (
                "prior" if perm == "require_approval_prior" else ("during" if perm == "require_approval_during" else "none")
            )
            pol = Tier2FeaturePolicy(
                mode=perm,
                approval_timing=timing,
                max_order_total_usd=current_feat.get("max_order_total_usd"),
                allowed_recipients=current_feat.get("allowed_recipients", []),
                max_executions_per_day=current_feat.get("max_executions_per_day"),
            )
            item = ApprovedFeature(
                feature_id=current_feat["tool_name"],
                tool_name=current_feat["tool_name"],
                title=current_feat["title"],
                description=current_feat.get("description", ""),
                bucket=bucket,
                runtime_tier=rt,
                screen_ids=current_feat.get("screen_ids", []),
                nav_path=current_feat.get("nav_path", []),
                anchor_ids=current_feat.get("anchor_ids", []),
                boundary_label=current_feat.get("boundary_label"),
                permission_mode=perm,
                approval_timing=timing,
                tier2_mode=perm,
                tier2_policy=pol,
                workflow_playbook=current_feat.get("workflow_playbook"),
            )
            if current_section == "forbidden" or perm == "forbidden":
                forbidden.append(item)
            elif rt == "tier2_gated":
                tier2.append(item)
            else:
                tier1.append(item)
            current_feat = None

        for raw_line in body.splitlines():
            line = raw_line.strip()
            if line.startswith("## "):
                _flush_feat()
                low = line.lower()
                if "auto-approved" in low:
                    current_section = "auto"
                elif "requires human approval" in low:
                    current_section = "approval"
                elif "forbidden" in low:
                    current_section = "forbidden"
                elif "skipped" in low:
                    current_section = "skipped"
                elif "discovered screen" in low:
                    current_section = "screens"
                elif "overview" in low:
                    current_section = "overview"
                else:
                    current_section = "other"
                continue

            if line.startswith("### "):
                _flush_feat()
                m = _re.match(r"^###\s+`([^`]+)`\s*(?:—|-|:)?\s*(.*)$", line)
                if m:
                    current_feat = {"tool_name": m.group(1).strip(), "title": m.group(2).strip() or m.group(1).strip()}
                continue

            if current_section == "overview":
                if line.startswith("- **App Description:**"):
                    app_desc = line.split(":**", 1)[1].strip()
                elif line.startswith("- **Requested Goals:**"):
                    desired = [g.strip() for g in line.split(":**", 1)[1].split(",") if g.strip()]
            elif current_section == "skipped" and line.startswith("- `"):
                m = _re.match(r"^-\s+`([^`]+)`", line)
                if m:
                    skipped.append(m.group(1).strip())
            elif current_section == "screens" and line.startswith("- "):
                screens_summary.append(line[2:].strip())
            elif current_feat is not None and line.startswith("- **"):
                if line.startswith("- **Description:**"):
                    current_feat["description"] = line.split(":**", 1)[1].strip()
                elif line.startswith("- **Capability Type:**"):
                    m = _re.search(r"`([^`]+)`", line)
                    if m:
                        current_feat["bucket"] = m.group(1).strip()
                elif line.startswith("- **Agent Permission:**"):
                    ticks = _re.findall(r"`([^`]+)`", line)
                    if ticks:
                        current_feat["permission_mode"] = ticks[0].strip()
                    if len(ticks) >= 2:
                        current_feat["approval_timing"] = ticks[1].strip()
                elif line.startswith("- **Navigation Path:**"):
                    raw_nav = line.split(":**", 1)[1].strip()
                    current_feat["nav_path"] = [p.strip() for p in raw_nav.split("->") if p.strip()]
                elif line.startswith("- **Grounded Screens:**"):
                    current_feat["screen_ids"] = _re.findall(r"`([^`]+)`", line)
                elif line.startswith("- **Observed UI Anchors:**"):
                    current_feat["anchor_ids"] = _re.findall(r"`([^`]+)`", line)
                elif line.startswith("- **Safety Boundary Button:**"):
                    m = _re.search(r"`([^`]+)`", line)
                    if m:
                        current_feat["boundary_label"] = m.group(1).strip()
                elif line.startswith("- **Workflow Playbook:**"):
                    m = _re.search(r"`([^`]+)`", line)
                    if m:
                        current_feat["workflow_playbook"] = m.group(1).strip()
                elif line.startswith("- **Policy Limits:**"):
                    lim_str = line.split(":**", 1)[1]
                    m_usd = _re.search(r"max_order_total_usd=([0-9.]+)", lim_str)
                    if m_usd:
                        current_feat["max_order_total_usd"] = float(m_usd.group(1))
                    m_day = _re.search(r"max_executions_per_day=(\d+)", lim_str)
                    if m_day:
                        current_feat["max_executions_per_day"] = int(m_day.group(1))
                    m_rec = _re.search(r"allowed_recipients=([^,]+(?:,[^=]+)*?)(?:,\s*max_|$)", lim_str)
                    if m_rec:
                        current_feat["allowed_recipients"] = [r.strip() for r in m_rec.group(1).split(",") if r.strip()]

        _flush_feat()
        guidance = DiscoveryGuidance(app_description=app_desc, desired_features=desired) if (app_desc or desired) else None
        return cls(
            schema_version=str(fm.get("schema_version") or "2.2"),
            package_name=pkg,
            mcp_name=mcp_name,
            app_label=app_label,
            created_at=str(fm.get("created_at") or datetime.now(timezone.utc).isoformat()),
            tier1_features=tier1,
            tier2_features=tier2,
            forbidden_features=forbidden,
            skipped_feature_ids=skipped,
            user_guidance=guidance,
            discovered_screens_summary=screens_summary,
        )

    def save(self, path: Path) -> Path:
        if path.suffix.lower() == ".md":
            return self.save_markdown(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            yaml.safe_dump(
                self.model_dump(exclude_none=True),
                sort_keys=False,
                allow_unicode=False,
            ),
            encoding="utf-8",
        )
        return path

    @classmethod
    def load(cls, path: Path) -> FeaturePlan:
        if path.suffix.lower() == ".md":
            return cls.load_markdown(path)
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.model_validate(raw)
