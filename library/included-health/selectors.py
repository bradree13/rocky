"""Grounded UI selectors for Included Health (`com.grandroundshealth.m`).

Auto-generated from `mcp_spec.md` and PHI-redacted discovery fixtures.
Zero hardcoded pixel coordinates; all lookups strip Android 16 launcher taskbars.
"""

from __future__ import annotations

from collections.abc import Sequence

from rocky_core.device import UiNode
from rocky_core.selectors import Locator, SelectorChain
from rocky_core.viewport import app_nodes

PACKAGE_NAME = 'com.grandroundshealth.m'
MCP_NAME = 'included-health'
APP_LABEL = 'Included Health'

SCREEN_DEFINITIONS: dict[str, dict] = {}

FEATURE_SELECTORS: dict[str, dict] = {'get_documents': {'nav_path': ['Activity', 'Documents'],
                   'anchor_ids': ['tab_view_activity'],
                   'screen_ids': [],
                   'boundary_label': None,
                   'bucket': 'tier1_read'},
 'read_document': {'nav_path': ['Activity', 'Documents'],
                   'anchor_ids': ['tab_view_activity'],
                   'screen_ids': [],
                   'boundary_label': None,
                   'bucket': 'tier1_read'},
 'get_labs_and_imaging': {'nav_path': ['Activity', 'Labs'],
                          'anchor_ids': ['tab_view_activity'],
                          'screen_ids': [],
                          'boundary_label': None,
                          'bucket': 'tier1_read'},
 'get_prescriptions': {'nav_path': ['Me', 'Prescriptions'],
                       'anchor_ids': ['tab_view_me'],
                       'screen_ids': [],
                       'boundary_label': None,
                       'bucket': 'tier1_read'},
 'get_cases': {'nav_path': ['Activity', 'Cases'],
               'anchor_ids': ['tab_view_activity'],
               'screen_ids': [],
               'boundary_label': None,
               'bucket': 'tier1_read'},
 'get_doctor_recommendations': {'nav_path': ['Activity', 'Recommendations'],
                                'anchor_ids': ['tab_view_activity'],
                                'screen_ids': [],
                                'boundary_label': None,
                                'bucket': 'tier1_read'},
 'get_claims_history': {'nav_path': ['Me', 'Claims'],
                        'anchor_ids': ['tab_view_me'],
                        'screen_ids': [],
                        'boundary_label': None,
                        'bucket': 'tier1_read'},
 'list_messages': {'nav_path': ['Messages'],
                   'anchor_ids': ['tab_view_messages', 'tab_view_talk'],
                   'screen_ids': [],
                   'boundary_label': None,
                   'bucket': 'tier1_read'},
 'read_message': {'nav_path': ['Messages'],
                  'anchor_ids': ['tab_view_messages', 'tab_view_talk'],
                  'screen_ids': [],
                  'boundary_label': None,
                  'bucket': 'tier1_read'},
 'send_message': {'nav_path': ['Messages'],
                  'anchor_ids': ['tab_view_messages', 'tab_view_talk'],
                  'screen_ids': [],
                  'boundary_label': 'Send',
                  'bucket': 'tier2_commit'}}

FORBIDDEN_FEATURES: frozenset[str] = frozenset([])


def make_nav_chain(step_label: str, anchor_ids: Sequence[str] = ()) -> SelectorChain:
    """Build a resilient SelectorChain preferring observed resource-ids then semantic labels."""
    cands: list[Locator] = []
    low_step = step_label.strip().lower()
    for aid in anchor_ids:
        if aid and (low_step in aid.lower() or any(tok in aid.lower() for tok in low_step.split() if len(tok) >= 3)):
            cands.append(Locator(resource_id=aid, clickable_only=True))
            cands.append(Locator(resource_id=aid, clickable_only=False))
    if step_label:
        cands.append(Locator(content_desc=step_label, clickable_only=True))
        cands.append(Locator(text=step_label, clickable_only=True))
        cands.append(Locator(content_desc=step_label, clickable_only=False))
        cands.append(Locator(text=step_label, clickable_only=False))
    return SelectorChain(name=f"nav_{step_label[:24]}", candidates=cands)


def detect_screen(nodes: Sequence[UiNode], package_name: str | None = None) -> str:
    """Classify the currently visible screen using grounded discovery anchors & headings."""
    pkg = package_name or PACKAGE_NAME
    if pkg and pkg != PACKAGE_NAME:
        return f"external:{pkg}"
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return "empty_or_loading"

    visible_ids = {n.short_id for n in pool if n.short_id}
    visible_text = " | ".join((n.label or "").lower() for n in pool if n.label)

    # Login screen quick check
    if any("login" in sid.lower() or "signin" in sid.lower() for sid in visible_ids):
        return "login"

    best_screen = "authenticated_shell"
    best_score = 0
    for sid, meta in SCREEN_DEFINITIONS.items():
        score = 0
        for aid in meta.get("anchor_ids", []):
            if aid in visible_ids:
                score += 3
        title_low = str(meta.get("title") or "").strip().lower()
        if title_low and len(title_low) >= 3 and title_low in visible_text:
            score += 2
        for h in meta.get("headings", []):
            h_low = str(h).strip().lower()
            if h_low and len(h_low) >= 4 and h_low in visible_text:
                score += 1
        if score > best_score:
            best_score = score
            best_screen = sid
    return best_screen
