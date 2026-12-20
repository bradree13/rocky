"""Google Voice Rocky Bridge entrypoint (7 tools + in-process SMS OTP helper)."""

from __future__ import annotations

import logging
from typing import Any

from rocky_core.device import AndroidDevice
from rocky_core.mcp_app import RockyMcpApp
from rocky_core.pool import DevicePool
from rocky_core.profiles import resolve_app_runtime

from .flows.messaging import list_messages_flow, read_message_flow, send_message_flow
from .flows.voicemail import list_voicemails_flow, read_voicemail_flow
from .models import (
    MessagesListResult,
    ReadMessageResult,
    SendMessageResult,
    VoicemailsListResult,
    ReadVoicemailResult,
)
from .selectors import GOOGLE_VOICE_PACKAGE, detect_screen, extract_signed_in_account

logger = logging.getLogger("rocky.bridge.google-voice")


def list_threads_for_otp(device: AndroidDevice, limit: int = 10) -> list[dict[str, Any]]:
    """In-process OTP helper called by other Rocky bridges (e.g., amazon-pharmacy) under active DeviceLock."""
    res = list_messages_flow(device, limit=limit, unread_only=False)
    if res.status != "ok":
        return []
    return [
        {
            "sender": t.name,
            "preview": t.preview or "",
            "timestamp": t.timestamp,
            "unread": t.unread,
        }
        for t in res.threads
    ]


def create_server(
    *,
    mcp_instance: Any = None,
    tool_prefix: str = "",
) -> RockyMcpApp:
    runtime = resolve_app_runtime(
        app_slug="google-voice",
        package_name=GOOGLE_VOICE_PACKAGE,
        env_prefix="GOOGLE_VOICE",
    )
    device = AndroidDevice(
        package_name=GOOGLE_VOICE_PACKAGE,
        serial=runtime.device_serial,
        ui_timeout_seconds=runtime.ui_timeout_seconds,
    )
    app = RockyMcpApp(
        name="Google-Voice",
        instructions=(
            "Controls the Google Voice Android app (com.google.android.apps.googlevoice) "
            "via Rocky Bridge core runtime (ADB, UIAutomator2, DeviceLock, dynamic tablet bounds). "
            "Supports reading/sending SMS messages and reading voicemails."
        ),
        device=device,
        detect_screen=detect_screen,
        extract_signed_in_user=extract_signed_in_account,
        mcp_instance=mcp_instance,
        tool_prefix=tool_prefix,
    )

    @app.read_tool()
    def list_messages(limit: int = 20, unread_only: bool = False) -> MessagesListResult:
        """List recent Google Voice SMS/MMS message threads."""
        return list_messages_flow(device, limit=limit, unread_only=unread_only)

    @app.read_tool()
    def read_message(
        contact_or_query: str | None = None,
        thread_index: int | None = None,
        limit: int = 25,
    ) -> ReadMessageResult:
        """Open a Google Voice conversation thread and read its messages."""
        return read_message_flow(
            device,
            contact_or_query=contact_or_query,
            thread_index=thread_index,
            limit=limit,
        )

    @app.write_tool(require_confirm=False)
    def send_message(
        recipient: str,
        body: str,
        confirm: bool = False,
    ) -> SendMessageResult:
        """Draft or send a Google Voice SMS message. Defaults to dry-run preview unless confirm=True."""
        return send_message_flow(device, recipient=recipient, body=body, confirm=confirm)

    @app.read_tool()
    def list_voicemails(limit: int = 20, unread_only: bool = False) -> VoicemailsListResult:
        """List Google Voice voicemails with caller, timestamp, duration, and transcript preview."""
        return list_voicemails_flow(device, limit=limit, unread_only=unread_only)

    @app.read_tool()
    def read_voicemail(
        caller_or_query: str | None = None,
        voicemail_index: int | None = None,
    ) -> ReadVoicemailResult:
        """Open a Google Voice voicemail and read its full transcript and metadata."""
        return read_voicemail_flow(
            device,
            caller_or_query=caller_or_query,
            voicemail_index=voicemail_index,
        )

    return app
