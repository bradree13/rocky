"""Rocky Bridge MCP Server for Included Health (`com.grandroundshealth.m`).

Generated from `mcp_spec.md` (Phase B: Tier 1 Safe + Tier 2 Server-Side Gated + server-side policy guard).
Run over stdio via: `uv run rocky serve included-health`
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rocky_core.antigravity import replay_playbook_hybrid
from rocky_core.approval import ApprovalEngine
from rocky_core.device import AndroidDevice
from rocky_core.mcp_app import RockyMcpApp, error_tool_result
from rocky_core.policies import DEFAULT_POLICIES_PATH, RockyPoliciesConfig
from rocky_core.profiles import RockyUserConfig, resolve_app_runtime

from .flows.tier1_safe import (
    get_documents,
    read_document,
    get_labs_and_imaging,
    get_prescriptions,
    get_cases,
    get_doctor_recommendations,
    get_claims_history,
    list_messages,
    read_message,
)
from .flows.tier2_gated import (
    prepare_send_message,
    commit_send_message,
)
from .selectors import APP_LABEL, FORBIDDEN_FEATURES, MCP_NAME, PACKAGE_NAME, detect_screen

BRIDGE_DIR = Path(__file__).resolve().parent


def create_bridge_app(
    *,
    device: AndroidDevice | None = None,
    serial: str | None = None,
    policies_path: Path | None = None,
    ledger_path: Path | None = None,
    tool_prefix: str = "",
) -> RockyMcpApp:
    """Create the standardized RockyMcpApp server for Included Health."""
    cfg = RockyUserConfig.load()
    runtime = resolve_app_runtime(app_slug=MCP_NAME, package_name=PACKAGE_NAME, user_config=cfg)
    dev = device or AndroidDevice(package_name=PACKAGE_NAME, serial=serial or runtime.device_serial)
    pol_path = policies_path or DEFAULT_POLICIES_PATH

    app = RockyMcpApp(
        name=MCP_NAME,
        instructions=(
            f"Rocky Bridge MCP server for {APP_LABEL} ({PACKAGE_NAME}). "
            "Enforces server-side permissions from ~/.config/rocky/policies.yaml."
        ),
        device=dev,
        detect_screen=detect_screen,
        tool_prefix=tool_prefix,
    )
    approval_engine = ApprovalEngine(
        package_name=PACKAGE_NAME,
        mcp_name=MCP_NAME,
        policies_path=pol_path,
        ledger_path=ledger_path,
    )
    app.register_approval_tools(approval_engine)

    def _enforce_policy(feature_id: str) -> Any | None:
        if feature_id in FORBIDDEN_FEATURES:
            return error_tool_result(
                error_code="FORBIDDEN_BY_POLICY",
                message=f"Feature '{feature_id}' is forbidden for any agent to use.",
                recovery_hint="This action cannot be invoked by AI agents.",
            )
        pols = RockyPoliciesConfig.load(pol_path)
        if pols.is_forbidden(package_name=PACKAGE_NAME, feature_id=feature_id, mcp_name=MCP_NAME):
            return error_tool_result(
                error_code="FORBIDDEN_BY_POLICY",
                message=f"Feature '{feature_id}' is marked forbidden in ~/.config/rocky/policies.yaml.",
                recovery_hint="Update policy via `rocky review` if you wish to permit this feature.",
            )
        return None

    @app.read_tool(name=app._prefixed("login"), acquire_lock=False)
    def tool_login(fast_only: bool = True) -> dict[str, Any]:
        """Ensure Included Health is signed in using the locked fast-path playbook (0 tokens)."""
        login_md = BRIDGE_DIR / "login.md"
        login_lock = BRIDGE_DIR / "login.lock.json"
        target_file = login_md if login_md.is_file() else login_lock
        if not target_file.is_file():
            return {"ok": True, "status": "no_login_playbook", "message": "No login playbook required."}
        res = replay_playbook_hybrid(
            target_file,
            target_serial=dev.resolved_serial(),
            mode="fast" if fast_only else "auto",
        )
        return {
            "ok": res.ok,
            "mode_used": res.mode_used,
            "message": res.message,
            "steps_executed": res.steps_executed,
        }

    @app.read_tool(name=app._prefixed('get_documents'))
    def tool_get_documents(limit: int = 25, max_scrolls: int = 2) -> Any:
        """List medical documents and uploaded records in Included Health."""
        denied = _enforce_policy('get_documents')
        if denied is not None:
            return denied
        return get_documents(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('read_document'))
    def tool_read_document(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Open and extract text from an Included Health document."""
        denied = _enforce_policy('read_document')
        if denied is not None:
            return denied
        return read_document(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_labs_and_imaging'))
    def tool_get_labs_and_imaging(limit: int = 25, max_scrolls: int = 2) -> Any:
        """List laboratory results and imaging reports."""
        denied = _enforce_policy('get_labs_and_imaging')
        if denied is not None:
            return denied
        return get_labs_and_imaging(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_prescriptions'))
    def tool_get_prescriptions(limit: int = 25, max_scrolls: int = 2) -> Any:
        """List current and historical prescriptions in Included Health."""
        denied = _enforce_policy('get_prescriptions')
        if denied is not None:
            return denied
        return get_prescriptions(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_cases'))
    def tool_get_cases(limit: int = 25, max_scrolls: int = 2) -> Any:
        """List active and closed care coordination cases."""
        denied = _enforce_policy('get_cases')
        if denied is not None:
            return denied
        return get_cases(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_doctor_recommendations'))
    def tool_get_doctor_recommendations(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Read provider recommendations prepared by Included Health."""
        denied = _enforce_policy('get_doctor_recommendations')
        if denied is not None:
            return denied
        return get_doctor_recommendations(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_claims_history'))
    def tool_get_claims_history(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Read insurance claims history and benefit breakdowns."""
        denied = _enforce_policy('get_claims_history')
        if denied is not None:
            return denied
        return get_claims_history(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('list_messages'))
    def tool_list_messages(limit: int = 25, max_scrolls: int = 2) -> Any:
        """List Included Health care team message threads."""
        denied = _enforce_policy('list_messages')
        if denied is not None:
            return denied
        return list_messages(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('read_message'))
    def tool_read_message(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Open a care team thread and read message contents."""
        denied = _enforce_policy('read_message')
        if denied is not None:
            return denied
        return read_message(dev, limit=limit, max_scrolls=max_scrolls)

    @app.write_tool(name=app._prefixed('send_message'), require_confirm=False)
    def tool_send_message(
        payload: str = "",
        recipient: str = "",
        note: str = "",
        max_expected_total_usd: float | None = None,
    ) -> Any:
        """Send a message to the Included Health care team (server-side gated). (Tier 2 server-side gated: stages preview & requires approval unless pre-approved within limits.)"""
        denied = _enforce_policy('send_message')
        if denied is not None:
            return denied
        return approval_engine.execute_or_stage(
            feature_id='send_message',
            tool_name='send_message',
            action_summary='Send Care Team Message',
            boundary_label='Send',
            arguments={
                "payload": payload,
                "recipient": recipient,
                "note": note,
                "max_expected_total_usd": max_expected_total_usd,
            },
            order_total_usd=max_expected_total_usd,
            recipient=recipient or None,
            prepare_fn=lambda: prepare_send_message(
                dev,
                payload=payload,
                recipient=recipient,
                note=note,
            ),
            commit_fn=lambda pending: commit_send_message(dev, pending),
        )

    return app


def main() -> None:
    create_bridge_app().run_stdio()


if __name__ == "__main__":
    main()
