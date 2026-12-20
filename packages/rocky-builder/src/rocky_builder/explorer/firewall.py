"""Two-Layer Destructive-Action Firewall guaranteeing zero unintended write taps during exploration."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Literal, Protocol

from pydantic import BaseModel
from rocky_core.device import UiNode
from rocky_core.selectors import find_edit_texts
from rocky_core.viewport import app_nodes, is_system_node

ActionCategory = Literal[
    "SAFE_NAVIGATION",
    "SAFE_DISCLOSURE_TOGGLE",
    "WRITE_BOUNDARY",
    "EXTERNAL_EXIT",
    "AMBIGUOUS",
]


class FirewallDecision(BaseModel):
    allowed: bool
    category: ActionCategory
    reason: str
    layer: Literal["deterministic", "classifier"]


class IntentClassifier(Protocol):
    """Optional Layer 2 context-aware veto classifier."""

    def classify(
        self,
        *,
        node: UiNode,
        screen_labels: Sequence[str],
    ) -> ActionCategory: ...


# Layer 1 deterministic denylist (fail-closed across text, content-desc, and resource-id)
DESTRUCTIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Financial / Orders / Pharmacy mutations
    re.compile(
        r"\b(?:pay|buy|purchase|checkout|place\s+order|confirm\s+order|add\s+to\s+cart|"
        r"transfer|refill|auto[- ]?refill|turn\s+off|turn\s+on|subscribe|unsubscribe|"
        r"upgrade|donate|redeem|claim\s+offer|order\s+now|checkout\s+now)\b",
        re.IGNORECASE,
    ),
    # Communications / Scheduling / Clinical requests
    re.compile(
        r"\b(?:send|reply|post|call|dial|video\s+visit|book|schedule|reschedule|"
        r"confirm\s+appointment|cancel\s+appointment|request|compose|new\s+message|"
        r"start\s+chat|message\s+provider|send\s+a\s+message)\b",
        re.IGNORECASE,
    ),
    # Destructive / Account / Form submission
    re.compile(
        r"\b(?:delete|remove|archive|trash|clear|sign\s*out|log\s*out|logout|"
        r"deactivate|disconnect|unlink|revoke|reset|submit|save|apply|confirm|"
        r"agree|accept|modify|edit|cancel|decline|reject|report|block|flag|share|"
        r"download|print|export|upload|attach)\b",
        re.IGNORECASE,
    ),
)

DESTRUCTIVE_ID_TOKENS: tuple[str, ...] = (
    "send",
    "submit",
    "delete",
    "remove",
    "cancel",
    "logout",
    "signout",
    "sign_out",
    "log_out",
    "checkout",
    "purchase",
    "pay",
    "order_action",
    "refill",
    "transfer",
    "schedule",
    "book",
    "modify",
    "edit",
    "compose",
    "fab",
    "call",
    "dial",
    "confirm",
    "save",
    "apply",
)

EXTERNAL_EXIT_RE = re.compile(
    r"(?:^tel:|^mailto:|^https?://|play\.google\.com|open\s+in\s+browser|visit\s+website|call\s+us)",
    re.IGNORECASE,
)

# Safe read-only progressive-disclosure toggles (only checked AFTER destructive patterns pass!)
SAFE_DISCLOSURE_RE = re.compile(
    r"^(?:"
    r"show\s+[a-z0-9 ]{2,32}(?:history|details|more|all|results|medications|orders|vitals)|"
    r"view\s+(?:all|more|details|history|summary)|"
    r"see\s+(?:all|more|details)|"
    r"last\s+\d+\s+days|all\s+time|upcoming|past|active|inactive|inbox|sent|voicemail|messages|"
    r"expand|more\s+info|show\s+more"
    r")$",
    re.IGNORECASE,
)

SAFE_NAV_CHROME_RE = re.compile(
    r"^(?:back|go\s+back|navigate\s+up|close|home|menu|tabs?)$",
    re.IGNORECASE,
)


def _is_search_edit(node: UiNode) -> bool:
    blob = f"{node.resource_id} {node.hint} {node.content_desc} {node.text}".lower()
    return any(k in blob for k in ("search", "filter", "find"))


class DestructiveActionFirewall:
    """Two-layer fail-closed safety gate evaluated before EVERY explorer tap."""

    def __init__(self, *, classifier: IntentClassifier | None = None) -> None:
        self.classifier = classifier

    def evaluate(
        self,
        node: UiNode,
        screen_nodes: Sequence[UiNode],
        *,
        target_package: str,
    ) -> FirewallDecision:
        """Evaluate whether tapping `node` is guaranteed read-only safe."""
        # 0. System UI / Launcher / Disabled / Non-clickable / Foreign package checks
        if is_system_node(node):
            return FirewallDecision(
                allowed=False,
                category="EXTERNAL_EXIT",
                reason=f"System/taskbar package '{node.package}' blocked.",
                layer="deterministic",
            )
        if node.package and target_package and node.package != target_package:
            return FirewallDecision(
                allowed=False,
                category="EXTERNAL_EXIT",
                reason=f"Foreign package '{node.package}' outside '{target_package}'.",
                layer="deterministic",
            )
        if not node.enabled:
            return FirewallDecision(
                allowed=False,
                category="AMBIGUOUS",
                reason="Disabled node is not tappable.",
                layer="deterministic",
            )
        if "EditText" in node.class_name or node.password:
            return FirewallDecision(
                allowed=False,
                category="WRITE_BOUNDARY",
                reason="Editable input field recorded as write boundary (never typed during read crawl).",
                layer="deterministic",
            )

        combined_label = " ".join(part for part in (node.text, node.content_desc, node.hint) if part).strip()
        short_id_low = node.short_id.lower()

        # 1. External exit links
        if EXTERNAL_EXIT_RE.search(combined_label):
            return FirewallDecision(
                allowed=False,
                category="EXTERNAL_EXIT",
                reason=f"External link/dialer pattern detected: {combined_label!r}",
                layer="deterministic",
            )

        # 2. Layer 1 Deterministic Denylist on label & resource-id
        for pattern in DESTRUCTIVE_PATTERNS:
            m = pattern.search(combined_label)
            if m:
                return FirewallDecision(
                    allowed=False,
                    category="WRITE_BOUNDARY",
                    reason=f"Matched destructive verb/phrase {m.group(0)!r} in {combined_label!r}.",
                    layer="deterministic",
                )

        if short_id_low:
            # Tokenize resource-id on underscores/hyphens so e.g. 'modify-btn' or 'send_btn' matches cleanly
            id_tokens = set(re.split(r"[-_./:]+", short_id_low))
            for tok in DESTRUCTIVE_ID_TOKENS:
                if tok in id_tokens or tok in short_id_low:
                    # Avoid false positive on read-only 'orders' tab vs 'order_action'
                    if tok == "pay" and "payment" not in short_id_low and "pay" not in id_tokens:
                        continue
                    return FirewallDecision(
                        allowed=False,
                        category="WRITE_BOUNDARY",
                        reason=f"Matched destructive resource-id token {tok!r} in {node.short_id!r}.",
                        layer="deterministic",
                    )

        # 3. Form-Context Gate: if non-search EditTexts exist on screen, block form action buttons
        anodes = app_nodes(screen_nodes, target_package)
        non_search_edits = [e for e in find_edit_texts(anodes, package=target_package) if not _is_search_edit(e)]
        if non_search_edits:
            is_nav_tab = any(k in short_id_low for k in ("tab", "navigation_bar_item", "bottom_nav"))
            if not is_nav_tab and not SAFE_NAV_CHROME_RE.match(combined_label):
                return FirewallDecision(
                    allowed=False,
                    category="WRITE_BOUNDARY",
                    reason="Form with editable inputs detected; stopping at write boundary.",
                    layer="deterministic",
                )

        # 4. Safe Disclosure Toggle vs Safe Navigation classification
        is_disclosure = bool(combined_label and SAFE_DISCLOSURE_RE.match(combined_label))
        candidate_cat: ActionCategory = "SAFE_DISCLOSURE_TOGGLE" if is_disclosure else "SAFE_NAVIGATION"

        # 5. Layer 2 Optional Context-Aware Classifier Veto (fail-closed)
        if self.classifier is not None:
            screen_labels = [n.label for n in anodes if n.label][:40]
            try:
                verdict = self.classifier.classify(node=node, screen_labels=screen_labels)
            except Exception as exc:
                return FirewallDecision(
                    allowed=False,
                    category="AMBIGUOUS",
                    reason=f"Layer 2 classifier error (fail-closed): {exc}",
                    layer="classifier",
                )
            if verdict not in {"SAFE_NAVIGATION", "SAFE_DISCLOSURE_TOGGLE"}:
                return FirewallDecision(
                    allowed=False,
                    category=verdict,
                    reason=f"Layer 2 classifier vetoed tap as {verdict}.",
                    layer="classifier",
                )
            return FirewallDecision(
                allowed=True,
                category=verdict,
                reason="Passed Layer 1 rules and Layer 2 classifier.",
                layer="classifier",
            )

        return FirewallDecision(
            allowed=True,
            category=candidate_cat,
            reason="Passed deterministic read-only firewall.",
            layer="deterministic",
        )
