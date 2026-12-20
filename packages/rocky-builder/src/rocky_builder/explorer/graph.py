"""Structural screen hashing, deduplication, and AppGraph serialization."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from rocky_core.device import UiNode
from rocky_core.selectors import Locator, find_edit_texts
from rocky_core.viewport import ViewportMetrics, app_nodes, sort_visual

ScreenArchetype = Literal[
    "dashboard_hub",
    "list_view",
    "detail_view",
    "messaging_view",
    "form_boundary",
    "tab_shell",
    "unknown",
]

ENTITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "medications": ("medication", "prescription", "rx", "dosage", "refill"),
    "orders": ("order", "delivery", "tracking", "shipment", "upcoming", "past"),
    "messages": ("message", "inbox", "chat", "conversation", "thread"),
    "voicemails": ("voicemail", "transcript"),
    "appointments": ("appointment", "visit", "provider", "schedule"),
    "labs_results": ("result", "lab", "imaging", "cholesterol", "a1c"),
    "vitals": ("vital", "weight", "blood pressure", "bmi"),
    "documents": ("document", "summary", "pdf", "record"),
    "claims": ("claim", "deductible", "copay", "insurance", "billing"),
    "tasks": ("task", "checklist", "to-do", "action item"),
}


class WriteBoundary(BaseModel):
    """A mutating/form control discovered and intentionally NOT tapped during exploration."""

    label: str
    resource_id: str = ""
    reason: str
    bounds: tuple[int, int, int, int] = (0, 0, 0, 0)


class ScreenNode(BaseModel):
    """Canonical deduplicated screen captured during safe read-only exploration."""

    screen_id: str
    signature_tokens: list[str] = Field(default_factory=list)
    fingerprint_selectors: list[Locator] = Field(default_factory=list)
    archetype: ScreenArchetype = "unknown"
    xml_fixtures: list[str] = Field(default_factory=list)
    disclosure_toggles: list[str] = Field(default_factory=list)
    write_boundaries: list[WriteBoundary] = Field(default_factory=list)
    observed_entities: list[str] = Field(default_factory=list)
    visible_chrome: list[str] = Field(default_factory=list)


class NavEdge(BaseModel):
    """Directed transition between two canonical screens."""

    from_screen: str
    to_screen: str
    action_type: Literal["tap", "disclosure_toggle", "deep_link", "back"] = "tap"
    action_label: str = ""
    selector: Locator | None = None
    reversible_via_back: bool = True


class AppGraph(BaseModel):
    """Complete Stage 3 exploration output consumed by Stage 4 feature proposal & Stage 5 codegen."""

    schema_version: str = "1.0"
    package_name: str
    app_label: str
    ui_stack: str
    screen_width: int = 800
    screen_height: int = 1280
    clock_format: str = "unknown"
    entry_intent_url: str | None = None
    matched_patterns: list[str] = Field(default_factory=list)
    screens: list[ScreenNode] = Field(default_factory=list)
    edges: list[NavEdge] = Field(default_factory=list)

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.model_dump(exclude_none=True), indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    @classmethod
    def load(cls, path: Path) -> AppGraph:
        return cls.model_validate(json.loads(path.read_text(encoding="utf-8")))


class ScreenHasher:
    """Computes structural screen signatures ignoring dynamic text and tablet taskbar noise."""

    def __init__(self, *, similarity_threshold: float = 0.88) -> None:
        self.similarity_threshold = similarity_threshold

    def signature_tokens(self, nodes: Sequence[UiNode], *, package_name: str) -> list[str]:
        anodes = app_nodes(nodes, package_name)
        vp = ViewportMetrics.from_nodes(anodes, package_name=package_name)
        tokens: set[str] = set()
        for n in anodes:
            if n.short_id:
                tokens.add(f"id:{n.short_id.lower()}")
            elif n.clickable and n.label and len(n.label) <= 32:
                # Keep short navigation/chrome labels (top/bottom bars) while stripping dynamic numbers
                norm = re.sub(r"\d+", "#", n.label.lower().strip())
                if n.bounds[1] <= vp.top_y + 80 or n.bounds[1] >= vp.bottom_y - 120:
                    tokens.add(f"nav:{norm}")
            if n.short_class in {"WebView", "EditText", "RecyclerView", "ListView", "CheckBox", "RadioButton"}:
                tokens.add(f"cls:{n.short_class}")
        if not tokens:
            for n in sort_visual(anodes)[:12]:
                if n.label:
                    norm = re.sub(r"\d+", "#", n.label.lower().strip()[:28])
                    tokens.add(f"txt:{norm}")
        return sorted(tokens)

    def similarity(self, tokens_a: Sequence[str], tokens_b: Sequence[str]) -> float:
        set_a, set_b = set(tokens_a), set(tokens_b)
        if not set_a and not set_b:
            return 1.0
        union = set_a | set_b
        return len(set_a & set_b) / len(union) if union else 0.0

    def find_matching_screen(
        self,
        tokens: Sequence[str],
        existing: Sequence[ScreenNode],
    ) -> ScreenNode | None:
        best: ScreenNode | None = None
        best_sim = 0.0
        for scr in existing:
            sim = self.similarity(tokens, scr.signature_tokens)
            if sim >= self.similarity_threshold and sim > best_sim:
                best = scr
                best_sim = sim
        return best

    def infer_screen_id(self, nodes: Sequence[UiNode], *, package_name: str, fallback_index: int) -> str:
        anodes = sort_visual(app_nodes(nodes, package_name))
        vp = ViewportMetrics.from_nodes(anodes, package_name=package_name)

        # Selected bottom tab is often the cleanest canonical name
        for n in anodes:
            if n.selected and n.label and len(n.label) <= 24:
                slug = re.sub(r"[^a-z0-9]+", "_", n.label.lower()).strip("_")
                if slug:
                    return f"{slug}_screen"

        # Top header label
        for n in anodes:
            if n.text.strip() and n.bounds[1] <= vp.top_y + 100 and 2 <= len(n.text.strip()) <= 30:
                slug = re.sub(r"[^a-z0-9]+", "_", n.text.strip().lower()).strip("_")
                if slug:
                    return f"{slug}_screen"

        sig_hash = hashlib.sha1("|".join(self.signature_tokens(anodes, package_name=package_name)).encode()).hexdigest()[:6]
        return f"screen_{fallback_index:02d}_{sig_hash}"


def infer_screen_archetype(nodes: Sequence[UiNode], *, package_name: str) -> ScreenArchetype:
    anodes = app_nodes(nodes, package_name)
    vp = ViewportMetrics.from_nodes(anodes, package_name=package_name)
    edits = find_edit_texts(anodes, package=package_name)
    labels_low = " ".join(n.label.lower() for n in anodes if n.label)

    if len(edits) >= 2:
        return "form_boundary"
    if "send message" in labels_low or "text message" in labels_low:
        return "messaging_view"

    wide_cards = [
        n
        for n in anodes
        if n.clickable and n.width >= vp.min_card_width and n.height >= 64 and vp.in_content_y(n, bottom_pad=8)
    ]
    nav_tabs = [
        n
        for n in anodes
        if ("tab" in n.short_id.lower() or "navigation_bar_item" in n.short_id.lower() or n.selected)
        and n.bounds[1] >= vp.bottom_y - 160
    ]
    if len(wide_cards) >= 3:
        return "list_view"
    if len(nav_tabs) >= 2 and len(wide_cards) <= 2:
        return "dashboard_hub"
    if any(k in labels_low for k in ("details", "prescriber", "directions", "tracking", "transcript")):
        return "detail_view"
    if nav_tabs:
        return "tab_shell"
    return "unknown"


def detect_observed_entities(nodes: Sequence[UiNode], *, package_name: str) -> list[str]:
    blob = " ".join(n.label.lower() for n in app_nodes(nodes, package_name) if n.label)
    found = [
        entity
        for entity, kws in ENTITY_KEYWORDS.items()
        if any(kw in blob for kw in kws)
    ]
    return sorted(found)


def extract_fingerprint_locators(nodes: Sequence[UiNode], *, package_name: str, limit: int = 4) -> list[Locator]:
    anodes = sort_visual(app_nodes(nodes, package_name))
    locs: list[Locator] = []
    seen: set[str] = set()
    for n in anodes:
        if n.short_id and n.short_id not in seen:
            seen.add(n.short_id)
            locs.append(Locator(resource_id=n.short_id, selected=True if n.selected else None))
            if len(locs) >= limit:
                return locs
    for n in anodes:
        if n.text.strip() and 2 <= len(n.text.strip()) <= 32 and n.text.strip() not in seen:
            seen.add(n.text.strip())
            locs.append(Locator(text=n.text.strip()))
            if len(locs) >= limit:
                break
    return locs
