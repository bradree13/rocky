"""Grounded UI selectors for Dignity Health (`org.dignityhealth.healthelife.chw_ca.play`).

Auto-generated from `mcp_spec.md` and PHI-redacted discovery fixtures.
Zero hardcoded pixel coordinates; all lookups strip Android 16 launcher taskbars.
"""

from __future__ import annotations

from collections.abc import Sequence

from rocky_core.device import UiNode
from rocky_core.selectors import Locator, SelectorChain
from rocky_core.viewport import app_nodes

PACKAGE_NAME = 'org.dignityhealth.healthelife.chw_ca.play'
MCP_NAME = 'dignity-health'
APP_LABEL = 'Dignity Health'

SCREEN_DEFINITIONS: dict[str, dict] = {}

FEATURE_SELECTORS: dict[str, dict] = {'get_medications': {'nav_path': ['Medications'],
                     'anchor_ids': ['medications'],
                     'screen_ids': [],
                     'boundary_label': None,
                     'bucket': 'tier1_read'},
 'get_results': {'nav_path': ['Results'],
                 'anchor_ids': ['results', 'imaging'],
                 'screen_ids': [],
                 'boundary_label': None,
                 'bucket': 'tier1_read'},
 'get_visit_summaries': {'nav_path': ['Visit Summary'],
                         'anchor_ids': ['visit summary'],
                         'screen_ids': [],
                         'boundary_label': None,
                         'bucket': 'tier1_read'},
 'list_messages': {'nav_path': ['Messaging'],
                   'anchor_ids': ['messaging'],
                   'screen_ids': [],
                   'boundary_label': None,
                   'bucket': 'tier1_read'},
 'read_message': {'nav_path': ['Messaging'],
                  'anchor_ids': ['messaging'],
                  'screen_ids': [],
                  'boundary_label': None,
                  'bucket': 'tier1_read'},
 'get_appointments': {'nav_path': ['Appointments'],
                      'anchor_ids': ['appointments'],
                      'screen_ids': [],
                      'boundary_label': None,
                      'bucket': 'tier1_read'},
 'send_message': {'nav_path': ['Messaging'],
                  'anchor_ids': ['messaging'],
                  'screen_ids': [],
                  'boundary_label': 'Send',
                  'bucket': 'tier2_commit'},
 'request_appointment': {'nav_path': ['Appointments'],
                         'anchor_ids': ['appointments', 'find a doctor & schedule'],
                         'screen_ids': [],
                         'boundary_label': 'Request Appointment',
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
