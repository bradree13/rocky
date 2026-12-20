"""CommonSpirit / Dignity Health Gmail OTP adapter backed by rocky-core GmailOtpProvider."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from rocky_core.otp import GmailOtpProvider, OtpCode, OtpFetchError, extract_otp_code
from rocky_core.otp.gmail import DEFAULT_GMAIL_TOKEN_PATH

from .config import COMMONSPIRIT_SENDER_QUERY

COMMONSPIRIT_CODE_PATTERNS = (
    re.compile(r"verification\s+code\s*:?\s*\n*\s*(\d{6})\b", re.IGNORECASE),
    re.compile(r"activation\s+code\s*:?\s*\n*\s*(\d{6})\b", re.IGNORECASE),
    re.compile(r"\b(\d{6})\b"),
)


def extract_verification_code(text: str) -> str | None:
    return extract_otp_code(text, patterns=COMMONSPIRIT_CODE_PATTERNS)


class GmailOtpFetcher:
    """Compatibility wrapper delegating to rocky_core.otp.GmailOtpProvider."""

    def __init__(self, token_path: Path = DEFAULT_GMAIL_TOKEN_PATH) -> None:
        self.token_path = Path(token_path).expanduser()

    def wait_for_code(
        self,
        *,
        email_address: str | None = None,
        since_epoch_ms: int | None = None,
        timeout_seconds: int = 120,
        poll_interval_seconds: float = 3.0,
    ) -> OtpCode:
        provider = GmailOtpProvider(
            sender_query=COMMONSPIRIT_SENDER_QUERY,
            token_path=self.token_path,
            to_email=email_address,
            patterns=COMMONSPIRIT_CODE_PATTERNS,
        )
        requested_at = (
            datetime.fromtimestamp(since_epoch_ms / 1000.0)
            if since_epoch_ms is not None
            else datetime.now()
        )
        return provider.wait_for_code_sync(
            requested_at=requested_at,
            timeout_seconds=timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
        )


__all__ = ["GmailOtpFetcher", "OtpCode", "OtpFetchError", "extract_verification_code"]
