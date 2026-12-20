"""Shared OTP abstractions and code extraction helpers."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

DEFAULT_OTP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:one[- ]time|login|verification|security|activation)\s+code\s*(?:is|:)?\s*\n*\s*(\d{6})\b", re.IGNORECASE),
    re.compile(r"\b(\d{6})\s+is\s+your\b", re.IGNORECASE),
    re.compile(r"\b(\d{6})\b"),
)


class OtpFetchError(RuntimeError):
    """Raised when a verification code cannot be retrieved automatically."""


@dataclass(frozen=True)
class OtpCode:
    code: str
    source: str
    sender: str = ""
    raw_message: str = ""
    timestamp: str | None = None


class OtpProvider(Protocol):
    async def wait_for_code(
        self,
        *,
        requested_at: datetime,
        timeout_seconds: int = 120,
        poll_interval_seconds: float = 3.0,
    ) -> OtpCode: ...


def extract_otp_code(
    text: str,
    *,
    patterns: Sequence[re.Pattern[str]] = DEFAULT_OTP_PATTERNS,
    require_keyword_for_bare_digits: bool = False,
) -> str | None:
    """Extract a 6-digit OTP code from an email or SMS message body."""
    if not text:
        return None
    for idx, pattern in enumerate(patterns):
        is_last_bare = idx == len(patterns) - 1 and require_keyword_for_bare_digits
        if is_last_bare:
            low = text.lower()
            if not any(kw in low for kw in ("code", "verify", "security", "otp", "passcode", "login")):
                continue
        m = pattern.search(text)
        if m:
            return m.group(1)
    return None
