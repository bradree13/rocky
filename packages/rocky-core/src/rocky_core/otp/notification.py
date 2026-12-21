"""Zero-app-switch Android notification shade OTP reader via `dumpsys notification`."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Sequence
from datetime import datetime

from ..device import AndroidDevice
from .base import DEFAULT_OTP_PATTERNS, OtpCode, OtpFetchError, extract_otp_code
from .tablet_app import parse_notification_records


class AndroidNotificationOtpProvider:
    """Reads incoming SMS/email OTP codes directly from Android notifications after login start."""

    def __init__(
        self,
        device: AndroidDevice,
        *,
        keyword_hints: Sequence[str] = (),
        patterns: Sequence[re.Pattern[str]] = DEFAULT_OTP_PATTERNS,
    ) -> None:
        self.device = device
        self.keyword_hints = tuple(k.lower() for k in keyword_hints)
        self.patterns = tuple(patterns)

    def fetch_once(self, *, since_epoch_ms: int | None = None) -> OtpCode | None:
        out = self.device.shell("dumpsys notification --noredact")
        for rec in parse_notification_records(out):
            if since_epoch_ms is not None and (not rec.updated_ms or rec.updated_ms < since_epoch_ms):
                continue
            text = rec.combined_text
            if self.keyword_hints and not any(k in text.lower() for k in self.keyword_hints):
                continue
            code = extract_otp_code(
                text,
                patterns=self.patterns,
                require_keyword_for_bare_digits=True,
            )
            if code:
                return OtpCode(
                    code=code,
                    source=f"android_notification:{rec.package}",
                    sender=rec.package,
                    raw_message=text[:300],
                    timestamp=str(rec.updated_ms) if rec.updated_ms else None,
                )
        return None

    async def wait_for_code(
        self,
        *,
        requested_at: datetime,
        timeout_seconds: int = 90,
        poll_interval_seconds: float = 3.0,
    ) -> OtpCode:
        since_ms = int(requested_at.timestamp() * 1000)
        deadline = time.monotonic() + timeout_seconds
        while True:
            found = await asyncio.to_thread(self.fetch_once, since_epoch_ms=since_ms)
            if found is not None:
                return found
            if time.monotonic() >= deadline:
                raise OtpFetchError(
                    f"Timed out after {timeout_seconds}s waiting for Android notification OTP "
                    f"after {requested_at.strftime('%H:%M:%S')}."
                )
            await asyncio.sleep(poll_interval_seconds)
