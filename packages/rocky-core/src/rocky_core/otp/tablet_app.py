"""100% On-Tablet 2-Stage OTP Provider (Stage A: Notification Shade -> Stage B: Direct Helper App).

Zero desktop OAuth or cloud API setup required. Works with any email, SMS, messaging,
or authenticator app installed on the Android tablet (Gmail, Google Voice, Outlook,
Google Messages, Samsung Messages, Authenticator, etc.).

Strict Post-Login-Start Freshness Guarantee:
- Stage A (Notification Shade): strictly requires `mUpdateTimeMs` / `mCreationTimeMs` >= `login_started_at`
  (zero backwards grace slop; undated records rejected).
- Stage B (Direct Helper App UI): pull-to-refreshes inbox, rejects any inbox row or opened thread
  whose UI timestamp (`16:36`, `4:36 PM`, `Just now`, `2 min ago`, `Yesterday`, etc.) is older than
  `login_started_at`, scrolls to the bottom of multi-message threads (Gmail / Google Voice), and
  always extracts the NEWEST (bottom-most) code.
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
from ..time_utils import has_fresh_ui_timestamp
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

# TOTP authenticator apps show live rotating codes without message timestamps.
TOTP_HELPER_PACKAGES: frozenset[str] = frozenset(
    {
        "com.google.android.apps.authenticator2",
        "com.authy.authy",
        "com.azure.authenticator",
        "com.duosecurity.duomobile",
    }
)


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
    """Parse Android 16 `dumpsys notification --noredact` into structured records (newest first)."""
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
    """Fetches fresh post-login-start OTP codes 100% on-tablet: Notification Shade -> Direct Helper App."""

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

    def _is_totp_app(self) -> bool:
        return self.helper_package in TOTP_HELPER_PACKAGES

    def _check_notification_shade(self, *, since_epoch_ms: int) -> OtpCode | None:
        """Stage A: Read fresh notifications from helper_package strictly at/after login start."""
        out = self.device.shell("dumpsys notification --noredact")
        for rec in parse_notification_records(out):
            if self.helper_package and rec.package != self.helper_package:
                continue
            # Strictly require a valid timestamp >= login start!
            if not rec.updated_ms or rec.updated_ms < since_epoch_ms:
                continue
            blob = rec.combined_text
            if not self._matches_hints(blob):
                continue
            code = extract_otp_code(
                blob,
                patterns=self.patterns,
                require_keyword_for_bare_digits=not bool(self.keyword_hints),
            )
            if code:
                return OtpCode(
                    code=code,
                    source=f"tablet_notification:{rec.package}",
                    sender=rec.package,
                    raw_message=blob[:300],
                    timestamp=str(rec.updated_ms),
                )
        return None

    def _row_blob(self, row: UiNode, anodes: Sequence[UiNode]) -> str:
        rx1, ry1, rx2, ry2 = row.bounds
        parts: list[str] = []
        if row.label:
            parts.append(row.label)
        for n in anodes:
            if not n.label:
                continue
            if (
                n.bounds[0] >= rx1 - 8
                and n.bounds[1] >= ry1 - 8
                and n.bounds[2] <= rx2 + 8
                and n.bounds[3] <= ry2 + 8
            ):
                if n.label not in parts:
                    parts.append(n.label)
        return " | ".join(parts)

    def _extract_newest_code_from_thread(
        self,
        nodes: Sequence[UiNode],
        *,
        requested_at: datetime,
        row_was_fresh: bool = False,
    ) -> str | None:
        """Scan an opened email/SMS thread bottom-to-top so we ONLY return a fresh, newest code."""
        anodes = sort_visual(app_nodes(nodes, self.helper_package))
        if not anodes:
            return None

        # Collect text labels in visual order (top -> bottom)
        labeled = [n.label for n in anodes if n.label]
        if not labeled:
            return None

        # For non-TOTP messaging/email apps, verify freshness against requested_at!
        if not self._is_totp_app():
            # Inspect timestamps from bottom (newest message) upward
            newest_ts_fresh: bool | None = None
            for lbl in reversed(labeled):
                status = has_fresh_ui_timestamp(lbl, requested_at)
                if status is not None:
                    newest_ts_fresh = status
                    break
            if newest_ts_fresh is False:
                # Even the newest message in this thread predates login start!
                return None
            if newest_ts_fresh is None and not row_was_fresh:
                # No timestamp anywhere in inbox row or thread -> refuse stale undated content
                return None

        # Walk BOTTOM-TO-TOP (newest message first) so stacked Gmail/SMS threads return the LATEST code!
        for lbl in reversed(labeled):
            code = extract_otp_code(
                lbl,
                patterns=self.patterns,
                require_keyword_for_bare_digits=not self._is_totp_app(),
            )
            if code:
                return code

        # Fallback: check bottom half combined (in case label/code are split across adjacent TextViews)
        bottom_slice = labeled[max(0, len(labeled) - 12) :]
        bottom_blob = " | ".join(bottom_slice)
        if self._matches_hints(" | ".join(labeled)):
            # Find ALL matching codes and pick the LAST (bottom-most / newest) one
            for idx, pattern in enumerate(self.patterns):
                is_last_bare = idx == len(self.patterns) - 1 and not self._is_totp_app()
                if is_last_bare:
                    low = bottom_blob.lower()
                    if not any(kw in low for kw in ("code", "verify", "security", "otp", "passcode", "login")):
                        continue
                matches = list(pattern.finditer(bottom_blob))
                if matches:
                    return matches[-1].group(1)
        return None

    def _find_fresh_matching_rows(
        self,
        nodes: Sequence[UiNode],
        *,
        requested_at: datetime,
    ) -> list[tuple[UiNode, str, bool]]:
        """Return candidate clickable inbox/conversation rows that are NOT stale vs requested_at.

        Each tuple is `(row_node, row_blob, has_explicit_fresh_timestamp)`.
        """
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

        fresh_hint_matches: list[tuple[UiNode, str, bool]] = []
        undated_hint_matches: list[tuple[UiNode, str, bool]] = []
        fresh_other: list[tuple[UiNode, str, bool]] = []

        for row in rows:
            blob = self._row_blob(row, anodes)
            ts_status = has_fresh_ui_timestamp(blob, requested_at)
            # Immediately skip any inbox row whose timestamp is strictly BEFORE login started!
            if ts_status is False:
                continue

            is_match = self._matches_hints(blob)
            if ts_status is True:
                if is_match:
                    fresh_hint_matches.append((row, blob, True))
                elif not self.keyword_hints:
                    fresh_other.append((row, blob, True))
            else:
                # No timestamp in inbox row itself -> only consider if hints match (thread will verify timestamp)
                if is_match:
                    undated_hint_matches.append((row, blob, False))

        return fresh_hint_matches or fresh_other or undated_hint_matches

    def _display_dims(self, nodes: Sequence[UiNode]) -> tuple[int, int, int, int]:
        """Return `(width, height, top_y, bottom_y)` safely even on sparse XML trees."""
        anodes = app_nodes(nodes, self.helper_package)
        vp = ViewportMetrics.from_nodes(anodes, package_name=self.helper_package)
        w, h = vp.screen_width, vp.screen_height
        if hasattr(self.device, "screen_size"):
            try:
                dw, dh = self.device.screen_size()
                if dw > 0 and dh > 0:
                    w, h = dw, dh
            except Exception:
                pass
        w = max(w, 800)
        h = max(h, 1280)
        top_y = min(vp.top_y, int(h * 0.20))
        bottom_y = max(vp.bottom_y, int(h * 0.85))
        return w, h, top_y, bottom_y

    def _pull_to_refresh(self, nodes: Sequence[UiNode]) -> None:
        """Gently pull down the inbox list so Gmail / Google Voice syncs the latest message."""
        if self._is_totp_app():
            return
        try:
            w, h, top_y, bottom_y = self._display_dims(nodes)
            cx = w // 2
            y1 = max(top_y + 80, int(h * 0.24))
            y2 = min(bottom_y - 80, int(h * 0.68))
            if y2 > y1 + 100 and hasattr(self.device, "swipe"):
                self.device.swipe(cx, y1, cx, y2, duration=0.35)
                time.sleep(1.5)
        except Exception:
            pass

    def _scroll_thread_to_bottom(self, nodes: Sequence[UiNode]) -> None:
        """Scroll downward in an opened Gmail/SMS thread so the newest message at bottom is visible."""
        if self._is_totp_app():
            return
        try:
            w, h, top_y, bottom_y = self._display_dims(nodes)
            cx = w // 2
            y_start = min(bottom_y - 80, int(h * 0.78))
            y_end = max(top_y + 80, int(h * 0.25))
            if y_start > y_end + 100 and hasattr(self.device, "swipe"):
                self.device.swipe(cx, y_start, cx, y_end, duration=0.30)
                time.sleep(0.8)
        except Exception:
            pass

    def _tap_new_messages_banner(self, nodes: Sequence[UiNode]) -> bool:
        """Tap Gmail/SMS 'New messages' / 'Show' / 'Refresh' popup banner if visible."""
        anodes = app_nodes(nodes, self.helper_package)
        has_new_msg_text = any(
            any(
                phrase in (n.label or "").lower()
                for phrase in ("new message", "new email", "new mail", "new text", "newer message")
            )
            for n in anodes
        )
        for n in sort_visual(anodes):
            if not n.clickable or not n.enabled:
                continue
            low_lbl = (n.label or "").strip().lower()
            low_id = (n.short_id or "").strip().lower()
            if any(
                phrase in low_lbl
                for phrase in ("new message", "new email", "new mail", "show new", "load new", "refresh", "reload")
            ):
                self._emit(f"  Tapping '{n.label}' banner to reveal new messages...")
                self.device.tap_node(n, pause=1.4)
                return True
            if has_new_msg_text and (
                low_lbl in {"show", "view", "update", "load", "refresh", "see new"}
                or any(tok in low_id for tok in ("snackbar_action", "new_message", "banner_action"))
            ):
                self._emit(f"  Tapping '{n.label or n.short_id}' on new-messages popup...")
                self.device.tap_node(n, pause=1.4)
                return True
        return False

    def _is_in_detail_view(self, nodes: Sequence[UiNode]) -> UiNode | None:
        """Return the top-bar Back/Navigate-Up node (or truthy sentinel) if stuck inside an old thread."""
        anodes = app_nodes(nodes, self.helper_package)
        vp = ViewportMetrics.from_nodes(anodes, package_name=self.helper_package)
        detail_ids = (
            "subject_and_folder_view",
            "conversation_webview",
            "message_header",
            "reply_button",
            "reply_all_button",
            "forward_button",
            "compose_message_text",
            "send_message_button",
        )
        nav_up_node: UiNode | None = None
        has_detail_marker = False
        for n in anodes:
            low_id = (n.short_id or "").lower()
            low_desc = (n.content_desc or "").strip().lower()
            if any(marker in low_id for marker in detail_ids):
                has_detail_marker = True
            if (
                n.clickable
                and n.bounds[1] <= int(vp.screen_height * 0.16)
                and (
                    low_desc in {"navigate up", "back", "go back", "up"}
                    or low_id in {"back", "navigate_up", "up_button"}
                )
            ):
                nav_up_node = n
        if nav_up_node is not None:
            return nav_up_node
        if has_detail_marker:
            # Return a dummy truthy indicator? No, return None here and handle via press_back below
            return UiNode(
                package=self.helper_package,
                class_name="",
                resource_id="",
                text="__press_back__",
                content_desc="",
                hint="",
                clickable=False,
                focusable=False,
                focused=False,
                enabled=False,
                selected=False,
                password=False,
                scrollable=False,
                bounds=(0, 0, 0, 0),
            )
        return None

    def _ensure_inbox_list(self, nodes: Sequence[UiNode]) -> list[UiNode]:
        """If helper app resumed inside an old opened email/conversation, back out to main inbox list."""
        if self._is_totp_app():
            return list(nodes)
        cur_nodes = list(nodes)
        for _ in range(2):
            back_target = self._is_in_detail_view(cur_nodes)
            if back_target is None:
                break
            self._emit(f"  Returning to main {friendly_helper_name(self.helper_package)} inbox list...")
            if back_target.text == "__press_back__":
                self.device.press_back(pause=1.0)
            else:
                self.device.tap_node(back_target, pause=1.0)
            # Ensure we stayed inside helper_package
            if hasattr(self.device, "current_app"):
                cur_pkg, _ = self.device.current_app()
                if cur_pkg and cur_pkg != self.helper_package:
                    self.device.launch_app(self.helper_package, stop_first=False, wait=1.5)
            cur_nodes = self.device.dump_nodes()
        return cur_nodes

    def _check_helper_app_ui(self, *, requested_at: datetime) -> OtpCode | None:
        """Stage B: Launch helper_package, return to inbox if needed, tap 'New messages' / pull-to-refresh, read fresh code."""
        self._emit(
            f"  Opening {friendly_helper_name(self.helper_package)} directly on tablet to check for fresh code..."
        )
        opened_row = False
        try:
            self.device.launch_app(self.helper_package, stop_first=False, wait=1.8)
            nodes = self.device.dump_nodes()

            # TOTP authenticator apps show live rotating codes directly without message rows
            if self._is_totp_app():
                code = self._extract_newest_code_from_thread(nodes, requested_at=requested_at, row_was_fresh=True)
                if code:
                    return OtpCode(code=code, source=f"tablet_app:{self.helper_package}", sender=self.helper_package)
                return None

            # 1. If a "New messages" / "Show" popup is already visible, tap it first!
            if self._tap_new_messages_banner(nodes):
                nodes = self.device.dump_nodes()
                # If tapping the banner inside an active thread revealed a fresh code immediately, grab it!
                if self._is_in_detail_view(nodes) is not None:
                    self._scroll_thread_to_bottom(nodes)
                    nodes = self.device.dump_nodes()
                    direct_code = self._extract_newest_code_from_thread(
                        nodes,
                        requested_at=requested_at,
                        row_was_fresh=False,
                    )
                    if direct_code:
                        return OtpCode(
                            code=direct_code,
                            source=f"tablet_app:{self.helper_package}",
                            sender=self.helper_package,
                        )

            # 2. If Gmail/SMS resumed inside an old email/thread, navigate back to the main inbox list first!
            nodes = self._ensure_inbox_list(nodes)

            # 3. Pull-to-refresh the main inbox list so Gmail / Google Voice syncs brand-new messages
            self._pull_to_refresh(nodes)
            nodes = self.device.dump_nodes()

            # 4. If refreshing triggered a "New messages" / "Show" pill at the top/bottom, tap it too!
            if self._tap_new_messages_banner(nodes):
                nodes = self.device.dump_nodes()

            # Find fresh inbox/message rows matching sender/app hints
            candidates = self._find_fresh_matching_rows(nodes, requested_at=requested_at)
            if not candidates:
                self._emit("  No email/message newer than login start found yet — waiting for new arrival...")
                return None

            row, row_blob, row_is_fresh = candidates[0]

            # If the fresh inbox preview row ALREADY displays the full OTP code, grab it immediately!
            if row_is_fresh:
                preview_code = extract_otp_code(
                    row_blob,
                    patterns=self.patterns,
                    require_keyword_for_bare_digits=True,
                )
                if preview_code:
                    return OtpCode(
                        code=preview_code,
                        source=f"tablet_app:{self.helper_package}",
                        sender=self.helper_package,
                        raw_message=row_blob[:300],
                    )

            # Open the top fresh matching email/SMS thread, scroll to bottom (newest message), and read code
            self.device.tap_node(row, pause=1.5)
            opened_row = True
            detail_nodes = self.device.dump_nodes()
            self._scroll_thread_to_bottom(detail_nodes)
            detail_nodes = self.device.dump_nodes()

            code = self._extract_newest_code_from_thread(
                detail_nodes,
                requested_at=requested_at,
                row_was_fresh=row_is_fresh,
            )
            if code:
                return OtpCode(
                    code=code,
                    source=f"tablet_app:{self.helper_package}",
                    sender=self.helper_package,
                )
            self._emit("  Opened thread did not contain a fresh code newer than login start — waiting...")
            return None
        finally:
            if opened_row:
                try:
                    self.device.press_back(pause=0.5)
                except Exception:
                    pass
            if self.target_package:
                self.device.launch_app(self.target_package, stop_first=False, wait=1.5)

    def wait_for_code_sync(
        self,
        *,
        requested_at: datetime,
        timeout_seconds: int = 90,
        poll_interval_seconds: float = 3.0,
    ) -> OtpCode:
        # Strict: ONLY accept codes arriving at or after requested_at (login start)!
        since_ms = int(requested_at.timestamp() * 1000)
        start = time.monotonic()
        deadline = start + timeout_seconds
        last_app_check = 0.0

        self._emit(
            f"  Stage A: Watching tablet notifications from {self.helper_package} "
            f"(strictly after {requested_at.strftime('%H:%M:%S')})..."
        )
        while True:
            found = self._check_notification_shade(since_epoch_ms=since_ms)
            if found is not None:
                self._emit(f"  Found fresh code via tablet notification shade ({found.source})!")
                return found

            elapsed = time.monotonic() - start
            # Stage B fallback after notification grace window, polling helper app at most every 12s
            if elapsed >= self.notification_grace_seconds and (time.monotonic() - last_app_check) >= 12.0:
                last_app_check = time.monotonic()
                found = self._check_helper_app_ui(requested_at=requested_at)
                if found is not None:
                    self._emit(f"  Found fresh code via {friendly_helper_name(self.helper_package)}!")
                    return found

            if time.monotonic() >= deadline:
                raise OtpFetchError(
                    f"Timed out after {timeout_seconds}s waiting for a fresh on-tablet OTP from "
                    f"{self.helper_package} after {requested_at.strftime('%H:%M:%S')}."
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
