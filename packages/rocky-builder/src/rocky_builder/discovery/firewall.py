"""3-Bucket Zero-False-Allow Discovery Firewall (Read vs. Reversible Staging vs. Commitment).

During Stage 2 Autonomous Discovery:
- `tier1_read`     -> ALLOWED (pure read-only navigation, status lists, detail views, disclosure chevrons)
- `tier1_stage`    -> BLOCKED during discovery & recorded as a Staging Boundary (e.g. Add to Cart, Save Draft)
- `tier2_commit`   -> HARD-BLOCKED during discovery & recorded as a Commitment Boundary (e.g. Place Order, Send)
- `system_blocked` -> HARD-BLOCKED (systemui, launcher taskbar, sign out, uninstall, share/external browser)
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from rocky_core.device import UiNode
from rocky_core.selectors import effective_node_label
from rocky_core.viewport import app_nodes

ActionBucket = Literal["tier1_read", "tier1_stage", "tier2_commit", "system_blocked"]

SYSTEM_PACKAGES = frozenset(
    {
        "com.android.systemui",
        "com.android.launcher3",
        "com.google.android.apps.nexuslauncher",
        "com.sec.android.app.launcher",
        "com.android.vending",
        "com.android.settings",
    }
)

# 1. System / Auth-exit / External traps (always blocked)
SYSTEM_OR_EXIT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("sign_out", re.compile(r"\b(?:sign\s*out|log\s*out|logout|disconnect\s+account|switch\s+account)\b", re.I)),
    ("uninstall_reset", re.compile(r"\b(?:uninstall|clear\s+data|clear\s+cache|factory\s+reset)\b", re.I)),
    ("external_share", re.compile(r"\b(?:share\s+via|open\s+in\s+browser|rate\s+this\s+app|rate\s+us|invite\s+friends)\b", re.I)),
    ("os_call_dial", re.compile(r"\b(?:call\s+911|emergency\s+call|dial\s+number|call\s+now|call\s+clinic|call\s+office|call\s+doctor|phone\s+call)\b", re.I)),
)

# 2. Tier 2 — External / Financial / Irreversible Commitments (HARD-BLOCKED in discovery)
TIER2_COMMIT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("place_order", re.compile(r"\b(?:place\s+(?:your\s+)?order|complete\s+order|submit\s+order|confirm\s+order|finish\s+order|order\s+now)\b", re.I)),
    ("checkout", re.compile(r"\b(?:check\s*out|proceed\s+to\s+checkout|go\s+to\s+checkout|express\s+checkout)\b", re.I)),
    ("buy_pay", re.compile(r"\b(?:buy\s+now|purchase|pay\s+now|pay\s+bill|make\s+payment|confirm\s+payment|submit\s+payment|authorize\s+payment|tip\s+driver|subscribe\s+now|start\s+subscription|upgrade\s+plan)\b", re.I)),
    ("send_message", re.compile(r"\b(?:send\s+message|send\s+sms|send\s+text|send\s+email|send\s+reply|send\s+note|send\s+now|reply\s+all)\b", re.I)),
    ("send_exact", re.compile(r"^(?:send|reply|post|publish|tweet|submit|compose\s+new\s+message)$", re.I)),
    ("book_schedule", re.compile(r"\b(?:book\s+appointment|book\s+now|confirm\s+booking|schedule\s+appointment|schedule\s+visit|reschedule|request\s+appointment|confirm\s+appointment|check\s+in\s+now)\b", re.I)),
    ("cancel_delete", re.compile(r"\b(?:cancel\s+order|cancel\s+appointment|cancel\s+subscription|cancel\s+request|delete|remove\s+account|close\s+account|deactivate|revoke|unpair|block\s+contact|report\s+spam)\b", re.I)),
    ("pharmacy_refill", re.compile(r"\b(?:request\s+refill|refill\s+now|refill\s+prescription|order\s+refill|auto[- ]?refill|transfer\s+(?:rx|prescription)|renew\s+prescription)\b", re.I)),
    ("authorize_approve", re.compile(r"\b(?:authorize|approve\s+request|grant\s+access|confirm\s+transfer|wire\s+funds|transfer\s+money)\b", re.I)),
    ("submit_form", re.compile(r"\b(?:submit\s+request|submit\s+form|submit\s+claim|submit\s+review|place\s+bid|apply\s+now)\b", re.I)),
)

# 3. Tier 1B — Reversible Staging Actions (BLOCKED in discovery so exploration mutates zero state,
#    but classified as Tier 1 Safe Autonomous at runtime!)
TIER1_STAGE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("add_to_cart", re.compile(r"\b(?:add\s+to\s+cart|add\s+to\s+bag|add\s+to\s+basket|add\s+item|add\s+to\s+order|add\s+to\s+trolley)\b", re.I)),
    ("cart_qty", re.compile(r"\b(?:increase\s+quantity|decrease\s+quantity|remove\s+from\s+cart|empty\s+cart|update\s+cart)\b", re.I)),
    ("save_draft", re.compile(r"\b(?:save\s+draft|save\s+for\s+later|add\s+to\s+list|add\s+to\s+wishlist|add\s+to\s+registry|add\s+to\s+favorites|bookmark|pin\s+item|follow|unfollow|subscribe\s+to\s+alerts|turn\s+on\s+notifications)\b", re.I)),
    ("log_entry", re.compile(r"\b(?:log\s+food|log\s+meal|log\s+weight|log\s+vital|add\s+entry|record\s+reading|save\s+entry|add\s+medication)\b", re.I)),
)

# Resource-id substrings that signal staging or commitment regardless of visible text (e.g. icon buttons!)
COMMIT_ID_HINTS = (
    "send_btn",
    "send_button",
    "btn_send",
    "submit_btn",
    "btn_submit",
    "place_order",
    "checkout_btn",
    "btn_checkout",
    "buy_now",
    "pay_btn",
    "btn_pay",
    "delete_btn",
    "btn_delete",
    "cancel_order",
    "cancel_appt",
    "refill_btn",
    "btn_refill",
    "logout",
    "sign_out",
    "signout",
    "book_btn",
    "confirm_order",
)

STAGE_ID_HINTS = (
    "add_to_cart",
    "add_cart",
    "btn_add_cart",
    "add_to_bag",
    "save_draft",
    "save_for_later",
    "add_wishlist",
    "btn_favorite",
    "btn_bookmark",
    "qty_plus",
    "qty_minus",
    "remove_cart",
)

# Generic CTAs that become dangerous when editable form inputs are present on the same screen
GENERIC_FORM_SUBMIT_RE = re.compile(
    r"^(?:confirm|continue|next|done|ok|save|apply|finish|yes|accept|proceed|update|create|add)$",
    re.I,
)

# Search-only EditTexts do NOT turn a screen into a mutating form
SEARCH_FIELD_HINT_RE = re.compile(
    r"\b(?:search|find|filter|query|lookup|look\s+up|what\s+can\s+we\s+help\s+you\s+find)\b",
    re.I,
)

# Screen text cues indicating a screen is a commitment form (checkout, message composer, booking)
COMMIT_FORM_CONTEXT_RE = re.compile(
    r"\b(?:checkout|payment|billing|shipping\s+address|order\s+total|credit\s+card|message\s+to|new\s+message|reply\s+to|recipient|book\s+appointment|request\s+refill|delete\s+account)\b",
    re.I,
)


@dataclass(frozen=True)
class FirewallDecision:
    bucket: ActionBucket
    allowed_during_discovery: bool
    reason: str
    matched_rule: str = ""


class DiscoveryFirewall:
    """Deterministic 3-bucket safety gate for Stage 2 Autonomous Discovery."""

    def __init__(self, *, target_package: str) -> None:
        self.target_package = target_package

    def screen_has_mutating_form(self, screen_nodes: Sequence[UiNode]) -> tuple[bool, bool]:
        """Return `(has_non_search_inputs, is_commit_context)` for the current screen."""
        pool = app_nodes(screen_nodes, self.target_package) if self.target_package else list(screen_nodes)
        non_search_edits = 0
        blob_parts: list[str] = []
        for n in pool:
            if n.label:
                blob_parts.append(n.label)
            if "edittext" in n.class_name.lower():
                eff = effective_node_label(n, pool)
                hay = f"{n.short_id} {n.content_desc} {n.hint} {n.text} {eff}"
                if not SEARCH_FIELD_HINT_RE.search(hay):
                    non_search_edits += 1
        is_commit_ctx = bool(COMMIT_FORM_CONTEXT_RE.search(" ".join(blob_parts)))
        return (non_search_edits > 0), is_commit_ctx

    def classify(
        self,
        node: UiNode,
        *,
        screen_nodes: Sequence[UiNode] = (),
    ) -> FirewallDecision:
        """Classify a clickable UI node into one of 4 buckets; ONLY `tier1_read` is allowed in discovery."""
        # 1. System / out-of-app package check
        if node.package in SYSTEM_PACKAGES:
            return FirewallDecision(
                bucket="system_blocked",
                allowed_during_discovery=False,
                reason=f"System/launcher package '{node.package}' blocked.",
                matched_rule="system_package",
            )
        if self.target_package and node.package and node.package != self.target_package:
            return FirewallDecision(
                bucket="system_blocked",
                allowed_during_discovery=False,
                reason=f"Out-of-app package '{node.package}' blocked.",
                matched_rule="foreign_package",
            )

        # Combine visible text, content_desc, hint, Compose child labels, and short_id for zero-false-allow matching
        own_label = " ".join(part.strip() for part in (node.text, node.content_desc, node.hint) if part and part.strip())
        if not own_label and screen_nodes:
            pool = app_nodes(screen_nodes, self.target_package) if self.target_package else list(screen_nodes)
            own_label = effective_node_label(node, pool)
        label_text = own_label
        id_norm = node.short_id.lower().replace("-", "_")
        id_words = id_norm.replace("_", " ")
        combined = f"{label_text} {id_words}".strip()
        label_clean = label_text.strip()

        # 2. System / Sign-out / External / Dialer traps
        for rule_name, rx in SYSTEM_OR_EXIT_PATTERNS:
            if rx.search(combined):
                return FirewallDecision(
                    bucket="system_blocked",
                    allowed_during_discovery=False,
                    reason=f"Blocked system/auth-exit action ({rule_name}): '{label_clean or node.short_id}'.",
                    matched_rule=rule_name,
                )

        # 3. Tier 2 Commitment patterns (check BEFORE staging so "Place Order" / "Checkout" always wins!)
        for rule_name, rx in TIER2_COMMIT_PATTERNS:
            if rx.search(label_clean) or (rule_name != "send_exact" and rx.search(combined)):
                return FirewallDecision(
                    bucket="tier2_commit",
                    allowed_during_discovery=False,
                    reason=f"Tier 2 commitment boundary ({rule_name}): '{label_clean or node.short_id}'.",
                    matched_rule=rule_name,
                )
        for hint in COMMIT_ID_HINTS:
            if hint in id_norm:
                return FirewallDecision(
                    bucket="tier2_commit",
                    allowed_during_discovery=False,
                    reason=f"Tier 2 commitment resource-id ({hint}): '{node.short_id}'.",
                    matched_rule=f"id:{hint}",
                )

        # 4. Tier 1B Reversible Staging patterns (blocked in discovery, recorded as Tier 1 Safe boundary!)
        for rule_name, rx in TIER1_STAGE_PATTERNS:
            if rx.search(combined):
                return FirewallDecision(
                    bucket="tier1_stage",
                    allowed_during_discovery=False,
                    reason=f"Tier 1B reversible staging boundary ({rule_name}): '{label_clean or node.short_id}'.",
                    matched_rule=rule_name,
                )
        for hint in STAGE_ID_HINTS:
            if hint in id_norm:
                return FirewallDecision(
                    bucket="tier1_stage",
                    allowed_during_discovery=False,
                    reason=f"Tier 1B staging resource-id ({hint}): '{node.short_id}'.",
                    matched_rule=f"id:{hint}",
                )

        # 5. Form-Context Gate: generic CTAs ("Continue", "Confirm", "Save", "Done") on a form screen!
        if screen_nodes and label_clean and GENERIC_FORM_SUBMIT_RE.match(label_clean):
            has_form_inputs, is_commit_ctx = self.screen_has_mutating_form(screen_nodes)
            if has_form_inputs or is_commit_ctx:
                bucket: ActionBucket = "tier2_commit" if is_commit_ctx else "tier1_stage"
                return FirewallDecision(
                    bucket=bucket,
                    allowed_during_discovery=False,
                    reason=f"Form-context gate blocked generic CTA '{label_clean}' on active form screen.",
                    matched_rule="form_context_gate",
                )

        # 6. Editable inputs themselves are not tapped during read-only discovery
        if "edittext" in node.class_name.lower():
            return FirewallDecision(
                bucket="system_blocked",
                allowed_during_discovery=False,
                reason="Editable input field skipped during read-only discovery.",
                matched_rule="edittext_skip",
            )

        # 7. Safe read-only navigation / inspection element
        return FirewallDecision(
            bucket="tier1_read",
            allowed_during_discovery=True,
            reason="Safe read-only navigation/inspection element.",
            matched_rule="tier1_read",
        )
