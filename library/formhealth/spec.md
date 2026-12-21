---
schema_version: '2.2'
apk_package: co.formhealth
mcp_server_name: formhealth
app_label: Formhealth
login_playbook: login.md
created_at: '2026-12-21T03:28:49.755162+00:00'
---

# Formhealth — MCP Server Implementation Specification

> **How to use this file:** Review or edit any section below in plain English. The Rocky Bridge builder agent reads this Markdown file directly to implement, validate, and test your MCP server in `rocky/library/formhealth/`.

## App Overview & User Goals
- **Android APK Package:** `co.formhealth`
- **MCP Server Name:** `formhealth`
- **Login Playbook:** `login.md` (with `login.lock.json` fast-path)
- **App Description:** This is a health app which is used for weight management. It provides a dietitian, physician assistant and physician. I can renew prescriptions, provide health status informaiton, schedule appointments, and chat
- **Requested Goals:** Schedule or modify appointments, view medications, request refills, add food to the food log, view resources shared with me, send messages to support, dietitian and medical, log blood pressure, view weight chnage history

## 1. Auto-Approved for Agent Control

### `get_home_overview` — View Home Overview & Tasks
- **Description:** Retrieve upcoming appointments, active tasks, and unread notifications from the Home screen.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`
- **Observed UI Anchors:** `tab-home`, `todo-card-formsort-flow`, `notifications-bell-btn`

### `list_medications` — View Medications
- **Description:** List recent and older prescribed medications along with their prescription dates.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> View All Medications
- **Grounded Screens:** `screen_00`, `screen_02`
- **Observed UI Anchors:** `medications-section-header`, `0.5ML`

### `get_vitals_and_weight_history` — View Vitals & Weight History
- **Description:** View your weight change history (last 30 days and all time) and blood pressure summary in Vitals.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> See your weight journey -> Show Weight History
- **Grounded Screens:** `screen_05`, `screen_06`
- **Observed UI Anchors:** `tab-vitals`, `home-vitals-entry-banner`

### `list_messages` — Read Care Team Messages
- **Description:** View available Support, Dietitian, and Medical messaging channels and read conversation history.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Support -> Support, Scheduling, billing, and account [ID_2]
- **Grounded Screens:** `screen_09`, `screen_11`
- **Observed UI Anchors:** `tab-support`, `chat-channel-card-support`, `chat-channel-card-dietitian`, `chat-channel-card-medical`

### `get_support_faqs` — View Support Quick Answers
- **Description:** Browse help topics and quick answers for prescriptions, appointments, and account questions.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Support
- **Grounded Screens:** `screen_09`, `screen_10`, `screen_12`
- **Observed UI Anchors:** `tab-support`, `faq-category-row-Prescriptions`, `faq-category-row-Appointments`, `faq-category-row-Other common questions`

### `list_appointments` — View Upcoming Appointments
- **Description:** Lists upcoming appointments under each care team provider (such as Physician Assistant and Registered Dietitian) from the Home screen.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`, `screen_14`
- **Observed UI Anchors:** `tab-home`

### `list_shared_resources` — View Shared Resources
- **Description:** Reads educational resources shared with you in the Resources section of the Home screen.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_14`
- **Observed UI Anchors:** `tab-home`, `resources-section-header`

### `get_weight_history` — View Weight Change History
- **Description:** Retrieves weight change summaries and historical weight entries (last 30 days and all time) from the Vitals screen.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> See your weight journey -> Show Weight History
- **Grounded Screens:** `screen_05`, `screen_06`
- **Observed UI Anchors:** `tab-vitals`, `home-vitals-entry-banner`

### `get_home_tasks` — View Home Tasks and Notifications
- **Description:** Reads pending tasks and unread notification items shown on the Home screen.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`
- **Observed UI Anchors:** `tab-home`, `todo-card-formsort-flow`, `notifications-bell-btn`

### `get_health_data_sync_status` — View Health Data Sync Status
- **Description:** Checks connected health data sync status and last reading information (such as Blood Glucose) under Settings.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Rescan -> Settings -> Health Data
- **Grounded Screens:** `screen_15`, `screen_16`
- **Observed UI Anchors:** `settings-header-btn`, `settings-health-data-btn`

### `get_scheduling_preferences` — View Scheduling Preferences
- **Description:** Reads your saved weekday availability preferences from the Settings screen.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Rescan -> Settings -> Scheduling Preferences
- **Grounded Screens:** `screen_15`, `screen_17`, `screen_18`, `screen_19`
- **Observed UI Anchors:** `settings-header-btn`, `settings-scheduling-prefs-btn`

### `log_blood_pressure` — Log Blood Pressure
- **Description:** Record a new blood pressure reading in the Vitals section.
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> See your weight journey
- **Grounded Screens:** `screen_05`, `screen_06`
- **Observed UI Anchors:** `tab-vitals`, `blood-pressure-log-reading-btn`

## 2. Requires Human Approval (Prior or During Operation)

### `modify_appointment` — Modify or Reschedule Appointment
- **Description:** Modify or reschedule an upcoming appointment with your care provider.
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `require_approval_prior` (approval_timing: `prior`)
- **Navigation Path:** Home -> Modify appointment with Provider
- **Grounded Screens:** `screen_00`, `screen_01`
- **Observed UI Anchors:** `tab-home`
- **Safety Boundary Button:** `Reschedule`
- **Policy Limits:** max_executions_per_day=1

