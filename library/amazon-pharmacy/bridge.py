"""Rocky Bridge MCP Server for Amazon Pharmacy (`com.amazon.mShop.android.shopping`).

Generated from `mcp_spec.md` (Phase A: Tier 1 Safe Autonomous + server-side policy guard).
Run over stdio via: `uv run rocky serve amazon-pharmacy`
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rocky_core.antigravity import replay_playbook_hybrid

from rocky_core.device import AndroidDevice
from rocky_core.mcp_app import RockyMcpApp, error_tool_result
from rocky_core.policies import DEFAULT_POLICIES_PATH, RockyPoliciesConfig
from rocky_core.profiles import RockyUserConfig, resolve_app_runtime

from .flows.tier1_safe import (
    open_pharmacy,
    get_active_medications,
    get_orders,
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
    """Create the standardized RockyMcpApp server for Amazon Pharmacy."""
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
    del ledger_path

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
        """Ensure Amazon Pharmacy is signed in using the locked fast-path playbook (0 tokens)."""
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

    @app.read_tool(name=app._prefixed('open_pharmacy'))
    def tool_open_pharmacy(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Navigate into Amazon Pharmacy store mode inside the Amazon app."""
        denied = _enforce_policy('open_pharmacy')
        if denied is not None:
            return denied
        return open_pharmacy(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_active_medications'))
    def tool_get_active_medications(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Read active prescriptions, dosage details, and insurance/retail pricing."""
        denied = _enforce_policy('get_active_medications')
        if denied is not None:
            return denied
        return get_active_medications(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_orders'))
    def tool_get_orders(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Read active and past Amazon Pharmacy prescription orders and shipment status."""
        denied = _enforce_policy('get_orders')
        if denied is not None:
            return denied
        return get_orders(dev, limit=limit, max_scrolls=max_scrolls)

    return app


def main() -> None:
    create_bridge_app().run_stdio()


if __name__ == "__main__":
    main()
