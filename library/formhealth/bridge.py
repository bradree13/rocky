"""Rocky Bridge MCP Server for Formhealth (`co.formhealth`).

Generated from `mcp_spec.md` (Phase B: Tier 1 Safe + Tier 2 Server-Side Gated + server-side policy guard).
Run over stdio via: `uv run rocky serve formhealth`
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
    get_home_overview,
    list_medications,
    get_vitals_and_weight_history,
    list_messages,
    get_support_faqs,
    list_appointments,
    list_shared_resources,
    get_weight_history,
    get_home_tasks,
    get_health_data_sync_status,
    get_scheduling_preferences,
)
from .flows.tier2_gated import (
    prepare_log_blood_pressure,
    commit_log_blood_pressure,
    prepare_modify_appointment,
    commit_modify_appointment,
    prepare_request_medication_refill,
    commit_request_medication_refill,
    prepare_log_weight_entry,
    commit_log_weight_entry,
    prepare_add_food_log_entry,
    commit_add_food_log_entry,
    prepare_send_care_team_message,
    commit_send_care_team_message,
    prepare_request_prescription_refill,
    commit_request_prescription_refill,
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
    """Create the standardized RockyMcpApp server for Formhealth."""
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
        """Ensure Formhealth is signed in using the locked fast-path playbook (0 tokens)."""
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

    @app.read_tool(name=app._prefixed('get_home_overview'))
    def tool_get_home_overview(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Retrieve upcoming appointments, active tasks, and unread notifications from the Home screen."""
        denied = _enforce_policy('get_home_overview')
        if denied is not None:
            return denied
        return get_home_overview(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('list_medications'))
    def tool_list_medications(limit: int = 25, max_scrolls: int = 2) -> Any:
        """List recent and older prescribed medications along with their prescription dates."""
        denied = _enforce_policy('list_medications')
        if denied is not None:
            return denied
        return list_medications(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_vitals_and_weight_history'))
    def tool_get_vitals_and_weight_history(limit: int = 25, max_scrolls: int = 2) -> Any:
        """View your weight change history (last 30 days and all time) and blood pressure summary in Vitals."""
        denied = _enforce_policy('get_vitals_and_weight_history')
        if denied is not None:
            return denied
        return get_vitals_and_weight_history(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('list_messages'))
    def tool_list_messages(limit: int = 25, max_scrolls: int = 2) -> Any:
        """View available Support, Dietitian, and Medical messaging channels and read conversation history."""
        denied = _enforce_policy('list_messages')
        if denied is not None:
            return denied
        return list_messages(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_support_faqs'))
    def tool_get_support_faqs(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Browse help topics and quick answers for prescriptions, appointments, and account questions."""
        denied = _enforce_policy('get_support_faqs')
        if denied is not None:
            return denied
        return get_support_faqs(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('list_appointments'))
    def tool_list_appointments(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Lists upcoming appointments under each care team provider (such as Physician Assistant and Registered Dietitian) from the Home screen."""
        denied = _enforce_policy('list_appointments')
        if denied is not None:
            return denied
        return list_appointments(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('list_shared_resources'))
    def tool_list_shared_resources(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Reads educational resources shared with you in the Resources section of the Home screen."""
        denied = _enforce_policy('list_shared_resources')
        if denied is not None:
            return denied
        return list_shared_resources(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_weight_history'))
    def tool_get_weight_history(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Retrieves weight change summaries and historical weight entries (last 30 days and all time) from the Vitals screen."""
        denied = _enforce_policy('get_weight_history')
        if denied is not None:
            return denied
        return get_weight_history(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_home_tasks'))
    def tool_get_home_tasks(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Reads pending tasks and unread notification items shown on the Home screen."""
        denied = _enforce_policy('get_home_tasks')
        if denied is not None:
            return denied
        return get_home_tasks(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_health_data_sync_status'))
    def tool_get_health_data_sync_status(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Checks connected health data sync status and last reading information (such as Blood Glucose) under Settings."""
        denied = _enforce_policy('get_health_data_sync_status')
        if denied is not None:
            return denied
        return get_health_data_sync_status(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_scheduling_preferences'))
    def tool_get_scheduling_preferences(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Reads your saved weekday availability preferences from the Settings screen."""
        denied = _enforce_policy('get_scheduling_preferences')
        if denied is not None:
            return denied
        return get_scheduling_preferences(dev, limit=limit, max_scrolls=max_scrolls)

    @app.write_tool(name=app._prefixed('log_blood_pressure'), require_confirm=False)
    def tool_log_blood_pressure(
        payload: str = "",
        recipient: str = "",
        note: str = "",
        max_expected_total_usd: float | None = None,
    ) -> Any:
        """Record a new blood pressure reading in the Vitals section. (Tier 2 server-side gated: stages preview & requires approval unless pre-approved within limits.)"""
        denied = _enforce_policy('log_blood_pressure')
        if denied is not None:
            return denied
        return approval_engine.execute_or_stage(
            feature_id='log_blood_pressure',
            tool_name='log_blood_pressure',
            action_summary='Log Blood Pressure',
            boundary_label=None,
            arguments={
                "payload": payload,
                "recipient": recipient,
                "note": note,
                "max_expected_total_usd": max_expected_total_usd,
            },
            order_total_usd=max_expected_total_usd,
            recipient=recipient or None,
            prepare_fn=lambda: prepare_log_blood_pressure(
                dev,
                payload=payload,
                recipient=recipient,
                note=note,
            ),
            commit_fn=lambda pending: commit_log_blood_pressure(dev, pending),
        )

    @app.write_tool(name=app._prefixed('modify_appointment'), require_confirm=False)
    def tool_modify_appointment(
        payload: str = "",
        recipient: str = "",
        note: str = "",
        max_expected_total_usd: float | None = None,
    ) -> Any:
        """Modify or reschedule an upcoming appointment with your care provider. (Tier 2 server-side gated: stages preview & requires approval unless pre-approved within limits.)"""
        denied = _enforce_policy('modify_appointment')
        if denied is not None:
            return denied
        return approval_engine.execute_or_stage(
            feature_id='modify_appointment',
            tool_name='modify_appointment',
            action_summary='Modify or Reschedule Appointment',
            boundary_label='Reschedule',
            arguments={
                "payload": payload,
                "recipient": recipient,
                "note": note,
                "max_expected_total_usd": max_expected_total_usd,
            },
            order_total_usd=max_expected_total_usd,
            recipient=recipient or None,
            prepare_fn=lambda: prepare_modify_appointment(
                dev,
                payload=payload,
                recipient=recipient,
                note=note,
            ),
            commit_fn=lambda pending: commit_modify_appointment(dev, pending),
        )

    @app.write_tool(name=app._prefixed('request_medication_refill'), require_confirm=False)
    def tool_request_medication_refill(
        payload: str = "",
        recipient: str = "",
        note: str = "",
        max_expected_total_usd: float | None = None,
    ) -> Any:
        """Submit a prescription refill request for a current or other medication. (Tier 2 server-side gated: stages preview & requires approval unless pre-approved within limits.)"""
        denied = _enforce_policy('request_medication_refill')
        if denied is not None:
            return denied
        return approval_engine.execute_or_stage(
            feature_id='request_medication_refill',
            tool_name='request_medication_refill',
            action_summary='Request Medication Refill',
            boundary_label='Request Refill',
            arguments={
                "payload": payload,
                "recipient": recipient,
                "note": note,
                "max_expected_total_usd": max_expected_total_usd,
            },
            order_total_usd=max_expected_total_usd,
            recipient=recipient or None,
            prepare_fn=lambda: prepare_request_medication_refill(
                dev,
                payload=payload,
                recipient=recipient,
                note=note,
            ),
            commit_fn=lambda pending: commit_request_medication_refill(dev, pending),
        )

    @app.write_tool(name=app._prefixed('log_weight_entry'), require_confirm=False)
    def tool_log_weight_entry(
        payload: str = "",
        recipient: str = "",
        note: str = "",
        max_expected_total_usd: float | None = None,
    ) -> Any:
        """Add a new weight measurement to your Vitals weight history. (Tier 2 server-side gated: stages preview & requires approval unless pre-approved within limits.)"""
        denied = _enforce_policy('log_weight_entry')
        if denied is not None:
            return denied
        return approval_engine.execute_or_stage(
            feature_id='log_weight_entry',
            tool_name='log_weight_entry',
            action_summary='Log Weight Entry',
            boundary_label=None,
            arguments={
                "payload": payload,
                "recipient": recipient,
                "note": note,
                "max_expected_total_usd": max_expected_total_usd,
            },
            order_total_usd=max_expected_total_usd,
            recipient=recipient or None,
            prepare_fn=lambda: prepare_log_weight_entry(
                dev,
                payload=payload,
                recipient=recipient,
                note=note,
            ),
            commit_fn=lambda pending: commit_log_weight_entry(dev, pending),
        )

    @app.write_tool(name=app._prefixed('add_food_log_entry'), require_confirm=False)
    def tool_add_food_log_entry(
        payload: str = "",
        recipient: str = "",
        note: str = "",
        max_expected_total_usd: float | None = None,
    ) -> Any:
        """Log a meal to your Food Log using text entry with optional meal type, date, and time. (Tier 2 server-side gated: stages preview & requires approval unless pre-approved within limits.)"""
        denied = _enforce_policy('add_food_log_entry')
        if denied is not None:
            return denied
        return approval_engine.execute_or_stage(
            feature_id='add_food_log_entry',
            tool_name='add_food_log_entry',
            action_summary='Add Food Log Entry',
            boundary_label='Submit',
            arguments={
                "payload": payload,
                "recipient": recipient,
                "note": note,
                "max_expected_total_usd": max_expected_total_usd,
            },
            order_total_usd=max_expected_total_usd,
            recipient=recipient or None,
            prepare_fn=lambda: prepare_add_food_log_entry(
                dev,
                payload=payload,
                recipient=recipient,
                note=note,
            ),
            commit_fn=lambda pending: commit_add_food_log_entry(dev, pending),
        )

    @app.write_tool(name=app._prefixed('send_care_team_message'), require_confirm=False)
    def tool_send_care_team_message(
        payload: str = "",
        recipient: str = "",
        note: str = "",
        max_expected_total_usd: float | None = None,
    ) -> Any:
        """Send a message to the Support, Dietitian, or Medical team channel. (Tier 2 server-side gated: stages preview & requires approval unless pre-approved within limits.)"""
        denied = _enforce_policy('send_care_team_message')
        if denied is not None:
            return denied
        return approval_engine.execute_or_stage(
            feature_id='send_care_team_message',
            tool_name='send_care_team_message',
            action_summary='Send Message to Care Team',
            boundary_label=None,
            arguments={
                "payload": payload,
                "recipient": recipient,
                "note": note,
                "max_expected_total_usd": max_expected_total_usd,
            },
            order_total_usd=max_expected_total_usd,
            recipient=recipient or None,
            prepare_fn=lambda: prepare_send_care_team_message(
                dev,
                payload=payload,
                recipient=recipient,
                note=note,
            ),
            commit_fn=lambda pending: commit_send_care_team_message(dev, pending),
        )

    @app.write_tool(name=app._prefixed('request_prescription_refill'), require_confirm=False)
    def tool_request_prescription_refill(
        payload: str = "",
        recipient: str = "",
        note: str = "",
        max_expected_total_usd: float | None = None,
    ) -> Any:
        """Submits a prescription refill request for a current or other medication. (Tier 2 server-side gated: stages preview & requires approval unless pre-approved within limits.)"""
        denied = _enforce_policy('request_prescription_refill')
        if denied is not None:
            return denied
        return approval_engine.execute_or_stage(
            feature_id='request_prescription_refill',
            tool_name='request_prescription_refill',
            action_summary='Request Prescription Refill',
            boundary_label='Request Refill',
            arguments={
                "payload": payload,
                "recipient": recipient,
                "note": note,
                "max_expected_total_usd": max_expected_total_usd,
            },
            order_total_usd=max_expected_total_usd,
            recipient=recipient or None,
            prepare_fn=lambda: prepare_request_prescription_refill(
                dev,
                payload=payload,
                recipient=recipient,
                note=note,
            ),
            commit_fn=lambda pending: commit_request_prescription_refill(dev, pending),
        )

    return app


def main() -> None:
    create_bridge_app().run_stdio()


if __name__ == "__main__":
    main()
