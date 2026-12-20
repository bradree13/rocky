"""Zero-app-switch Android notification shade OTP reader via `dumpsys notification`."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Sequence
from datetime import datetime

from ..device import AndroidDevice
from .base import DEFAULT_OTP_PATTERNS, OtpCode, OtpFetchError, extract_otp_code

NOTIF_TEXT_RE = re.compile(r"android\.(?:text|bigText|title)=(?:SpannableStringBuilder|SpannableString|String)\s*\(([^)]+)\)")


class AndroidNotificationOtpProvider:
    """Reads incoming SMS/email OTP codes directly from Android notifications without switching apps."""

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

    def fetch_once(self) -> OtpCode | None:
        out = self.device.shell("dumpsys notification --noredact")
        for match in NOTIF_TEXT_RE.finditer(out):
            text = match.group(1).strip()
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
                    source="android_notification",
                    raw_message=text[:300],
                )
        return None

    async def wait_for_code(
        self,
        *,
        requested_at: datetime,
        timeout_seconds: int = 90,
        poll_interval_seconds: float = 3.0,
    ) -> OtpCode:
        del requested_at
        deadline = time.monotonic() + timeout_seconds
        while True:
            found = await asyncio.to_thread(self.fetch_once)
            if found is not None:
                return found
            if time.monotonic() >= deadline:
                raise OtpFetchError(
                    f"Timed out after {timeout_seconds}s waiting for Android notification OTP."
                )
            await asyncio.sleep(poll_interval_seconds)
