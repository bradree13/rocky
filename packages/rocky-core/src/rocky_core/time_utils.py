"""Unified 12-hour, 24-hour, relative, and calendar date/time parsers."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

TIME_OF_DAY_RE = re.compile(r"^(\d{1,2}):(\d{2})(?:\s*(AM|PM))?$", re.IGNORECASE)
RELATIVE_MIN_RE = re.compile(
    r"^(\d+)\s*(?:m|min|mins|minute|minutes)(?:\s+ago)?$",
    re.IGNORECASE,
)
ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
MDY_DATE_RE = re.compile(r"\b(\d{1,2}/\d{1,2}/\d{2,4})\b")
MONTH_DATE_RE = re.compile(
    r"\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4})\b",
    re.IGNORECASE,
)


def is_timestamp_fresh(
    ts_str: str | None,
    requested_at: datetime,
    *,
    skew_seconds: int = 120,
    max_age_seconds: int = 300,
) -> bool:
    """Return True if a UI timestamp (12h AM/PM, 24h HH:MM, or relative) is fresh vs requested_at.

    Supports Android 16 tablets using 24-hour clock format as well as 12-hour AM/PM clocks
    and handles midnight boundary rollovers cleanly.
    """
    if not ts_str:
        return True
    cleaned = ts_str.strip()
    low = cleaned.lower()
    if low in {"now", "just now", "today", "0m", "0 min", "0 min ago"}:
        return True

    m_rel = RELATIVE_MIN_RE.match(cleaned)
    if m_rel:
        mins = int(m_rel.group(1))
        return mins * 60 <= max_age_seconds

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

        candidate = requested_at.replace(hour=hour, minute=minute, second=0, microsecond=0)
        delta = (candidate - requested_at).total_seconds()
        if delta < -12 * 3600:
            candidate += timedelta(days=1)
        elif delta > 12 * 3600:
            candidate -= timedelta(days=1)

        diff = (candidate - requested_at).total_seconds()
        return -skew_seconds <= diff <= max_age_seconds

    # Date-only labels like "Dec 19" or "Mon" indicate older threads.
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
