"""Unified Gmail OAuth OTP poller (replaces duplicated gmail_otp.py across apps)."""

from __future__ import annotations

import asyncio
import base64
import re
import time
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from .base import DEFAULT_OTP_PATTERNS, OtpCode, OtpFetchError, extract_otp_code

DEFAULT_GMAIL_TOKEN_PATH = Path.home() / ".google-mcp" / "tokens" / "bradree13.json"


def _decode_b64url(data: str) -> str:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding).decode("utf-8", errors="replace")


def _extract_payload_text(payload: dict[str, Any]) -> str:
    mime = payload.get("mimeType", "")
    body_data = (payload.get("body") or {}).get("data")
    if body_data and mime in {"text/plain", "text/html", ""}:
        text = _decode_b64url(body_data)
        if mime == "text/html":
            text = re.sub(r"<[^>]+>", " ", text)
        return text
    parts = payload.get("parts") or []
    plain_chunks: list[str] = []
    html_chunks: list[str] = []
    for part in parts:
        chunk = _extract_payload_text(part)
        if not chunk:
            continue
        if part.get("mimeType") == "text/plain":
            plain_chunks.append(chunk)
        else:
            html_chunks.append(chunk)
    return "\n".join(plain_chunks or html_chunks)


class GmailOtpProvider:
    """Polls Gmail using a configured Google OAuth token JSON for OTP emails."""

    def __init__(
        self,
        *,
        sender_query: str,
        token_path: Path | str = DEFAULT_GMAIL_TOKEN_PATH,
        to_email: str | None = None,
        patterns: Sequence[re.Pattern[str]] = DEFAULT_OTP_PATTERNS,
    ) -> None:
        self.sender_query = sender_query
        self.token_path = Path(token_path).expanduser()
        self.to_email = to_email
        self.patterns = tuple(patterns)

    def _build_service(self) -> Any:
        if not self.token_path.exists():
            raise OtpFetchError(
                f"Gmail OAuth token not found at {self.token_path}. "
                "Update your otp_channels entry in ~/.config/rocky/config.yaml or supply the code manually."
            )
        creds = Credentials.from_authorized_user_file(str(self.token_path))
        if not creds.valid:
            if creds.expired and creds.refresh_token:
                creds.refresh(Request())
                try:
                    self.token_path.write_text(creds.to_json(), encoding="utf-8")
                except OSError:
                    pass
            else:
                raise OtpFetchError(f"Gmail OAuth credentials at {self.token_path} are expired.")
        return build("gmail", "v1", credentials=creds, cache_discovery=False)

    def fetch_latest_once(self, *, since_epoch_ms: int | None = None) -> OtpCode | None:
        service = self._build_service()
        parts = [self.sender_query]
        if self.to_email:
            parts.append(f"to:{self.to_email}")
        query = " ".join(parts)

        resp = service.users().messages().list(userId="me", q=query, maxResults=5).execute()
        for msg_ref in resp.get("messages", []):
            msg = service.users().messages().get(userId="me", id=msg_ref["id"], format="full").execute()
            internal_ms = int(msg.get("internalDate", "0"))
            if since_epoch_ms is not None and internal_ms < since_epoch_ms:
                continue
            headers = {
                h["name"].lower(): h["value"]
                for h in (msg.get("payload", {}).get("headers") or [])
            }
            body = _extract_payload_text(msg.get("payload", {})) or msg.get("snippet", "")
            code = extract_otp_code(body, patterns=self.patterns) or extract_otp_code(
                msg.get("snippet", ""),
                patterns=self.patterns,
            )
            if code:
                return OtpCode(
                    code=code,
                    source="gmail_oauth",
                    sender=headers.get("from", ""),
                    raw_message=body[:500],
                    timestamp=headers.get("date"),
                )
        return None

    def wait_for_code_sync(
        self,
        *,
        requested_at: datetime,
        timeout_seconds: int = 120,
        poll_interval_seconds: float = 3.0,
    ) -> OtpCode:
        since_ms = int(requested_at.timestamp() * 1000) - 5_000
        deadline = time.monotonic() + timeout_seconds
        while True:
            found = self.fetch_latest_once(since_epoch_ms=since_ms)
            if found is not None:
                return found
            if time.monotonic() >= deadline:
                raise OtpFetchError(
                    f"Timed out after {timeout_seconds}s waiting for OTP email matching {self.sender_query!r}."
                )
            time.sleep(poll_interval_seconds)

    async def wait_for_code(
        self,
        *,
        requested_at: datetime,
        timeout_seconds: int = 120,
        poll_interval_seconds: float = 3.0,
    ) -> OtpCode:
        return await asyncio.to_thread(
            self.wait_for_code_sync,
            requested_at=requested_at,
            timeout_seconds=timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
        )
