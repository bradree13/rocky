"""SMS OTP provider backed by Rocky's in-repo google-voice bridge (with 12h+24h freshness)."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from ..lock import LEASE_TOKEN_ENV, active_lease_token
from ..time_utils import is_timestamp_fresh
from .base import DEFAULT_OTP_PATTERNS, OtpCode, OtpFetchError, extract_otp_code

logger = logging.getLogger("rocky.otp.google_voice")


class GoogleVoiceOtpProvider:
    """Polls Google Voice SMS messages either directly in-process or via stdio MCP.

    Propagates GOTABOT_ADB_LEASE_TOKEN automatically when spawning a stdio subprocess
    so same-device OTP handoffs never deadlock on DeviceLock.
    """

    def __init__(
        self,
        *,
        allowed_senders: Sequence[str] = (),
        keyword_hints: Sequence[str] = (),
        patterns: Sequence[re.Pattern[str]] = DEFAULT_OTP_PATTERNS,
        in_process_list_fn: Callable[[int], list[dict[str, Any]]] | None = None,
        stdio_command: str | None = None,
        stdio_args: Sequence[str] = (),
        stdio_env: dict[str, str] | None = None,
        device_serial: str | None = None,
    ) -> None:
        self.allowed_senders = {s.strip().lower() for s in allowed_senders if s.strip()}
        self.keyword_hints = tuple(k.lower() for k in keyword_hints)
        self.patterns = tuple(patterns)
        self.in_process_list_fn = in_process_list_fn
        self.stdio_command = stdio_command
        self.stdio_args = list(stdio_args)
        self.stdio_env = dict(stdio_env or {})
        self.device_serial = device_serial

    def _sender_matches(self, sender: str, text: str) -> bool:
        s_low = sender.strip().lower()
        t_low = text.lower()
        if self.allowed_senders and any(a in s_low for a in self.allowed_senders):
            return True
        if self.keyword_hints and any(k in t_low or k in s_low for k in self.keyword_hints):
            return True
        return not self.allowed_senders and not self.keyword_hints

    def pick_code_from_threads(
        self,
        threads: Sequence[dict[str, Any]],
        *,
        requested_at: datetime,
    ) -> OtpCode | None:
        for th in threads:
            sender = str(th.get("sender") or "")
            preview = str(th.get("preview") or th.get("body") or "")
            ts = th.get("timestamp")
            ts_str = str(ts) if ts is not None else None
            if not self._sender_matches(sender, preview):
                continue
            if not is_timestamp_fresh(ts_str, requested_at, skew_seconds=0, allow_missing=False):
                continue
            code = extract_otp_code(
                preview,
                patterns=self.patterns,
                require_keyword_for_bare_digits=not bool(self.allowed_senders),
            )
            if code:
                return OtpCode(
                    code=code,
                    source="google_voice",
                    sender=sender,
                    raw_message=preview,
                    timestamp=ts_str,
                )
        return None

    async def _fetch_threads_once(self) -> list[dict[str, Any]]:
        if self.in_process_list_fn is not None:
            return await asyncio.to_thread(self.in_process_list_fn, 10)

        if not self.stdio_command:
            raise OtpFetchError("GoogleVoiceOtpProvider has neither an in-process handler nor stdio command.")

        env = dict(os.environ)
        env.update(self.stdio_env)
        if self.device_serial:
            token = active_lease_token(self.device_serial)
            if token:
                env[LEASE_TOKEN_ENV] = token

        params = StdioServerParameters(
            command=self.stdio_command,
            args=self.stdio_args,
            env=env,
        )
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                res = await session.call_tool("list_messages", {"limit": 10})
                if res.structuredContent and isinstance(res.structuredContent, dict):
                    threads = res.structuredContent.get("threads") or []
                    return list(threads)
                return []

    async def wait_for_code(
        self,
        *,
        requested_at: datetime,
        timeout_seconds: int = 90,
        poll_interval_seconds: float = 4.0,
    ) -> OtpCode:
        deadline = time.monotonic() + timeout_seconds
        while True:
            try:
                threads = await self._fetch_threads_once()
                found = self.pick_code_from_threads(threads, requested_at=requested_at)
                if found is not None:
                    return found
            except Exception as exc:
                logger.warning("Google Voice OTP poll error: %s", exc)
            if time.monotonic() >= deadline:
                raise OtpFetchError(
                    f"Timed out after {timeout_seconds}s waiting for SMS OTP via Google Voice."
                )
            await asyncio.sleep(poll_interval_seconds)
