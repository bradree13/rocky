"""Grounded UI selectors for Form Health (Legacy Surface) (`co.formhealth`).

Auto-generated from `mcp_spec.md` and PHI-redacted discovery fixtures.
Zero hardcoded pixel coordinates; all lookups strip Android 16 launcher taskbars.
"""

from __future__ import annotations

from collections.abc import Sequence

from rocky_core.device import UiNode
from rocky_core.selectors import Locator, SelectorChain
from rocky_core.viewport import app_nodes

PACKAGE_NAME = 'co.formhealth'
MCP_NAME = 'form-health'
APP_LABEL = 'Form Health (Legacy Surface)'

SCREEN_DEFINITIONS: dict[str, dict] = {}

FEATURE_SELECTORS: dict[str, dict] = {'get_tasks': {'nav_path': [],
               'anchor_ids': ['tab-home'],
               'screen_ids': [],
               'boundary_label': None,
               'bucket': 'tier1_read'},
 'get_appointments': {'nav_path': [],
                      'anchor_ids': ['tab-home', 'home-schedule-unbooked-banner-medical-btn'],
                      'screen_ids': [],
                      'boundary_label': None,
                      'bucket': 'tier1_read'},
 'get_medications': {'nav_path': ['Medications'],
                     'anchor_ids': ['medications-section-header'],
                     'screen_ids': [],
                     'boundary_label': None,
                     'bucket': 'tier1_read'},
 'get_vitals': {'nav_path': ['Vitals'],
                'anchor_ids': ['tab-vitals',
                               'vitals-screen',
                               'vitals-weight-section',
                               'vitals-blood-pressure-section'],
                'screen_ids': [],
                'boundary_label': None,
                'bucket': 'tier1_read'},
 'list_messages': {'nav_path': ['Support'],
                   'anchor_ids': ['tab-support',
                                  'chat-channel-card-support',
                                  'chat-channel-card-dietitian',
                                  'chat-channel-card-medical'],
                   'screen_ids': [],
                   'boundary_label': None,
                   'bucket': 'tier1_read'},
 'read_message': {'nav_path': ['Support'],
                  'anchor_ids': ['chat-section', 'chat-message-list'],
                  'screen_ids': [],
                  'boundary_label': None,
                  'bucket': 'tier1_read'},
 'schedule_appointment': {'nav_path': [],
                          'anchor_ids': ['home-schedule-unbooked-banner-medical-btn',
                                         'home-schedule-unbooked-banner-dietitian-btn'],
                          'screen_ids': [],
                          'boundary_label': 'Confirm',
                          'bucket': 'tier2_commit'},
 'request_refill': {'nav_path': ['Medications'],
                    'anchor_ids': ['medications-section-header'],
                    'screen_ids': [],
                    'boundary_label': 'Request Refill',
                    'bucket': 'tier2_commit'},
 'send_message': {'nav_path': ['Support'],
                  'anchor_ids': ['chat-message-input', 'chat-send-message-button'],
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
