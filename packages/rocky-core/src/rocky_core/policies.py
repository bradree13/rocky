"""Local-only server-side Tier 2 pre-approval policies (`~/.config/rocky/policies.yaml`).

Fail-closed by default (`default_tier2_mode: require_intervention`). Never committed to git.
Keyed by canonical Android APK package name (with optional MCP name fallback).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from .secrets import DEFAULT_ROCKY_DIR

DEFAULT_POLICIES_PATH = DEFAULT_ROCKY_DIR / "policies.yaml"

Tier2PolicyMode = Literal["require_intervention", "pre_approved_with_limits"]


class Tier2FeaturePolicy(BaseModel):
    """Per-feature server-side enforcement policy for a Tier 2 commitment tool."""

    mode: Tier2PolicyMode = "require_intervention"
    max_order_total_usd: float | None = None
    allowed_recipients: list[str] = Field(default_factory=list)
    max_executions_per_day: int | None = None
    require_intervention_if_exceeded: bool = True
    notes: str = ""


class RockyPoliciesConfig(BaseModel):
    """Root schema for `~/.config/rocky/policies.yaml`."""

    schema_version: str = "1.0"
    default_tier2_mode: Tier2PolicyMode = "require_intervention"
    # Keyed by canonical APK package name -> feature_id -> Tier2FeaturePolicy
    apps: dict[str, dict[str, Tier2FeaturePolicy]] = Field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> RockyPoliciesConfig:
        env_path = os.environ.get("ROCKY_POLICIES_PATH")
        resolved = (path or (Path(env_path).expanduser() if env_path else DEFAULT_POLICIES_PATH)).expanduser()
        if not resolved.is_file():
            return cls()
        raw = yaml.safe_load(resolved.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return cls()
        return cls.model_validate(raw)

    def save(self, path: Path | None = None) -> Path:
        resolved = (path or DEFAULT_POLICIES_PATH).expanduser()
        resolved.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(resolved.parent, 0o700)
        except OSError:
            pass
        payload = yaml.safe_dump(
            self.model_dump(exclude_none=True),
            sort_keys=False,
            allow_unicode=False,
        )
        tmp = resolved.with_suffix(".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, resolved)
        return resolved

    def get_feature_policy(
        self,
        *,
        package_name: str,
        feature_id: str,
        mcp_name: str | None = None,
    ) -> Tier2FeaturePolicy:
        """Fail-closed policy lookup by APK package name (with optional MCP name fallback)."""
        app_map = self.apps.get(package_name) or (self.apps.get(mcp_name) if mcp_name else None) or {}
        if feature_id in app_map:
            return app_map[feature_id]
        return Tier2FeaturePolicy(mode=self.default_tier2_mode)

    def set_feature_policy(
        self,
        *,
        package_name: str,
        feature_id: str,
        policy: Tier2FeaturePolicy,
    ) -> None:
        self.apps.setdefault(package_name, {})[feature_id] = policy
