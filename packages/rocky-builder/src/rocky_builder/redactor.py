"""Local-first deterministic PHI/PII redactor for XML hierarchies and text payloads.

Runs 100% locally on the mini PC or workstation BEFORE any XML is saved to fixtures
or sent to a cloud LLM. Uses format-preserving synthetic placeholders so downstream
parsers learn exact data shapes (dates, 12h/24h times, prices, phone formats) with
zero raw personal or medical identifiers exposed.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence

from rocky_core.device import UiNode

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?1[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\d)"
)
DOB_LABELED_RE = re.compile(
    r"((?:dob|date\s+of\s+birth|birth\s*date)\s*[:#-]?\s*)"
    r"(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4})",
    re.IGNORECASE,
)
RX_OR_ID_LABELED_RE = re.compile(
    r"((?:rx|prescription|member|mrn|policy|group|account|claim|order|tracking)\s*(?:#|no\.?|num(?:ber)?|id)?\s*[:#-]?\s*)"
    r"([A-Z0-9-]{6,24})",
    re.IGNORECASE,
)
LONG_DIGITS_RE = re.compile(r"\b\d{7,16}\b")
STREET_ADDR_RE = re.compile(
    r"\b\d{1,5}\s+[A-Z0-9][A-Za-z0-9.' -]{1,30}\s+"
    r"(?:St(?:reet)?|Ave(?:nue)?|Rd|Road|Blvd|Boulevard|Dr(?:ive)?|Ln|Lane|Ct|Court|Way|Cir(?:cle)?|Pl(?:ace)?|Pkwy)\b\.?",
    re.IGNORECASE,
)
SALUTATION_NAME_RE = re.compile(
    r"\b((?i:hi|hello|hey|welcome(?:\s+back)?|good\s+(?:morning|afternoon|evening)),?\s+)([A-Z][a-z]{2,20})\b"
)
_SALUTATION_NON_NAMES = frozenset({"there", "everyone", "all", "friend", "guest", "user", "member", "shopper", "back"})
SAFE_CHROME_TERMS = frozenset(
    {
        "home",
        "medications",
        "orders",
        "messages",
        "appointments",
        "vitals",
        "results",
        "visits",
        "visit summaries",
        "documents",
        "claims",
        "voicemail",
        "calls",
        "contacts",
        "activity",
        "support",
        "profile",
        "settings",
        "sign in",
        "log in",
        "upcoming",
        "past",
        "all time",
        "last 30 days",
        "show weight history",
    }
)


class LocalPhiRedactor:
    """Deterministic local scrubber replacing sensitive PHI/PII with format-preserving tokens."""

    def __init__(
        self,
        *,
        known_names: Iterable[str] = (),
        max_free_text_len: int = 95,
    ) -> None:
        self.max_free_text_len = max_free_text_len
        self._name_patterns: list[re.Pattern[str]] = []
        for raw_name in sorted({n.strip() for n in known_names if n and len(n.strip()) >= 3}, key=len, reverse=True):
            self._name_patterns.append(re.compile(rf"\b{re.escape(raw_name)}\b", re.IGNORECASE))

        self._email_map: dict[str, str] = {}
        self._phone_map: dict[str, str] = {}
        self._ssn_map: dict[str, str] = {}
        self._id_map: dict[str, str] = {}
        self._note_count = 0

    def _map_token(self, store: dict[str, str], value: str, template: str) -> str:
        key = value.strip().lower()
        if key not in store:
            idx = len(store) + 1
            store[key] = template.format(idx=idx, idx2=f"{idx:02d}")
        return store[key]

    def redact_text(
        self,
        text: str,
        *,
        is_password: bool = False,
        allow_long_chrome: bool = False,
    ) -> str:
        """Scrub a single text/content-desc/hint string into format-preserving placeholders."""
        if not text:
            return text
        if is_password:
            return "[PASSWORD]"

        stripped = text.strip()
        if stripped.lower() in SAFE_CHROME_TERMS:
            return text

        out = text
        out = EMAIL_RE.sub(
            lambda m: self._map_token(self._email_map, m.group(0), "user{idx}@example.test"),
            out,
        )
        out = SSN_RE.sub(
            lambda m: self._map_token(self._ssn_map, m.group(0), "[SSN_{idx}]"),
            out,
        )
        out = PHONE_RE.sub(
            lambda m: self._map_token(self._phone_map, m.group(0), "(555) 010-00{idx2}"),
            out,
        )
        out = DOB_LABELED_RE.sub(lambda m: f"{m.group(1)}01/15/1980", out)
        out = RX_OR_ID_LABELED_RE.sub(
            lambda m: f"{m.group(1)}{self._map_token(self._id_map, m.group(2), '[ID_{idx}]')}",
            out,
        )
        out = STREET_ADDR_RE.sub("100 Example Ave", out)
        out = LONG_DIGITS_RE.sub(
            lambda m: self._map_token(self._id_map, m.group(0), "[ID_{idx}]"),
            out,
        )
        out = SALUTATION_NAME_RE.sub(
            lambda m: m.group(0) if m.group(2).lower() in _SALUTATION_NON_NAMES else f"{m.group(1)}User",
            out,
        )

        for pat in self._name_patterns:
            out = pat.sub("Patient One", out)

        if not allow_long_chrome and len(out.strip()) > self.max_free_text_len:
            self._note_count += 1
            return f"[REDACTED_NOTE_{self._note_count}]"

        return out

    def redact_xml(self, xml_text: str) -> str:
        """Redact sensitive attributes inside a UIAutomator XML tree while preserving valid XML."""
        if not xml_text or not xml_text.strip():
            return xml_text
        root = ET.fromstring(xml_text)
        for elem in root.iter("node"):
            is_pw = elem.attrib.get("password", "false") == "true"
            for attr in ("text", "content-desc", "hint"):
                val = elem.attrib.get(attr, "")
                if val:
                    elem.attrib[attr] = self.redact_text(val, is_password=is_pw)
        return ET.tostring(root, encoding="unicode")

    def redact_nodes(self, nodes: Sequence[UiNode]) -> list[UiNode]:
        """Return a redacted copy of UiNode instances preserving structural DOM metadata."""
        redacted: list[UiNode] = []
        for n in nodes:
            redacted.append(
                UiNode(
                    package=n.package,
                    class_name=n.class_name,
                    resource_id=n.resource_id,
                    text=self.redact_text(n.text, is_password=n.password),
                    content_desc=self.redact_text(n.content_desc, is_password=n.password),
                    hint=self.redact_text(n.hint, is_password=n.password),
                    clickable=n.clickable,
                    focusable=n.focusable,
                    focused=n.focused,
                    enabled=n.enabled,
                    selected=n.selected,
                    password=n.password,
                    scrollable=n.scrollable,
                    bounds=n.bounds,
                )
            )
        return redacted
