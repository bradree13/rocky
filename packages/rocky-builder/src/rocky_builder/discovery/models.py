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
        path.write_text(
            yaml.safe_dump(self.model_dump(exclude_none=True), sort_keys=False, allow_unicode=False),
            encoding="utf-8",
        )
        return path

    @classmethod
    def load(cls, path: Path) -> DiscoveryGuidance:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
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

    def save(self, path: Path) -> Path:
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
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.model_validate(raw)
