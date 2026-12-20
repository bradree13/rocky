"""100% On-Tablet 2-Stage OTP Provider (Stage A: Notification Shade -> Stage B: Direct Helper App).

Zero desktop OAuth or cloud API setup required. Works with any email, SMS, messaging,
or authenticator app installed on the Android tablet (Gmail, Google Voice, Outlook,
Google Messages, Samsung Messages, Authenticator, etc.).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from ..device import AndroidDevice, UiNode
from ..viewport import ViewportMetrics, app_nodes, sort_visual
from .base import DEFAULT_OTP_PATTERNS, OtpCode, OtpFetchError, extract_otp_code

logger = logging.getLogger("rocky.otp.tablet_app")

NOTIF_RECORD_SPLIT_RE = re.compile(r"(?=NotificationRecord\()")
NOTIF_PKG_RE = re.compile(r"NotificationRecord\([^)]*\bpkg=([^\s]+)")
NOTIF_TIME_RE = re.compile(r"m(?:Update|Creation)TimeMs=(\d+)")
NOTIF_FIELD_RE = re.compile(
    r"android\.(?:title|text|bigText|subText)=(?:SpannableStringBuilder|SpannableString|String)\s*\((.*)\)\s*$"
)

KNOWN_HELPER_APP_LABELS: dict[str, str] = {
    "com.google.android.gm": "Gmail (on tablet)",
    "com.google.android.apps.googlevoice": "Google Voice (on tablet)",
    "com.google.android.apps.messaging": "Google Messages (on tablet)",
    "com.samsung.android.messaging": "Samsung Messages (on tablet)",
    "com.microsoft.office.outlook": "Outlook (on tablet)",
    "com.google.android.apps.authenticator2": "Google Authenticator (on tablet)",
    "com.authy.authy": "Authy (on tablet)",
    "me.proton.android.mail": "Proton Mail (on tablet)",
}


def friendly_helper_name(package_name: str) -> str:
    return KNOWN_HELPER_APP_LABELS.get(package_name, f"{package_name} (on tablet)")


@dataclass(frozen=True)
class NotificationEntry:
    package: str
    updated_ms: int
    texts: tuple[str, ...]

    @property
    def combined_text(self) -> str:
        return " | ".join(t for t in self.texts if t)


def parse_notification_records(dumpsys_output: str) -> list[NotificationEntry]:
    """Parse Android 16 `dumpsys notification --noredact` into structured records."""
    entries: list[NotificationEntry] = []
    for block in NOTIF_RECORD_SPLIT_RE.split(dumpsys_output or ""):
        m_pkg = NOTIF_PKG_RE.search(block)
        if not m_pkg:
            continue
        pkg = m_pkg.group(1).strip()
        times = [int(m.group(1)) for m in NOTIF_TIME_RE.finditer(block)]
        updated_ms = max(times) if times else 0
        texts: list[str] = []
        for raw_line in block.splitlines():
            m_fld = NOTIF_FIELD_RE.search(raw_line.strip())
            if m_fld:
                val = m_fld.group(1).strip()
                if val and val not in texts:
                    texts.append(val)
        if texts:
            entries.append(NotificationEntry(package=pkg, updated_ms=updated_ms, texts=tuple(texts)))
    entries.sort(key=lambda e: e.updated_ms, reverse=True)
    return entries


class OnTabletOtpProvider:
    """Fetches verification codes 100% on-tablet: Notification Shade first, direct Helper App fallback."""

    def __init__(
        self,
        device: AndroidDevice,
        *,
        helper_package: str,
        target_package: str,
        keyword_hints: Sequence[str] = (),
        patterns: Sequence[re.Pattern[str]] = DEFAULT_OTP_PATTERNS,
        notification_grace_seconds: float = 8.0,
        on_progress: Callable[[str], None] | None = None,
    ) -> None:
        self.device = device
        self.helper_package = helper_package
        self.target_package = target_package
        self.keyword_hints = tuple(k.strip().lower() for k in keyword_hints if k and k.strip())
        self.patterns = tuple(patterns)
        self.notification_grace_seconds = notification_grace_seconds
        self.on_progress = on_progress

    def _emit(self, msg: str) -> None:
        if self.on_progress is not None:
            self.on_progress(msg)

    def _matches_hints(self, text: str) -> bool:
        if not self.keyword_hints:
            return True
        low = text.lower()
        return any(h in low for h in self.keyword_hints)

    def _check_notification_shade(self, *, since_epoch_ms: int) -> OtpCode | None:
        """Stage A: Read fresh notifications from helper_package without switching apps."""
        out = self.device.shell("dumpsys notification --noredact")
        for rec in parse_notification_records(out):
            if self.helper_package and rec.package != self.helper_package:
                continue
            if rec.updated_ms and rec.updated_ms < since_epoch_ms:
                continue
            blob = rec.combined_text
            if not self._matches_hints(blob):
                continue
            code = extract_otp_code(
                blob,
                patterns=self.patterns,
                require_keyword_for_bare_digits=True,
            )
            if code:
                return OtpCode(
                    code=code,
                    source=f"tablet_notification:{rec.package}",
                    sender=rec.package,
                    raw_message=blob[:300],
                )
        return None

    def _extract_code_from_nodes(self, nodes: Sequence[UiNode]) -> str | None:
        anodes = sort_visual(app_nodes(nodes, self.helper_package))
        texts = [n.label for n in anodes if n.label]
        # 1. Check individual matching lines first (highest precision)
        for txt in texts:
            if self.keyword_hints and not self._matches_hints(txt):
                continue
            code = extract_otp_code(
                txt,
                patterns=self.patterns,
                require_keyword_for_bare_digits=True,
            )
            if code:
                return code
        # 2. Check joined screen text (handles multi-line emails where "login code" and "123456" are separate TextViews)
        joined = "\n".join(texts)
        if not self.keyword_hints or self._matches_hints(joined):
            return extract_otp_code(
                joined,
                patterns=self.patterns,
                require_keyword_for_bare_digits=True,
            )
        return None

    def _find_top_matching_message_row(self, nodes: Sequence[UiNode]) -> UiNode | None:
        anodes = app_nodes(nodes, self.helper_package)
        vp = ViewportMetrics.from_nodes(anodes, package_name=self.helper_package)
        rows = [
            n
            for n in sort_visual(anodes)
            if n.clickable
            and n.enabled
            and n.width >= vp.min_card_width
            and n.height >= 48
            and vp.in_content_y(n, bottom_pad=4)
        ]
        # First prefer a row whose visible text/desc matches our sender/app keyword hints
        if self.keyword_hints:
            for row in rows:
                rx1, ry1, rx2, ry2 = row.bounds
                row_blob = " ".join(
                    n.label
                    for n in anodes
                    if n.label
                    and n.bounds[0] >= rx1 - 8
                    and n.bounds[1] >= ry1 - 8
                    and n.bounds[2] <= rx2 + 8
                    and n.bounds[3] <= ry2 + 8
                )
                if self._matches_hints(row_blob):
                    return row
        return rows[0] if rows else None

    def _check_helper_app_ui(self) -> OtpCode | None:
        """Stage B: Launch helper_package directly, read newest code, and return to target_package."""
        self._emit(f"  Opening {friendly_helper_name(self.helper_package)} directly on tablet to check for code...")
        opened_row = False
        try:
            self.device.launch_app(self.helper_package, stop_first=False, wait=2.0)
            nodes = self.device.dump_nodes()

            # Check if code is already visible in inbox/thread preview or authenticator list
            code = self._extract_code_from_nodes(nodes)
            if code:
                return OtpCode(
                    code=code,
                    source=f"tablet_app:{self.helper_package}",
                    sender=self.helper_package,
                )

            # Otherwise tap the top matching unread/recent email or thread row and read its body
            row = self._find_top_matching_message_row(nodes)
            if row is not None:
                self.device.tap_node(row, pause=1.6)
                opened_row = True
                detail_nodes = self.device.dump_nodes()
                code = self._extract_code_from_nodes(detail_nodes)
                if code:
                    return OtpCode(
                        code=code,
                        source=f"tablet_app:{self.helper_package}",
                        sender=self.helper_package,
                    )
            return None
        finally:
            if opened_row:
                try:
                    self.device.press_back(pause=0.5)
                except Exception:
                    pass
            # Always return cleanly to the target app without killing its session
            if self.target_package:
                self.device.launch_app(self.target_package, stop_first=False, wait=1.5)

    def wait_for_code_sync(
        self,
        *,
        requested_at: datetime,
        timeout_seconds: int = 90,
        poll_interval_seconds: float = 3.0,
    ) -> OtpCode:
        since_ms = int(requested_at.timestamp() * 1000) - 15_000
        start = time.monotonic()
        deadline = start + timeout_seconds
        last_app_check = 0.0

        self._emit(
            f"  Stage A: Watching tablet notifications from {self.helper_package} (zero app-switch)..."
        )
        while True:
            found = self._check_notification_shade(since_epoch_ms=since_ms)
            if found is not None:
                self._emit(f"  Found code via tablet notification shade ({found.source})!")
                return found

            elapsed = time.monotonic() - start
            # Stage B fallback after notification grace window, polling helper app at most every 12s
            if elapsed >= self.notification_grace_seconds and (time.monotonic() - last_app_check) >= 12.0:
                last_app_check = time.monotonic()
                found = self._check_helper_app_ui()
                if found is not None:
                    self._emit(f"  Found code via {friendly_helper_name(self.helper_package)}!")
                    return found

            if time.monotonic() >= deadline:
                raise OtpFetchError(
                    f"Timed out after {timeout_seconds}s waiting for on-tablet OTP from {self.helper_package}."
                )
            time.sleep(poll_interval_seconds)

    async def wait_for_code(
        self,
        *,
        requested_at: datetime,
        timeout_seconds: int = 90,
        poll_interval_seconds: float = 3.0,
    ) -> OtpCode:
        return await asyncio.to_thread(
            self.wait_for_code_sync,
            requested_at=requested_at,
            timeout_seconds=timeout_seconds,
            poll_interval_seconds=poll_interval_seconds,
        )
