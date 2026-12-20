"""Stage 4: Workflow-oriented feature proposal engine mapped to 6 canonical mobile archetypes."""

from __future__ import annotations

import re
from collections import deque
from typing import Literal

from pydantic import BaseModel, Field

from ..explorer.graph import AppGraph, NavEdge, ScreenNode
from .spec import GeneratedToolSpec, NavStepSpec

ENTITY_TO_READ_TOOL: dict[str, tuple[str, str, Literal["paginated_list", "list_with_detail", "tabbed_or_date_filtered_list", "messaging_inbox_and_compose", "dashboard_summary"]]] = {
    "medications": ("get_medications", "List active medications and prescription details", "list_with_detail"),
    "orders": ("get_orders", "List upcoming and past orders with status and details", "tabbed_or_date_filtered_list"),
    "messages": ("list_messages", "List message threads and read conversations", "messaging_inbox_and_compose"),
    "voicemails": ("list_voicemails", "List voicemails and read transcripts", "list_with_detail"),
    "appointments": ("get_appointments", "List upcoming and past appointments", "tabbed_or_date_filtered_list"),
    "labs_results": ("get_results", "Retrieve lab and diagnostic test results", "tabbed_or_date_filtered_list"),
    "vitals": ("get_vitals", "Retrieve vitals and health metric history", "dashboard_summary"),
    "documents": ("get_documents", "List and read visit documents or summaries", "list_with_detail"),
    "claims": ("get_claims_history", "List insurance claims and billing details", "paginated_list"),
    "tasks": ("get_tasks", "List daily or pending checklist tasks", "paginated_list"),
}

WRITE_VERB_HINTS: tuple[tuple[str, str, str], ...] = (
    ("refill", "request_refill", "Request a prescription refill (requires confirm=True)"),
    ("send", "send_message", "Compose and send a message (requires confirm=True)"),
    ("message", "send_message", "Compose and send a message (requires confirm=True)"),
    ("schedule", "schedule_appointment", "Schedule an appointment (requires confirm=True)"),
    ("book", "schedule_appointment", "Book an appointment (requires confirm=True)"),
    ("order", "place_order", "Place an order (requires confirm=True)"),
    ("request", "submit_request", "Submit a request form (requires confirm=True)"),
)


class FeatureProposal(BaseModel):
    """A candidate workflow-oriented MCP tool proposed from Stage 3's AppGraph."""

    tool_spec: GeneratedToolSpec
    selected_by_default: bool = True
    rationale: str = ""
    patterns_used: list[str] = Field(default_factory=list)


def _shortest_nav_path(graph: AppGraph, target_screen_id: str) -> list[NavEdge]:
    if not graph.screens:
        return []
    root_id = graph.screens[0].screen_id
    if target_screen_id == root_id:
        return []

    adj: dict[str, list[NavEdge]] = {}
    for edge in graph.edges:
        adj.setdefault(edge.from_screen, []).append(edge)

    queue: deque[tuple[str, list[NavEdge]]] = deque([(root_id, [])])
    visited = {root_id}
    while queue:
        cur, path = queue.popleft()
        for edge in adj.get(cur, []):
            if edge.to_screen in visited:
                continue
            new_path = path + [edge]
            if edge.to_screen == target_screen_id:
                return new_path
            visited.add(edge.to_screen)
            queue.append((edge.to_screen, new_path))
    return []


def _edges_to_steps(edges: list[NavEdge], *, entry_url: str | None) -> list[NavStepSpec]:
    steps: list[NavStepSpec] = []
    if entry_url:
        steps.append(NavStepSpec(action="open_url", url=entry_url))
    for edge in edges:
        if edge.action_type == "disclosure_toggle" and edge.action_label:
            steps.append(NavStepSpec(action="expand_disclosure", labels=[edge.action_label]))
        elif edge.selector is not None:
            steps.append(NavStepSpec(action="tap", selector=edge.selector))
        steps.append(NavStepSpec(action="wait_screen", target_screen=edge.to_screen))
    return steps


def _screen_confidence(screen: ScreenNode) -> Literal["high", "medium", "low"]:
    has_id_selector = any(bool(loc.resource_id) for loc in screen.fingerprint_selectors)
    if has_id_selector and screen.xml_fixtures:
        return "high"
    if screen.fingerprint_selectors:
        return "medium"
    return "low"


