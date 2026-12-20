"""Dignity Health Rocky Bridge entrypoint (12 tools, Android 16 tablet-safe, shared Gmail OTP)."""

from __future__ import annotations

from typing import Any, Literal

from rocky_core.device import AndroidDevice
from rocky_core.mcp_app import RockyMcpApp

from .config import AppConfig
from .flows.appointments import get_appointments_flow, request_appointment_flow
from .flows.auth import login_to_app, submit_verification_code_flow
from .flows.medications import get_medications_flow
from .flows.messaging import list_messages_flow, read_message_flow, send_message_flow
from .flows.results import get_results_flow
from .flows.visits import get_visit_summaries_flow
from .models import (
    AppointmentRequestResult,
    AppointmentsResult,
    LoginResult,
    MedicationsResult,
    MessagesListResult,
    ReadMessageResult,
    ResultsResponse,
    SendMessageResult,
    VisitSummariesResponse,
)
from .selectors import detect_screen


def create_server(
    *,
    mcp_instance: Any = None,
    tool_prefix: str = "",
) -> RockyMcpApp:
    cfg = AppConfig.from_env()
    device = AndroidDevice(
        package_name=cfg.package_name,
        serial=cfg.android_serial,
        ui_timeout_seconds=cfg.ui_timeout_seconds,
    )
    app = RockyMcpApp(
        name="dignity-health-app",
        instructions=(
            "Controls the Dignity Health / CommonSpirit Android app via Rocky Bridge core runtime "
            "(Android 16 tablet-safe dynamic bounds, launcher taskbar filtering, DeviceLock, "
            "and shared Gmail OTP channel)."
        ),
        device=device,
        detect_screen=detect_screen,
        mcp_instance=mcp_instance,
        tool_prefix=tool_prefix,
    )

    @app.read_tool(timeout_seconds=180.0)
    def login(
        username: str | None = None,
        password: str | None = None,
        email: str | None = None,
        auto_fetch_otp: bool = True,
        force_restart: bool = False,
    ) -> LoginResult:
        """Sign into Dignity Health using shared Rocky identity credentials and optional Gmail 2FA."""
        return login_to_app(
            device,
            config=cfg,
            username=username,
            password=password,
            email=email,
            auto_fetch_otp=auto_fetch_otp,
            force_restart=force_restart,
        )

    @app.read_tool()
    def submit_verification_code(code: str) -> LoginResult:
        """Submit a 6-digit CommonSpirit 2FA verification code manually."""
        return submit_verification_code_flow(device, code=code)

    @app.read_tool()
    def get_medications(include_details: bool = True) -> MedicationsResult:
        """Retrieve current medications from Dignity Health."""
        return get_medications_flow(device, include_details=include_details)

    @app.read_tool()
    def get_results(
        start_date: str | None = None,
        end_date: str | None = None,
        include_details: bool = False,
    ) -> ResultsResponse:
        """Retrieve lab and test results (tablet- and phone-safe dynamic layout bounds)."""
        return get_results_flow(
            device,
            start_date=start_date,
            end_date=end_date,
            include_details=include_details,
        )

    @app.read_tool()
    def get_visit_summaries(
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> VisitSummariesResponse:
        """Retrieve past visit summaries from Dignity Health."""
        return get_visit_summaries_flow(device, start_date=start_date, end_date=end_date)

    @app.read_tool()
    def list_messages(
        folder: Literal["inbox", "sent", "trash"] = "inbox",
        limit: int = 20,
    ) -> MessagesListResult:
        """List messages in a Dignity Health folder."""
        return list_messages_flow(device, folder=folder, limit=limit)

    @app.read_tool()
    def read_message(
        subject_or_sender: str | None = None,
        message_index: int | None = None,
        folder: Literal["inbox", "sent", "trash"] = "inbox",
    ) -> ReadMessageResult:
        """Open and read a Dignity Health message."""
        return read_message_flow(
            device,
            subject_or_sender=subject_or_sender,
            message_index=message_index,
            folder=folder,
        )

    @app.write_tool(require_confirm=False)
    def send_message(
        subject: str,
        body: str,
        recipient_name: str | None = None,
        recipient_office: str | None = None,
        confirm: bool = False,
    ) -> SendMessageResult:
        """Compose or send a message to a care provider (dry-run unless confirm=True)."""
        return send_message_flow(
            device,
            subject=subject,
            body=body,
            recipient_name=recipient_name or cfg.default_doctor_name,
            recipient_office=recipient_office or cfg.default_doctor_office,
            confirm=confirm,
        )

    @app.read_tool()
    def get_appointments(
        view: Literal["upcoming", "past", "both"] = "upcoming",
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> AppointmentsResult:
        """Retrieve upcoming and/or past Dignity Health appointments."""
        return get_appointments_flow(device, view=view, start_date=start_date, end_date=end_date)

    @app.write_tool(require_confirm=False)
    def request_appointment(
        reason: str,
        doctor_name: str | None = None,
        doctor_office: str | None = None,
        when_preference: Literal["first_available", "date_range"] = "first_available",
        preferred_days: list[str] | None = None,
        preferred_time: str | None = None,
        followup_method: Literal["email", "phone"] = "phone",
        phone_number: str | None = None,
        confirm: bool = False,
    ) -> AppointmentRequestResult:
        """Fill or submit an appointment request (dry-run unless confirm=True)."""
        return request_appointment_flow(
            device,
            reason=reason,
            doctor_name=doctor_name or cfg.default_doctor_name,
            doctor_office=doctor_office or cfg.default_doctor_office,
            when_preference=when_preference,
            preferred_days=preferred_days,
            preferred_time=preferred_time,
            followup_method=followup_method,
            phone_number=phone_number,
            confirm=confirm,
        )

    return app
