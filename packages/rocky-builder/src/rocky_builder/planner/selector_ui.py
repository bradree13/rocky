"""Stage 4: Interactive checkbox feature selector for `rocky new`."""

from __future__ import annotations

from collections.abc import Sequence

import questionary

from .proposer import FeatureProposal
from .spec import GeneratedToolSpec


def select_features_interactive(
    proposals: Sequence[FeatureProposal],
    *,
    non_interactive: bool = False,
    include_write: bool = False,
    explicit_names: Sequence[str] | None = None,
) -> list[GeneratedToolSpec]:
    """Present discovered READ/WRITE features for user selection (or auto-select non-interactively)."""
    if explicit_names:
        wanted = set(explicit_names)
        return [p.tool_spec for p in proposals if p.tool_spec.name in wanted]

    if non_interactive:
        return [
            p.tool_spec
            for p in proposals
            if p.selected_by_default or (include_write and p.tool_spec.mode == "write")
        ]

    choices = []
    for p in proposals:
        ts = p.tool_spec
        badge = "READ " if ts.mode == "read" else "WRITE"
        safety = " [confirm=True gate]" if ts.mode == "write" else ""
        label = f"[{badge}] {ts.name:<24} ({ts.confidence}) — {ts.description}{safety}"
        choices.append(
            questionary.Choice(
                title=label,
                value=ts.name,
                checked=p.selected_by_default,
            )
        )

    picked = questionary.checkbox(
        "Select the workflow MCP tools to generate for this Android app:",
        choices=choices,
    ).ask()

    if not picked:
        return []
    picked_set = set(picked)
    return [p.tool_spec for p in proposals if p.tool_spec.name in picked_set]
