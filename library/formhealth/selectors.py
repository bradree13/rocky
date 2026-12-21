"""Grounded UI selectors for Formhealth (`co.formhealth`).

Auto-generated from `mcp_spec.md` and PHI-redacted discovery fixtures.
Zero hardcoded pixel coordinates; all lookups strip Android 16 launcher taskbars.
"""

from __future__ import annotations

from collections.abc import Sequence

from rocky_core.device import UiNode
from rocky_core.selectors import Locator, SelectorChain
from rocky_core.viewport import app_nodes

PACKAGE_NAME = 'co.formhealth'
MCP_NAME = 'formhealth'
APP_LABEL = 'Formhealth'

SCREEN_DEFINITIONS: dict[str, dict] = {'screen_00': {'title': 'Notifications, unread items',
               'anchor_ids': ['notifications-bell-btn',
                              'settings-header-btn',
                              'todo-card-formsort-flow',
                              'home-push-notification-card',
                              'medications-section-header',
                              'home-vitals-entry-banner'],
               'headings': ['My Tasks',
                            'Congrats on 3 months!',
                            '[REDACTED_NOTE_2]',
                            'Stay Informed',
                            'Appointments'],
               'nav_path': ['Home']},
 'screen_01': {'title': 'Modify appointment',
               'anchor_ids': [],
               'headings': ['Modify appointment',
                            'Are you sure you want to modify your appointment?',
                            'Your appointment is in 1 week',
                            'December 29th, 1:00 PM PST',
                            'Provider'],
               'nav_path': ['Home', 'Modify appointment with Provider']},
 'screen_02': {'title': 'My Medications',
               'anchor_ids': ['header-back-button', '0.5ML'],
               'headings': ['My Medications',
                            'Recent Medications',
                            'Zepbound Subcutaneous Solution Auto-injector 7.5 MG/0.5ML',
                            'Refill',
                            'Prescribed on 12/2/26'],
               'nav_path': ['Home', 'View All Medications']},
 'screen_03': {'title': 'Refill Other Medication',
               'anchor_ids': ['header-back-button'],
               'headings': ['Refill Other Medication', 'Request a Refill'],
               'nav_path': ['Home', 'View All Medications', 'Refill Other Medications']},
 'screen_04': {'title': 'Prescription [ID_1] request',
               'anchor_ids': [],
               'headings': ['Prescription [ID_1] request',
                            'Checking refill status...',
                            'Zepbound Subcutaneous Solution Auto-injector 7.5 MG/0.5ML',
                            'Loading...'],
               'nav_path': ['Home', 'View All Medications', 'Refill']},
 'screen_05': {'title': 'Vitals',
               'anchor_ids': ['header-back-button',
                              'blood-pressure-log-reading-btn',
                              'tab-home',
                              'tab-food-log',
                              'tab-support',
                              'tab-vitals'],
               'headings': ['Vitals',
                            'Weight Change',
                            'Show Weight History',
                            'Blood Pressure',
                            'Start logging your blood pressure'],
               'nav_path': ['Home', 'See your weight journey']},
 'screen_06': {'title': 'Vitals',
               'anchor_ids': ['header-back-button',
                              'add-weight-entry-button',
                              'blood-pressure-log-reading-btn',
                              'tab-home',
                              'tab-food-log',
                              'tab-support'],
               'headings': ['Vitals',
                            'Weight Change',
                            'Hide Weight History',
                            'LAST 30 DAYS',
                            'ALL TIME'],
               'nav_path': ['Home', 'See your weight journey', 'Show Weight History']},
 'screen_07': {'title': 'Close camera',
               'anchor_ids': ['food-log-upload-photo-btn', 'food-log-text-only-btn'],
               'headings': ['Camera access is needed to take photos.',
                            'Grant Camera Access',
                            'Upload Photo',
                            'Text Only'],
               'nav_path': ['Home', 'Food Log']},
 'screen_08': {'title': 'Food Log Entry',
               'anchor_ids': ['header-back-button', 'date-field-button', 'time-field-button'],
               'headings': ['Food Log Entry',
                            'Type of meal (optional)',
                            'Dec 20, 2026',
                            '7:23 PM',
                            'Submit'],
               'nav_path': ['Home', 'Food Log', 'Text Only']},
 'screen_09': {'title': 'How can we help you?',
               'anchor_ids': ['faq-category-row-Prescriptions',
                              'faq-category-row-Appointments',
                              ' Billing',
                              'faq-category-row-Other common questions',
                              'faq-category-row-Provide Feedback',
                              'chat-channel-card-support'],
               'headings': ['How can we help you?',
                            'Quick Answers',
                            'Prescriptions',
                            'Appointments',
                            'Account / Billing'],
               'nav_path': ['Home', 'Support']},
 'screen_10': {'title': 'Appointments',
               'anchor_ids': ['header-back-button',
                              "faq-topic-row-I'm having trouble scheduling an appointment",
                              'faq-topic-row-I need to cancel my appointment today',
                              'faq-topic-row-Scheduling Preferences'],
               'headings': ['Appointments',
                            "I'm having trouble scheduling an appointment",
                            'I need to cancel my appointment today',
                            'Scheduling Preferences'],
               'nav_path': ['Home', 'Support', 'Appointments']},
 'screen_11': {'title': 'Support',
               'anchor_ids': ['header-back-button', 'chat-message-input'],
               'headings': ['Support',
                            "Don't miss a message, enable notifications.",
                            'Enable',
                            '[REDACTED_NOTE_12]',
                            '[REDACTED_NOTE_13]'],
               'nav_path': ['Home', 'Support', 'Support, Scheduling, billing, and account [ID_2]']},
 'screen_12': {'title': 'Prescriptions',
               'anchor_ids': ['header-back-button',
                              'faq-topic-row-Check prescription status',
                              'faq-topic-row-My prior authorization was denied',
                              'faq-topic-row-Send my prescription to another pharmacy'],
               'headings': ['Prescriptions',
                            'Check prescription [ID_3]',
                            'My prior authorization was denied',
                            'Send my prescription to another pharmacy'],
               'nav_path': ['Home', 'Support', 'Prescriptions']},
 'screen_13': {'title': 'Enable Push Notifications',
               'anchor_ids': ['button2', 'button1'],
               'headings': ['Enable Push Notifications',
                            'Enable notifications from your Settings app.'],
               'nav_path': ['Home', 'Stay Informed']},
 'screen_14': {'title': 'Notifications, unread items',
               'anchor_ids': ['notifications-bell-btn',
                              'settings-header-btn',
                              'medications-section-header',
                              'home-vitals-entry-banner',
                              'food-log-add-entry-btn',
                              'resources-section-header'],
               'headings': ['Registered Dietitian',
                            'Tue. Dec 29, 1:40 PM PST',
                            'Medications',
                            'View All',
                            'Zepbound Subcutaneous Solution Auto-injector 5 MG/0.5ML'],
               'nav_path': ['Rescan', '(scrolled)']},
 'screen_15': {'title': 'Settings',
               'anchor_ids': ['settings-scheduling-prefs-btn',
                              'settings-health-data-btn',
                              'settings-sign-out-btn',
                              'tab-home',
                              'tab-food-log',
                              'tab-support'],
               'headings': ['Settings',
                            'Scheduling Preferences',
                            'Health Data',
                            'Sign Out',
                            'user1@example.test'],
               'nav_path': ['Rescan', 'Settings']},
 'screen_16': {'title': 'Health Data',
               'anchor_ids': [],
               'headings': ['Health Data',
                            'Blood Glucose: Not Syncing',
                            'Blood Glucose',
                            'Not Syncing',
                            'Last reading: No readings'],
               'nav_path': ['Rescan', 'Settings', 'Health Data']},
 'screen_17': {'title': 'Scheduling preferences',
               'anchor_ids': [],
               'headings': ['Scheduling preferences'],
               'nav_path': ['Rescan', 'Settings', 'Scheduling Preferences']},
 'screen_18': {'title': 'Scheduling preferences',
               'anchor_ids': [],
               'headings': ['Scheduling preferences',
                            '[REDACTED_NOTE_6]',
                            'Select all that apply.',
                            "I'm available any time.",
                            'Monday'],
               'nav_path': ['Rescan', 'Settings', 'Scheduling Preferences']},
 'screen_19': {'title': 'Scheduling preferences',
               'anchor_ids': [],
               'headings': ['Scheduling preferences', 'Wednesday', 'Thursday', 'Friday'],
               'nav_path': ['Rescan', 'Settings', 'Scheduling Preferences', '(scrolled)']}}