### `request_medication_refill` — Request Medication Refill
- **Description:** Submit a prescription refill request for a current or other medication.
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `require_approval_prior` (approval_timing: `prior`)
- **Navigation Path:** Home -> View All Medications -> Refill
- **Grounded Screens:** `screen_00`, `screen_02`, `screen_03`, `screen_04`
- **Observed UI Anchors:** `medications-section-header`
- **Safety Boundary Button:** `Request Refill`

### `log_weight_entry` — Log Weight Entry
- **Description:** Add a new weight measurement to your Vitals weight history.
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `require_approval_during` (approval_timing: `during`)
- **Navigation Path:** Home -> See your weight journey -> Show Weight History
- **Grounded Screens:** `screen_06`
- **Observed UI Anchors:** `tab-vitals`, `add-weight-entry-button`

### `add_food_log_entry` — Add Food Log Entry
- **Description:** Log a meal to your Food Log using text entry with optional meal type, date, and time.
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `require_approval_during` (approval_timing: `during`)
- **Navigation Path:** Home -> Food Log -> Text Only
- **Grounded Screens:** `screen_07`, `screen_08`
- **Observed UI Anchors:** `tab-food-log`, `food-log-text-only-btn`, `date-field-button`, `time-field-button`
- **Safety Boundary Button:** `Submit`

### `send_care_team_message` — Send Message to Care Team
- **Description:** Send a message to the Support, Dietitian, or Medical team channel.
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `require_approval_during` (approval_timing: `during`)
- **Navigation Path:** Home -> Support -> Support, Scheduling, billing, and account [ID_2]
- **Grounded Screens:** `screen_09`, `screen_11`
- **Observed UI Anchors:** `chat-channel-card-support`, `chat-channel-card-dietitian`, `chat-channel-card-medical`, `chat-message-input`

### `request_prescription_refill` — Request Prescription Refill
- **Description:** Submits a prescription refill request for a current or other medication.
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `require_approval_prior` (approval_timing: `prior`)
- **Navigation Path:** Home -> View All Medications -> Refill
- **Grounded Screens:** `screen_00`, `screen_02`, `screen_03`, `screen_04`, `screen_14`
- **Observed UI Anchors:** `medications-section-header`
- **Safety Boundary Button:** `Request Refill`

## 3. Forbidden for Any Agent to Use
- *(None configured)*

## 5. Discovered Screen Reference (Redacted Fixtures)
- `screen_00` **Notifications, unread items** (Path: Home; Fixture: `discovery/fixtures/screen_00.xml`)
- `screen_01` **Modify appointment** (Path: Home -> Modify appointment with Provider; Fixture: `discovery/fixtures/screen_01.xml`)
- `screen_02` **My Medications** (Path: Home -> View All Medications; Fixture: `discovery/fixtures/screen_02.xml`)
- `screen_03` **Refill Other Medication** (Path: Home -> View All Medications -> Refill Other Medications; Fixture: `discovery/fixtures/screen_03.xml`)
- `screen_04` **Prescription [ID_1] request** (Path: Home -> View All Medications -> Refill; Fixture: `discovery/fixtures/screen_04.xml`)
- `screen_05` **Vitals** (Path: Home -> See your weight journey; Fixture: `discovery/fixtures/screen_05.xml`)
- `screen_06` **Vitals** (Path: Home -> See your weight journey -> Show Weight History; Fixture: `discovery/fixtures/screen_06.xml`)
- `screen_07` **Close camera** (Path: Home -> Food Log; Fixture: `discovery/fixtures/screen_07.xml`)
- `screen_08` **Food Log Entry** (Path: Home -> Food Log -> Text Only; Fixture: `discovery/fixtures/screen_08.xml`)
- `screen_09` **How can we help you?** (Path: Home -> Support; Fixture: `discovery/fixtures/screen_09.xml`)
- `screen_10` **Appointments** (Path: Home -> Support -> Appointments; Fixture: `discovery/fixtures/screen_10.xml`)
- `screen_11` **Support** (Path: Home -> Support -> Support, Scheduling, billing, and account [ID_2]; Fixture: `discovery/fixtures/screen_11.xml`)
- `screen_12` **Prescriptions** (Path: Home -> Support -> Prescriptions; Fixture: `discovery/fixtures/screen_12.xml`)
- `screen_13` **Enable Push Notifications** (Path: Home -> Stay Informed; Fixture: `discovery/fixtures/screen_13.xml`)

## 6. Builder Agent Implementation Rules
- Use `rocky-core` shared primitives (`AndroidDevice`, `ViewportMetrics`, `SelectorChain`, `LoginPlayer`, `MCPServer`).
- Zero hardcoded pixel coordinates; strip Android 16 launcher taskbar (`filter_non_system_nodes`).
- Keep MCP tool schemas flat (no recursive `$ref` / complex `oneOf`); return domain errors via `CallToolResult(is_error=True)`.
- Enforce all `Requires Human Approval` and `Forbidden` rules server-side against `~/.config/rocky/policies.yaml` (keyed by APK `co.formhealth`).
- NEVER expose any feature listed in Section 3 (`Forbidden for Any Agent to Use`) as an MCP tool.
