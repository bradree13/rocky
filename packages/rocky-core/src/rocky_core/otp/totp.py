"""RFC 6238 TOTP generator (zero external dependencies) backed by Rocky SecretStore."""

from __future__ import annotations

import base64
import hashlib
import hmac
import struct
import time
from datetime import datetime

from .base import OtpCode, OtpFetchError


def generate_totp(secret_b32: str, *, for_time: float | None = None, step: int = 30, digits: int = 6) -> str:
    cleaned = "".join(secret_b32.strip().upper().split())
    padding = "=" * (-len(cleaned) % 8)
    try:
        key = base64.b32decode(cleaned + padding, casefold=True)
    except Exception as exc:
        raise OtpFetchError(f"Invalid Base32 TOTP secret: {exc}") from exc
    counter = int((for_time if for_time is not None else time.time()) // step)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10**digits)
    return str(code_int).zfill(digits)


class TotpOtpProvider:
    """Returns current 6-digit RFC 6238 TOTP code immediately."""

    def __init__(self, secret_b32: str) -> None:
        self.secret_b32 = secret_b32

    async def wait_for_code(
        self,
        *,
        requested_at: datetime,
        timeout_seconds: int = 30,
        poll_interval_seconds: float = 1.0,
    ) -> OtpCode:
        del requested_at, timeout_seconds, poll_interval_seconds
        return OtpCode(code=generate_totp(self.secret_b32), source="totp")
