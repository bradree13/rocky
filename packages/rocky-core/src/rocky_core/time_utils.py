"""Unified 12-hour, 24-hour, relative, and calendar date/time parsers with strict OTP freshness."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

TIME_OF_DAY_RE = re.compile(r"^(\d{1,2}):(\d{2})(?:\s*(AM|PM))?$", re.IGNORECASE)
EMBEDDED_TIME_OF_DAY_RE = re.compile(
    r"(?<!\d)(\d{1,2}:\d{2}(?:\s*(?:AM|PM))?)(?!\d)",
    re.IGNORECASE,
)
RELATIVE_MIN_RE = re.compile(
    r"^(\d+)\s*(?:m|min|mins|minute|minutes)(?:\s+ago)?$",
    re.IGNORECASE,
)
EMBEDDED_RELATIVE_RE = re.compile(
    r"\b(?:just\s+now|now|\d+\s*(?:m|min|mins|minute|minutes)(?:\s+ago)?)\b",
    re.IGNORECASE,
)
STALE_DATE_LABEL_RE = re.compile(
    r"\b(?:yesterday|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)\.?\s+\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4}|\d+\s*(?:h|hr|hrs|hour|hours|d|day|days)(?:\s+ago)?)\b",
    re.IGNORECASE,
)
ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
MDY_DATE_RE = re.compile(r"\b(\d{1,2}/\d{1,2}/\d{2,4})\b")
MONTH_DATE_RE = re.compile(
    r"\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4})\b",
    re.IGNORECASE,
)


def _to_local_naive(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone().replace(tzinfo=None)
    return dt


def extract_ui_timestamps(text: str) -> list[str]:
    """Extract UI clock/relative/date timestamp tokens from Gmail, Google Voice, or Messages text."""
    if not text:
        return []
    found: list[str] = []
    for rx in (EMBEDDED_RELATIVE_RE, EMBEDDED_TIME_OF_DAY_RE, STALE_DATE_LABEL_RE):
        for m in rx.finditer(text):
            tok = m.group(0).strip()
            if tok and tok not in found:
                found.append(tok)
    return found


def is_timestamp_fresh(
    ts_str: str | None,
    requested_at: datetime,
    *,
    skew_seconds: int = 0,
    max_age_seconds: int = 600,
    allow_missing: bool = False,
    now: datetime | None = None,
) -> bool:
    """Return True iff a UI timestamp (12h AM/PM, 24h HH:MM, or relative) is AT OR AFTER login start.

    Because Android email/SMS UIs display minute granularity (`16:36` or `4:36 PM` without seconds),
    `requested_at` is floored to its minute for HH:MM comparisons:
    - Login starts at 16:36:27 -> `16:35` is REJECTED; `16:36` and `16:37` are ACCEPTED.
    - Relative `"2 min ago"` when login started 15s ago -> REJECTED.
    - `"Yesterday"`, `"Dec 19"`, `"1h ago"` -> always REJECTED.
    """
    if not ts_str or not ts_str.strip():
        return allow_missing

    cleaned = ts_str.strip()
    low = cleaned.lower()
    req_local = _to_local_naive(requested_at)
    req_minute = req_local.replace(second=0, microsecond=0)
    ref_now = _to_local_naive(now) if now is not None else datetime.now()

    if low in {"now", "just now", "0m", "0 min", "0 mins", "0 min ago"}:
        return True

    m_rel = RELATIVE_MIN_RE.match(cleaned)
    if m_rel:
        mins = int(m_rel.group(1))
        if mins * 60 > max_age_seconds:
            return False
        estimated = ref_now - timedelta(minutes=mins)
        return estimated >= (req_minute - timedelta(seconds=skew_seconds))

    m_tod = TIME_OF_DAY_RE.match(cleaned)
    if m_tod:
        hour = int(m_tod.group(1))
        minute = int(m_tod.group(2))
        ampm = m_tod.group(3).upper() if m_tod.group(3) else None
        if ampm == "PM" and hour != 12:
            hour += 12
        elif ampm == "AM" and hour == 12:
            hour = 0
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return False

        candidate = req_minute.replace(hour=hour, minute=minute)
        delta = (candidate - req_minute).total_seconds()
        if delta < -12 * 3600:
            candidate += timedelta(days=1)
        elif delta > 12 * 3600:
            candidate -= timedelta(days=1)

        diff = (candidate - req_minute).total_seconds()
        return -skew_seconds <= diff <= max_age_seconds

    # Date-only labels ("Dec 19", "Yesterday", "Mon", "1h ago") indicate older threads.
    return False


def has_fresh_ui_timestamp(
    text: str,
    requested_at: datetime,
    *,
    skew_seconds: int = 0,
    max_age_seconds: int = 600,
    now: datetime | None = None,
) -> bool | None:
    """Inspect embedded UI timestamps in `text`.

    Returns:
    - `True` if at least one extracted timestamp is strictly at/after `requested_at`.
    - `False` if timestamps were found and ALL are older than `requested_at`.
    - `None` if no timestamp tokens exist in `text`.
    """
    tokens = extract_ui_timestamps(text)
    if not tokens:
        return None
    for tok in tokens:
        if is_timestamp_fresh(
            tok,
            requested_at,
            skew_seconds=skew_seconds,
            max_age_seconds=max_age_seconds,
            allow_missing=False,
            now=now,
        ):
            return True
    return False


def parse_user_date(value: str) -> date:
    """Parse user-provided date string (YYYY-MM-DD or MM/DD/YYYY)."""
    cleaned = value.strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unsupported date format: {value!r} (expected YYYY-MM-DD or MM/DD/YYYY)")


def format_portal_date(d: date) -> str:
    """Format date as MM/DD/YYYY for standard healthcare portal filters."""
    return d.strftime("%m/%d/%Y")


def parse_display_date(text: str | None) -> date | None:
    """Extract and parse a calendar date embedded inside UI text."""
    if not text:
        return None
    s = text.strip()
    m_iso = ISO_DATE_RE.search(s)
    if m_iso:
        try:
            return datetime.strptime(m_iso.group(1), "%Y-%m-%d").date()
        except ValueError:
            pass
    m_mdy = MDY_DATE_RE.search(s)
    if m_mdy:
        token = m_mdy.group(1)
        for fmt in ("%m/%d/%Y", "%m/%d/%y"):
            try:
                return datetime.strptime(token, fmt).date()
            except ValueError:
                continue
    m_mon = MONTH_DATE_RE.search(s)
    if m_mon:
        token = m_mon.group(1).replace("Sept", "Sep").replace(".", "")
        for fmt in ("%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y"):
            try:
                return datetime.strptime(token, fmt).date()
            except ValueError:
                continue
    return None


def date_in_range(
    d: date | None,
    *,
    start: date | None = None,
    end: date | None = None,
) -> bool:
    if d is None:
        return True
    if start is not None and d < start:
        return False
    if end is not None and d > end:
        return False
    return True