FEATURE_SELECTORS: dict[str, dict] = {'get_home_overview': {'nav_path': [],
                       'anchor_ids': ['tab-home',
                                      'todo-card-formsort-flow',
                                      'notifications-bell-btn'],
                       'screen_ids': ['screen_00'],
                       'boundary_label': None,
                       'bucket': 'tier1_read'},
 'list_medications': {'nav_path': ['View All Medications'],
                      'anchor_ids': ['medications-section-header', '0.5ML'],
                      'screen_ids': ['screen_00', 'screen_02'],
                      'boundary_label': None,
                      'bucket': 'tier1_read'},
 'get_vitals_and_weight_history': {'nav_path': ['See your weight journey', 'Show Weight History'],
                                   'anchor_ids': ['tab-vitals', 'home-vitals-entry-banner'],
                                   'screen_ids': ['screen_05', 'screen_06'],
                                   'boundary_label': None,
                                   'bucket': 'tier1_read'},
 'list_messages': {'nav_path': ['Support', 'Support, Scheduling, billing, and account [ID_2]'],
                   'anchor_ids': ['tab-support',
                                  'chat-channel-card-support',
                                  'chat-channel-card-dietitian',
                                  'chat-channel-card-medical'],
                   'screen_ids': ['screen_09', 'screen_11'],
                   'boundary_label': None,
                   'bucket': 'tier1_read'},
 'get_support_faqs': {'nav_path': ['Support'],
                      'anchor_ids': ['tab-support',
                                     'faq-category-row-Prescriptions',
                                     'faq-category-row-Appointments',
                                     'faq-category-row-Other common questions'],
                      'screen_ids': ['screen_09', 'screen_10', 'screen_12'],
                      'boundary_label': None,
                      'bucket': 'tier1_read'},
 'list_appointments': {'nav_path': [],
                       'anchor_ids': ['tab-home'],
                       'screen_ids': ['screen_00', 'screen_14'],
                       'boundary_label': None,
                       'bucket': 'tier1_read'},
 'list_shared_resources': {'nav_path': [],
                           'anchor_ids': ['tab-home', 'resources-section-header'],
                           'screen_ids': ['screen_14'],
                           'boundary_label': None,
                           'bucket': 'tier1_read'},
 'get_weight_history': {'nav_path': ['See your weight journey', 'Show Weight History'],
                        'anchor_ids': ['tab-vitals', 'home-vitals-entry-banner'],
                        'screen_ids': ['screen_05', 'screen_06'],
                        'boundary_label': None,
                        'bucket': 'tier1_read'},
 'get_home_tasks': {'nav_path': [],
                    'anchor_ids': ['tab-home', 'todo-card-formsort-flow', 'notifications-bell-btn'],
                    'screen_ids': ['screen_00'],
                    'boundary_label': None,
                    'bucket': 'tier1_read'},
 'get_health_data_sync_status': {'nav_path': ['Rescan', 'Settings', 'Health Data'],
                                 'anchor_ids': ['settings-header-btn', 'settings-health-data-btn'],
                                 'screen_ids': ['screen_15', 'screen_16'],
                                 'boundary_label': None,
                                 'bucket': 'tier1_read'},
 'get_scheduling_preferences': {'nav_path': ['Rescan', 'Settings', 'Scheduling Preferences'],
                                'anchor_ids': ['settings-header-btn',
                                               'settings-scheduling-prefs-btn'],
                                'screen_ids': ['screen_15', 'screen_17', 'screen_18', 'screen_19'],
                                'boundary_label': None,
                                'bucket': 'tier1_read'},
 'log_blood_pressure': {'nav_path': ['See your weight journey'],
                        'anchor_ids': ['tab-vitals', 'blood-pressure-log-reading-btn'],
                        'screen_ids': ['screen_05', 'screen_06'],
                        'boundary_label': None,
                        'bucket': 'tier2_commit'},
 'modify_appointment': {'nav_path': ['Modify appointment with Provider'],
                        'anchor_ids': ['tab-home'],
                        'screen_ids': ['screen_00', 'screen_01'],
                        'boundary_label': 'Reschedule',
                        'bucket': 'tier2_commit'},
 'request_medication_refill': {'nav_path': ['View All Medications', 'Refill'],
                               'anchor_ids': ['medications-section-header'],
                               'screen_ids': ['screen_00', 'screen_02', 'screen_03', 'screen_04'],
                               'boundary_label': 'Request Refill',
                               'bucket': 'tier2_commit'},
 'log_weight_entry': {'nav_path': ['See your weight journey', 'Show Weight History'],
                      'anchor_ids': ['tab-vitals', 'add-weight-entry-button'],
                      'screen_ids': ['screen_06'],
                      'boundary_label': None,
                      'bucket': 'tier2_commit'},
 'add_food_log_entry': {'nav_path': ['Food Log', 'Text Only'],
                        'anchor_ids': ['tab-food-log',
                                       'food-log-text-only-btn',
                                       'date-field-button',
                                       'time-field-button'],
                        'screen_ids': ['screen_07', 'screen_08'],
                        'boundary_label': 'Submit',
                        'bucket': 'tier2_commit'},
 'send_care_team_message': {'nav_path': ['Support',
                                         'Support, Scheduling, billing, and account [ID_2]'],
                            'anchor_ids': ['chat-channel-card-support',
                                           'chat-channel-card-dietitian',
                                           'chat-channel-card-medical',
                                           'chat-message-input'],
                            'screen_ids': ['screen_09', 'screen_11'],
                            'boundary_label': None,
                            'bucket': 'tier2_commit'},
 'request_prescription_refill': {'nav_path': ['View All Medications', 'Refill'],
                                 'anchor_ids': ['medications-section-header'],
                                 'screen_ids': ['screen_00',
                                                'screen_02',
                                                'screen_03',
                                                'screen_04',
                                                'screen_14'],
                                 'boundary_label': 'Request Refill',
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