def propose_features(graph: AppGraph) -> list[FeatureProposal]:
    """Derive clean, workflow-oriented READ and WRITE MCP tool proposals from an AppGraph."""
    proposals: list[FeatureProposal] = []
    seen_tool_names: set[str] = set()

    # 1. Propose workflow-oriented READ tools from observed entities & screen archetypes
    for scr in graph.screens:
        path = _shortest_nav_path(graph, scr.screen_id)
        steps = _edges_to_steps(path, entry_url=graph.entry_intent_url)
        conf = _screen_confidence(scr)

        # Prefer entity-specific workflow names
        for entity in scr.observed_entities:
            mapping = ENTITY_TO_READ_TOOL.get(entity)
            if not mapping:
                continue
            tool_name, desc, archetype = mapping
            if tool_name in seen_tool_names:
                continue
            seen_tool_names.add(tool_name)
            proposals.append(
                FeatureProposal(
                    tool_spec=GeneratedToolSpec(
                        name=tool_name,
                        description=desc,
                        mode="read",
                        archetype=archetype,
                        confidence=conf,
                        target_screen=scr.screen_id,
                        entry_steps=steps,
                        disclosure_toggles=list(scr.disclosure_toggles),
                        detail_identity_check=(archetype == "list_with_detail"),
                        require_confirm=False,
                    ),
                    selected_by_default=(conf in {"high", "medium"}),
                    rationale=f"Observed '{entity}' on {scr.screen_id} ({scr.archetype}).",
                    patterns_used=list(graph.matched_patterns),
                )
            )

        # Fallback generic read tool if a non-root list/dashboard screen had no known entity keyword
        if not scr.observed_entities and scr.archetype in {"list_view", "dashboard_summary", "dashboard_hub"}:
            clean = re.sub(r"_screen$", "", scr.screen_id)
            tool_name = f"get_{clean}" if not clean.startswith("get_") else clean
            if tool_name not in seen_tool_names:
                seen_tool_names.add(tool_name)
                proposals.append(
                    FeatureProposal(
                        tool_spec=GeneratedToolSpec(
                            name=tool_name,
                            description=f"Read items from {scr.screen_id}",
                            mode="read",
                            archetype="paginated_list" if scr.archetype == "list_view" else "dashboard_summary",
                            confidence=conf,
                            target_screen=scr.screen_id,
                            entry_steps=steps,
                            disclosure_toggles=list(scr.disclosure_toggles),
                            require_confirm=False,
                        ),
                        selected_by_default=(conf == "high"),
                        rationale=f"Observed {scr.archetype} at {scr.screen_id}.",
                        patterns_used=list(graph.matched_patterns),
                    )
                )

    # 2. Propose opt-in WRITE tools from safely recorded write boundaries (always default unselected!)
    for scr in graph.screens:
        path = _shortest_nav_path(graph, scr.screen_id)
        steps = _edges_to_steps(path, entry_url=graph.entry_intent_url)
        for wb in scr.write_boundaries:
            low = f"{wb.label} {wb.resource_id}".lower()
            # Skip auth/logout/delete boundaries from default tool suggestions
            if any(skip in low for skip in ("logout", "sign out", "log out", "delete account", "cancel")):
                continue
            for kw, w_name, w_desc in WRITE_VERB_HINTS:
                if kw in low and w_name not in seen_tool_names:
                    seen_tool_names.add(w_name)
                    proposals.append(
                        FeatureProposal(
                            tool_spec=GeneratedToolSpec(
                                name=w_name,
                                description=w_desc,
                                mode="write",
                                archetype=(
                                    "messaging_inbox_and_compose"
                                    if w_name == "send_message"
                                    else "transactional_form"
                                ),
                                confidence="medium",
                                target_screen=scr.screen_id,
                                entry_steps=steps,
                                require_confirm=True,
                                write_boundary_label=wb.label,
                                write_boundary_resource_id=wb.resource_id or None,
                            ),
                            selected_by_default=False,
                            rationale=f"Write boundary '{wb.label}' safely detected on {scr.screen_id}.",
                            patterns_used=list(graph.matched_patterns),
                        )
                    )
                    break

    # Ensure at least one read overview tool is proposed for any explored app
    if not proposals and graph.screens:
        root = graph.screens[0]
        proposals.append(
            FeatureProposal(
                tool_spec=GeneratedToolSpec(
                    name="get_home_summary",
                    description=f"Read visible summary items from {graph.app_label} home screen",
                    mode="read",
                    archetype="dashboard_summary",
                    confidence=_screen_confidence(root),
                    target_screen=root.screen_id,
                    entry_steps=_edges_to_steps([], entry_url=graph.entry_intent_url),
                    disclosure_toggles=list(root.disclosure_toggles),
                    require_confirm=False,
                ),
                selected_by_default=True,
                rationale=f"Root screen {root.screen_id} captured.",
                patterns_used=list(graph.matched_patterns),
            )
        )

    return proposals
