"""Amazon Pharmacy Rocky Bridge entrypoint (7 tools, deep link, in-process Google Voice OTP)."""

from __future__ import annotations

from typing import Any, Literal

from rocky_core.device import AndroidDevice
from rocky_core.mcp_app import RockyMcpApp

from .config import AppConfig
from .flows.auth import login_to_pharmacy_flow, open_pharmacy_flow, submit_verification_code_flow
from .flows.medications import get_active_medications_flow
from .flows.orders import get_orders_flow
from .models import ActiveMedicationsResult, LoginResult, NavigationResult, OrdersResult
from .selectors import detect_screen, extract_signed_in_user


def create_server(
    *,
    mcp_instance: Any = None,
    tool_prefix: str = "",
) -> RockyMcpApp:
    cfg = AppConfig.load()
    device = AndroidDevice(
        package_name=cfg.package_name,
        serial=cfg.android_serial,
        ui_timeout_seconds=cfg.ui_timeout_seconds,
    )
    app = RockyMcpApp(
        name="amazon-pharmacy",
        instructions=(
            "Controls Amazon Pharmacy inside the Amazon Android app via Rocky Bridge core runtime. "
            "Opens Pharmacy via tablet-safe deep link, signs in as the configured Rocky identity "
            "with automatic in-process Google Voice SMS OTP retrieval (12h/24h safe), and reads "
            "active medications (with verified detail drilldown) and upcoming/past orders."
        ),
        device=device,
        detect_screen=detect_screen,
        extract_signed_in_user=extract_signed_in_user,
        mcp_instance=mcp_instance,
        tool_prefix=tool_prefix,
    )

    @app.read_tool()
    def open_pharmacy() -> NavigationResult:
        """Open Amazon Pharmacy inside the Amazon Android app via deep link (tablet- & phone-safe)."""
        return open_pharmacy_flow(device, config=cfg)

    @app.read_tool(timeout_seconds=180.0)
    async def login(
        user: str | None = None,
        auto_fetch_otp: bool = True,
    ) -> LoginResult:
        """Sign into Amazon Pharmacy as the configured Rocky identity using automatic SMS OTP."""
        return await login_to_pharmacy_flow(
            device,
            config=cfg,
            user=user,
            auto_fetch_otp=auto_fetch_otp,
        )

    @app.read_tool()
    def submit_verification_code(code: str) -> LoginResult:
        """Manually submit a 6-digit Amazon Pharmacy security code if auto-OTP timed out."""
        return submit_verification_code_flow(device, code=code, config=cfg)

    @app.read_tool(timeout_seconds=180.0)
    def get_active_medications(
        include_details: bool = True,
        limit: int = 30,
    ) -> ActiveMedicationsResult:
        """Retrieve all active prescriptions in Amazon Pharmacy with full verified detail fields."""
        return get_active_medications_flow(
            device,
            config=cfg,
            include_details=include_details,
            limit=limit,
        )

    @app.read_tool(timeout_seconds=150.0)
    def get_orders(
        filter: Literal["all", "upcoming", "past"] = "all",
        include_details: bool = True,
        limit: int = 30,
    ) -> OrdersResult:
        """Retrieve upcoming and/or past Amazon Pharmacy orders with optional tracking details."""
        return get_orders_flow(
            device,
            config=cfg,
            order_filter=filter,
            include_details=include_details,
            limit=limit,
        )

    return app
