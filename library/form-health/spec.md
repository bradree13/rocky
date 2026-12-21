---
schema_version: '2.2'
apk_package: co.formhealth
mcp_server_name: form-health
app_label: Form Health (Legacy Surface)
login_playbook: login.md
created_at: '2026-12-21T04:02:52.801094+00:00'
---

# Form Health (Legacy Surface) — MCP Server Implementation Specification

> **How to use this file:** Review or edit any section below in plain English. The Rocky Bridge builder agent reads this Markdown file directly to implement, validate, and test your MCP server in `rocky/library/form-health/`.

## App Overview & User Goals
- **Android APK Package:** `co.formhealth`
- **MCP Server Name:** `form-health`
- **Login Playbook:** `login.md` (with `login.lock.json` fast-path)
- **App Description:** Form Health weight management Android app (legacy-compatible tool surface migrated from mountain repo).
- **Requested Goals:** Tasks, Appointments, Medications, Vitals, Messages, Schedule appointment, Request refill, Send message

## 1. Auto-Approved for Agent Control

### `get_tasks` — Get Tasks
- **Description:** Read pending Form Health tasks and reminders on the Home screen.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Observed UI Anchors:** `tab-home`

### `get_appointments` — Get Appointments
- **Description:** List upcoming Medical and Dietitian appointments.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Observed UI Anchors:** `tab-home`, `home-schedule-unbooked-banner-medical-btn`

### `get_medications` — Get Medications
- **Description:** List active and past Form Health prescriptions.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Medications
- **Observed UI Anchors:** `medications-section-header`

### `get_vitals` — Get Vitals
- **Description:** Read weight history and blood pressure readings in Vitals.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Vitals
- **Observed UI Anchors:** `tab-vitals`, `vitals-screen`, `vitals-weight-section`, `vitals-blood-pressure-section`

### `list_messages` — List Messages
- **Description:** List Support, Dietitian, and Medical chat channels.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Support
- **Observed UI Anchors:** `tab-support`, `chat-channel-card-support`, `chat-channel-card-dietitian`, `chat-channel-card-medical`

### `read_message` — Read Message Channel
- **Description:** Open a Form Health care channel and read recent messages.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Support
- **Observed UI Anchors:** `chat-section`, `chat-message-list`

## 2. Requires Human Approval (Prior or During Operation)

### `schedule_appointment` — Schedule Appointment
- **Description:** Schedule or reschedule a Form Health provider appointment (server-side gated).
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `require_approval_during` (approval_timing: `during`)
- **Navigation Path:** Home
- **Observed UI Anchors:** `home-schedule-unbooked-banner-medical-btn`, `home-schedule-unbooked-banner-dietitian-btn`
- **Safety Boundary Button:** `Confirm`

### `request_refill` — Request Prescription Refill
- **Description:** Submit a Form Health medication refill request (server-side gated).
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `require_approval_during` (approval_timing: `during`)
- **Navigation Path:** Home -> Medications
- **Observed UI Anchors:** `medications-section-header`
- **Safety Boundary Button:** `Request Refill`

### `send_message` — Send Care Team Message
- **Description:** Send a message in a Form Health care channel (server-side gated).
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `require_approval_during` (approval_timing: `during`)
- **Navigation Path:** Support
- **Observed UI Anchors:** `chat-message-input`, `chat-send-message-button`
- **Safety Boundary Button:** `Send`

## 3. Forbidden for Any Agent to Use
- *(None configured)*

## 6. Builder Agent Implementation Rules
- Use `rocky-core` shared primitives (`AndroidDevice`, `ViewportMetrics`, `SelectorChain`, `LoginPlayer`, `MCPServer`).
- Zero hardcoded pixel coordinates; strip Android 16 launcher taskbar (`filter_non_system_nodes`).
- Keep MCP tool schemas flat (no recursive `$ref` / complex `oneOf`); return domain errors via `CallToolResult(is_error=True)`.
- Enforce all `Requires Human Approval` and `Forbidden` rules server-side against `~/.config/rocky/policies.yaml` (keyed by APK `co.formhealth`).
- NEVER expose any feature listed in Section 3 (`Forbidden for Any Agent to Use`) as an MCP tool.
