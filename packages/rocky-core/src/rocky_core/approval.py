"""Server-side Tier 2 Approval & Pre-Approval Engine (`Prepare -> Approve -> Commit`).

Because MCP tool annotations (`destructiveHint`, `readOnlyHint`) are advisory only,
ALL Tier 2 safety enforcement lives server-side in this module:

1. Fail-closed policy lookup against `~/.config/rocky/policies.yaml` (keyed by APK package).
2. Hard denial of `forbidden` features before touching the Android tablet.
3. Server-side evaluation of pre-approval limits (`max_order_total_usd`,
   `allowed_recipients`, `max_executions_per_day`) backed by a 0600 local execution ledger.
4. Cryptographically signed (HMAC-SHA256), time-bounded (default 5m TTL), single-use
   `PendingApproval` tokens pinned to `screen_digest = sha256(app_nodes)` to prevent
   TOCTOU / bait-and-switch screen or price drift between Prepare and Commit.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .device import UiNode
from .policies import DEFAULT_POLICIES_PATH, RockyPoliciesConfig, Tier2FeaturePolicy
from .secrets import DEFAULT_KEY_PATH, DEFAULT_ROCKY_DIR
from .selectors import app_nodes

DEFAULT_LEDGER_PATH = DEFAULT_ROCKY_DIR / "approval_ledger.json"
DEFAULT_APPROVAL_TTL_SECONDS = 300

_PRICE_RE = re.compile(r"\$\s*([0-9]{1,5}(?:,[0-9]{3})*(?:\.[0-9]{2})?)")


class ApprovalError(RuntimeError):
    """Base error raised by the server-side Tier 2 Approval Engine."""

    error_code: str = "APPROVAL_ERROR"
    recovery_hint: str = "Inspect the current screen and retry the staged approval workflow."

    def __init__(self, message: str, *, error_code: str | None = None, recovery_hint: str | None = None) -> None:
        super().__init__(message)
        if error_code:
            self.error_code = error_code
        if recovery_hint:
            self.recovery_hint = recovery_hint


class ApprovalForbiddenError(ApprovalError):
    error_code = "FORBIDDEN_BY_POLICY"
    recovery_hint = "This feature is marked forbidden in ~/.config/rocky/policies.yaml. Do not retry."


class ApprovalDeniedError(ApprovalError):
    error_code = "POLICY_LIMIT_EXCEEDED"
    recovery_hint = "Request exceeded local policy limits and escalation is disabled."


class ApprovalNotFoundError(ApprovalError):
    error_code = "APPROVAL_NOT_FOUND"
    recovery_hint = "Stage the action again to obtain a fresh approval_id."


class ApprovalExpiredError(ApprovalError):
    error_code = "APPROVAL_EXPIRED"
    recovery_hint = "The approval token expired. Re-stage the action and confirm the updated preview."


class ApprovalAlreadyUsedError(ApprovalError):
    error_code = "APPROVAL_ALREADY_CONSUMED"
    recovery_hint = "Approval tokens are single-use. Stage a new action if another execution is needed."


class ApprovalTamperedError(ApprovalError):
    error_code = "APPROVAL_SIGNATURE_INVALID"
    recovery_hint = "Approval signature verification failed. Stage a fresh action."


class ApprovalScreenChangedError(ApprovalError):
    error_code = "SCREEN_CHANGED_BEFORE_COMMIT"
    recovery_hint = (
        "The live tablet screen or order total changed after staging. "
        "Re-stage the action and confirm the updated live preview with the user."
    )


def compute_screen_digest(nodes: Sequence[UiNode], package_name: str | None = None) -> str:
    """Compute a deterministic SHA-256 digest of non-system app nodes for TOCTOU defense."""
    scoped = app_nodes(nodes, package_name) if package_name else list(nodes)
    canonical = [
        (
            n.short_id,
            " ".join(n.text.split()),
            " ".join(n.content_desc.split()),
            n.clickable,
            n.enabled,
        )
        for n in scoped
        if n.text.strip() or n.content_desc.strip() or n.short_id
    ]
    raw = json.dumps(canonical, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def extract_order_total_usd(nodes: Sequence[UiNode], package_name: str | None = None) -> float | None:
    """Best-effort parser for total USD amount visible on a checkout/review screen."""
    scoped = app_nodes(nodes, package_name) if package_name else list(nodes)
    prioritized: list[float] = []
    fallback: list[float] = []
    for n in scoped:
        combined = f"{n.text} {n.content_desc}".strip()
        if not combined or "$" not in combined:
            continue
        lower = combined.lower()
        for m in _PRICE_RE.finditer(combined):
            try:
                val = float(m.group(1).replace(",", ""))
            except ValueError:
                continue
            if any(k in lower for k in ("total", "due", "subtotal", "amount", "pay", "copay")):
                prioritized.append(val)
            else:
                fallback.append(val)
    if prioritized:
        return max(prioritized)
    if fallback:
        return max(fallback)
    return None


def _normalize_recipient(value: str) -> str:
    cleaned = value.strip().lower()
    digits = re.sub(r"[^0-9+]", "", cleaned)
    if len(digits) >= 7 and not any(ch.isalpha() for ch in cleaned):
        return digits
    return " ".join(cleaned.split())


class PolicyDecision(BaseModel):
    """Result of evaluating a feature invocation against local `policies.yaml`."""

    decision: Literal["auto_approved", "pre_approved", "require_intervention", "denied", "forbidden"]
    policy_mode: str
    escalation_reasons: list[str] = Field(default_factory=list)
    pre_approved_rule: str | None = None
    daily_count: int = 0
    daily_limit: int | None = None


class PendingApproval(BaseModel):
    """Cryptographically signed, single-use Tier 2 pending action staged on the tablet."""

    approval_id: str
    package_name: str
    mcp_name: str
    feature_id: str
    tool_name: str
    action_summary: str
    boundary_label: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    preview: dict[str, Any] = Field(default_factory=dict)
    screen_digest: str
    order_total_usd: float | None = None
    recipient: str | None = None
    escalation_reasons: list[str] = Field(default_factory=list)
    created_at: str
    expires_at: str
    signature: str
    consumed: bool = False
    cancelled: bool = False

    def to_agent_payload(self) -> dict[str, Any]:
        return {
            "status": "awaiting_user_approval",
            "approval_id": self.approval_id,
            "package_name": self.package_name,
            "mcp_name": self.mcp_name,
            "feature_id": self.feature_id,
            "tool_name": self.tool_name,
            "action_summary": self.action_summary,
            "boundary_label": self.boundary_label,
            "preview": self.preview,
            "screen_digest": self.screen_digest,
            "order_total_usd": self.order_total_usd,
            "recipient": self.recipient,
            "escalation_reasons": self.escalation_reasons,
            "expires_at": self.expires_at,
            "next_step": (
                "Present this preview to the human user and obtain explicit confirmation. "
                f"Only after confirmation, call approve_pending_action(approval_id={self.approval_id!r}). "
                f"To abort, call cancel_pending_action(approval_id={self.approval_id!r})."
            ),
        }


class DailyExecutionLedger:
    """Local 0600 JSON ledger tracking UTC daily commit counts per `(package_name, feature_id)`."""

    def __init__(self, ledger_path: Path = DEFAULT_LEDGER_PATH) -> None:
        self.ledger_path = ledger_path.expanduser()

    def _today_key(self, now: datetime | None = None) -> str:
        dt = now or datetime.now(timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")

    def _load(self) -> dict[str, Any]:
        if not self.ledger_path.is_file():
            return {"counts": {}, "history": []}
        try:
            raw = json.loads(self.ledger_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("counts", {})
                raw.setdefault("history", [])
                return raw
        except (OSError, json.JSONDecodeError):
            pass
        return {"counts": {}, "history": []}

    def _save(self, data: dict[str, Any]) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.ledger_path.parent, 0o700)
        except OSError:
            pass
        tmp = self.ledger_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.ledger_path)

    def get_today_count(
        self,
        *,
        package_name: str,
        feature_id: str,
        now: datetime | None = None,
    ) -> int:
        data = self._load()
        day = self._today_key(now)
        key = f"{day}::{package_name}::{feature_id}"
        return int(data.get("counts", {}).get(key, 0))

    def increment(
        self,
        *,
        package_name: str,
        feature_id: str,
        detail: str | None = None,
        now: datetime | None = None,
    ) -> int:
        dt = now or datetime.now(timezone.utc)
        day = self._today_key(dt)
        data = self._load()
        key = f"{day}::{package_name}::{feature_id}"
        counts = data.setdefault("counts", {})
        new_count = int(counts.get(key, 0)) + 1
        counts[key] = new_count
        history = data.setdefault("history", [])
        history.append(
            {
                "timestamp": dt.astimezone(timezone.utc).isoformat(),
                "package_name": package_name,
                "feature_id": feature_id,
                "detail": (detail or "")[:200],
            }
        )
        # Keep recent audit history bounded
        if len(history) > 500:
            data["history"] = history[-500:]
        self._save(data)
        return new_count


class ApprovalEngine:
    """Server-side Tier 2 Approval & Pre-Approval Gate for Rocky Bridge MCP servers."""

    def __init__(
        self,
        *,
        package_name: str,
        mcp_name: str,
        policies_path: Path | None = None,
        ledger_path: Path | None = None,
        signing_key: bytes | None = None,
        default_ttl_seconds: int = DEFAULT_APPROVAL_TTL_SECONDS,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.package_name = package_name
        self.mcp_name = mcp_name
        self.policies_path = policies_path
        self.ledger = DailyExecutionLedger(ledger_path or DEFAULT_LEDGER_PATH)
        self.default_ttl_seconds = default_ttl_seconds
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._signing_key = signing_key or self._load_or_generate_signing_key()
        self._pending: dict[str, PendingApproval] = {}
        self._commit_handlers: dict[str, Callable[[PendingApproval], dict[str, Any]]] = {}

    def _load_or_generate_signing_key(self) -> bytes:
        try:
            key_path = DEFAULT_KEY_PATH.expanduser()
            if key_path.is_file():
                raw = key_path.read_bytes().strip()
                if raw:
                    return hashlib.sha256(b"rocky-approval-hmac-v1:" + raw).digest()
        except OSError:
            pass
        return secrets.token_bytes(32)

    def _sign_fields(
        self,
        *,
        approval_id: str,
        package_name: str,
        feature_id: str,
        screen_digest: str,
        expires_at: str,
    ) -> str:
        msg = f"{approval_id}|{package_name}|{feature_id}|{screen_digest}|{expires_at}".encode("utf-8")
        return hmac.new(self._signing_key, msg, hashlib.sha256).hexdigest()

    def load_policies(self) -> RockyPoliciesConfig:
        return RockyPoliciesConfig.load(self.policies_path)

    def get_policy(self, feature_id: str) -> Tier2FeaturePolicy:
        return self.load_policies().get_feature_policy(
            package_name=self.package_name,
            feature_id=feature_id,
            mcp_name=self.mcp_name,
        )

    def evaluate_policy(
        self,
        feature_id: str,
        *,
        order_total_usd: float | None = None,
        recipient: str | None = None,
    ) -> PolicyDecision:
        """Fail-closed server-side policy evaluation against `~/.config/rocky/policies.yaml`."""
        policy = self.get_policy(feature_id)
        now = self._clock()
        today_count = self.ledger.get_today_count(
            package_name=self.package_name,
            feature_id=feature_id,
            now=now,
        )

        if policy.mode == "forbidden":
            return PolicyDecision(
                decision="forbidden",
                policy_mode=policy.mode,
                escalation_reasons=["Feature is explicitly forbidden by local policies.yaml."],
                daily_count=today_count,
                daily_limit=policy.max_executions_per_day,
            )

        if policy.mode == "auto_approved":
            # Even auto_approved respects max_executions_per_day if explicitly configured
            if policy.max_executions_per_day is not None and today_count >= policy.max_executions_per_day:
                reason = (
                    f"Daily execution limit reached ({today_count}/{policy.max_executions_per_day}) "
                    f"for {feature_id}."
                )
                return PolicyDecision(
                    decision="require_intervention" if policy.require_intervention_if_exceeded else "denied",
                    policy_mode=policy.mode,
                    escalation_reasons=[reason],
                    daily_count=today_count,
                    daily_limit=policy.max_executions_per_day,
                )
            return PolicyDecision(
                decision="auto_approved",
                policy_mode=policy.mode,
                pre_approved_rule=f"{self.package_name}.{feature_id}:auto_approved",
                daily_count=today_count,
                daily_limit=policy.max_executions_per_day,
            )

        if policy.mode in ("require_approval_prior", "pre_approved_with_limits"):
            reasons: list[str] = []
            if policy.max_order_total_usd is not None:
                if order_total_usd is None:
                    reasons.append(
                        f"Order total USD could not be verified against limit (${policy.max_order_total_usd:.2f})."
                    )
                elif order_total_usd > policy.max_order_total_usd:
                    reasons.append(
                        f"Order total ${order_total_usd:.2f} exceeds pre-approved limit "
                        f"${policy.max_order_total_usd:.2f}."
                    )

            if policy.allowed_recipients:
                allowed_norm = {_normalize_recipient(r) for r in policy.allowed_recipients}
                if not recipient or _normalize_recipient(recipient) not in allowed_norm:
                    reasons.append(
                        f"Recipient {recipient!r} is not in pre-approved allowed_recipients."
                    )

            if policy.max_executions_per_day is not None and today_count >= policy.max_executions_per_day:
                reasons.append(
                    f"Daily execution limit reached ({today_count}/{policy.max_executions_per_day})."
                )

            if not reasons:
                return PolicyDecision(
                    decision="pre_approved",
                    policy_mode=policy.mode,
                    pre_approved_rule=f"{self.package_name}.{feature_id}:{policy.mode}",
                    daily_count=today_count,
                    daily_limit=policy.max_executions_per_day,
                )

            return PolicyDecision(
                decision="require_intervention" if policy.require_intervention_if_exceeded else "denied",
                policy_mode=policy.mode,
                escalation_reasons=reasons,
                daily_count=today_count,
                daily_limit=policy.max_executions_per_day,
            )

        # Fail-closed default (`require_approval_during`, `require_intervention`, or unknown)
        return PolicyDecision(
            decision="require_intervention",
            policy_mode=policy.mode,
            escalation_reasons=["Policy requires live human approval before committing."],
            daily_count=today_count,
            daily_limit=policy.max_executions_per_day,
        )

    def prepare_pending_action(
        self,
        *,
        feature_id: str,
        tool_name: str,
        action_summary: str,
        screen_digest: str,
        preview: dict[str, Any],
        arguments: dict[str, Any] | None = None,
        boundary_label: str | None = None,
        order_total_usd: float | None = None,
        recipient: str | None = None,
        escalation_reasons: list[str] | None = None,
        commit_handler: Callable[[PendingApproval], dict[str, Any]] | None = None,
        ttl_seconds: int | None = None,
    ) -> PendingApproval:
        """Issue a signed, time-bounded, single-use approval token pinned to `screen_digest`."""
        now = self._clock()
        ttl = ttl_seconds or self.default_ttl_seconds
        approval_id = f"apr_{secrets.token_hex(6)}"
        created_at = now.astimezone(timezone.utc).isoformat()
        expires_at = (now + timedelta(seconds=ttl)).astimezone(timezone.utc).isoformat()
        sig = self._sign_fields(
            approval_id=approval_id,
            package_name=self.package_name,
            feature_id=feature_id,
            screen_digest=screen_digest,
            expires_at=expires_at,
        )
        token = PendingApproval(
            approval_id=approval_id,
            package_name=self.package_name,
            mcp_name=self.mcp_name,
            feature_id=feature_id,
            tool_name=tool_name,
            action_summary=action_summary,
            boundary_label=boundary_label,
            arguments=dict(arguments or {}),
            preview=dict(preview),
            screen_digest=screen_digest,
            order_total_usd=order_total_usd,
            recipient=recipient,
            escalation_reasons=list(escalation_reasons or []),
            created_at=created_at,
            expires_at=expires_at,
            signature=sig,
        )
        self._pending[approval_id] = token
        if commit_handler is not None:
            self._commit_handlers[approval_id] = commit_handler
        return token

    def verify_and_consume(
        self,
        approval_id: str,
        *,
        current_screen_digest: str | None = None,
        current_order_total_usd: float | None = None,
        require_screen_match: bool = True,
    ) -> PendingApproval:
        """Verify HMAC signature, TTL, single-use status, live policy, and screen digest before commit."""
        token = self._pending.get(approval_id)
        if token is None:
            raise ApprovalNotFoundError(f"Unknown approval_id: {approval_id!r}")
        if token.cancelled:
            raise ApprovalAlreadyUsedError(f"Approval {approval_id!r} was cancelled.")
        if token.consumed:
            raise ApprovalAlreadyUsedError(f"Approval {approval_id!r} was already consumed.")

        # Re-check policy at commit time in case the user marked it forbidden mid-flight
        pol = self.get_policy(token.feature_id)
        if pol.mode == "forbidden":
            token.cancelled = True
            raise ApprovalForbiddenError(
                f"Feature '{token.feature_id}' was switched to forbidden in policies.yaml before commit."
            )

        expected_sig = self._sign_fields(
            approval_id=token.approval_id,
            package_name=token.package_name,
            feature_id=token.feature_id,
            screen_digest=token.screen_digest,
            expires_at=token.expires_at,
        )
        if not hmac.compare_digest(expected_sig, token.signature):
            raise ApprovalTamperedError(f"Invalid signature for approval_id {approval_id!r}.")

        now = self._clock().astimezone(timezone.utc)
        expires_dt = datetime.fromisoformat(token.expires_at)
        if now > expires_dt:
            raise ApprovalExpiredError(
                f"Approval {approval_id!r} expired at {token.expires_at}."
            )

        if require_screen_match and current_screen_digest is not None:
            if current_screen_digest != token.screen_digest:
                raise ApprovalScreenChangedError(
                    f"Live screen digest changed since staging ({token.screen_digest[:18]} -> "
                    f"{current_screen_digest[:18]}). Refusing blind commit."
                )

        if (
            token.order_total_usd is not None
            and current_order_total_usd is not None
            and abs(current_order_total_usd - token.order_total_usd) > 0.009
        ):
            raise ApprovalScreenChangedError(
                f"Live order total changed (${token.order_total_usd:.2f} -> ${current_order_total_usd:.2f}). "
                "Refusing blind commit."
            )

        # Mark consumed BEFORE returning to guarantee single-use semantics
        token.consumed = True
        return token

    def approve_and_commit(
        self,
        approval_id: str,
        *,
        current_screen_digest: str | None = None,
        current_order_total_usd: float | None = None,
        require_screen_match: bool = True,
    ) -> dict[str, Any]:
        """Verify a staged approval token, invoke its registered commit handler, and record execution."""
        token = self.verify_and_consume(
            approval_id,
            current_screen_digest=current_screen_digest,
            current_order_total_usd=current_order_total_usd,
            require_screen_match=require_screen_match,
        )
        handler = self._commit_handlers.pop(approval_id, None)
        if handler is None:
            raise ApprovalNotFoundError(
                f"No commit handler registered for approval_id {approval_id!r}."
            )
        commit_res = handler(token)
        daily_count = self.record_execution(
            token.feature_id,
            detail=f"approved:{approval_id}",
        )
        out = dict(commit_res)
        out.setdefault("status", "executed")
        out["approval_id"] = approval_id
        out["feature_id"] = token.feature_id
        out["daily_execution_count"] = daily_count
        return out

    def cancel_pending(self, approval_id: str) -> dict[str, Any]:
        token = self._pending.get(approval_id)
        if token is None:
            raise ApprovalNotFoundError(f"Unknown approval_id: {approval_id!r}")
        token.cancelled = True
        self._commit_handlers.pop(approval_id, None)
        return {
            "status": "cancelled",
            "approval_id": approval_id,
            "feature_id": token.feature_id,
        }

    def list_pending(self) -> list[dict[str, Any]]:
        now = self._clock().astimezone(timezone.utc)
        active: list[dict[str, Any]] = []
        for token in self._pending.values():
            if token.consumed or token.cancelled:
                continue
            expires_dt = datetime.fromisoformat(token.expires_at)
            if now > expires_dt:
                continue
            active.append(token.to_agent_payload())
        return active

    def record_execution(self, feature_id: str, *, detail: str | None = None) -> int:
        return self.ledger.increment(
            package_name=self.package_name,
            feature_id=feature_id,
            detail=detail,
            now=self._clock(),
        )

    def execute_or_stage(
        self,
        *,
        feature_id: str,
        tool_name: str,
        action_summary: str,
        boundary_label: str | None,
        arguments: dict[str, Any],
        prepare_fn: Callable[[], dict[str, Any]],
        commit_fn: Callable[[PendingApproval], dict[str, Any]],
        order_total_usd: float | None = None,
        recipient: str | None = None,
    ) -> dict[str, Any]:
        """Unified server-side Tier 2 gate: evaluate policy -> stage -> auto-commit or await approval.

        `prepare_fn()` MUST navigate up to (and strictly stop before) the final commitment button
        and return a dict containing at minimum `{"screen_digest": ..., "preview": ...}` (and
        optionally `"order_total_usd"` / `"recipient"` extracted live from the tablet).
        """
        # 1. Pre-flight check: immediately reject forbidden before touching the tablet
        pre_decision = self.evaluate_policy(
            feature_id,
            order_total_usd=order_total_usd,
            recipient=recipient,
        )
        if pre_decision.decision == "forbidden":
            raise ApprovalForbiddenError(
                f"Feature '{feature_id}' is forbidden by ~/.config/rocky/policies.yaml."
            )

        # 2. Always run prepare_fn() first (never taps final commit button!) so we extract live preview
        staged = prepare_fn()
        screen_digest = str(staged.get("screen_digest") or "")
        if not screen_digest:
            screen_digest = "sha256:" + hashlib.sha256(
                json.dumps(staged, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()

        live_total = staged.get("order_total_usd")
        effective_total = float(live_total) if live_total is not None else order_total_usd
        effective_recipient = str(staged.get("recipient") or recipient or "").strip() or None

        # 3. Re-evaluate policy using LIVE extracted screen values (defeats spoofed arguments!)
        decision = self.evaluate_policy(
            feature_id,
            order_total_usd=effective_total,
            recipient=effective_recipient,
        )
        if decision.decision == "forbidden":
            raise ApprovalForbiddenError(
                f"Feature '{feature_id}' is forbidden by ~/.config/rocky/policies.yaml."
            )
        if decision.decision == "denied":
            raise ApprovalDeniedError(
                " ".join(decision.escalation_reasons)
                or f"Policy denied execution of '{feature_id}'."
            )

        # 4. If auto_approved or pre_approved within all live limits -> commit immediately & log
        if decision.decision in ("auto_approved", "pre_approved"):
            ephemeral = PendingApproval(
                approval_id=f"pre_{secrets.token_hex(6)}",
                package_name=self.package_name,
                mcp_name=self.mcp_name,
                feature_id=feature_id,
                tool_name=tool_name,
                action_summary=action_summary,
                boundary_label=boundary_label,
                arguments=dict(arguments),
                preview=dict(staged.get("preview") or staged),
                screen_digest=screen_digest,
                order_total_usd=effective_total,
                recipient=effective_recipient,
                created_at=self._clock().astimezone(timezone.utc).isoformat(),
                expires_at=self._clock().astimezone(timezone.utc).isoformat(),
                signature="pre_approved",
                consumed=True,
            )
            commit_res = commit_fn(ephemeral)
            daily_count = self.record_execution(
                feature_id,
                detail=f"pre_approved:{decision.pre_approved_rule}",
            )
            out = dict(commit_res)
            out.setdefault("status", "executed")
            out["pre_approved_by"] = decision.pre_approved_rule
            out["feature_id"] = feature_id
            out["daily_execution_count"] = daily_count
            return out

        # 5. Default (fail-closed): stage pending approval token & return live preview to agent
        pending = self.prepare_pending_action(
            feature_id=feature_id,
            tool_name=tool_name,
            action_summary=action_summary,
            screen_digest=screen_digest,
            preview=dict(staged.get("preview") or staged),
            arguments=arguments,
            boundary_label=boundary_label,
            order_total_usd=effective_total,
            recipient=effective_recipient,
            escalation_reasons=decision.escalation_reasons,
            commit_handler=commit_fn,
        )
        return pending.to_agent_payload()
