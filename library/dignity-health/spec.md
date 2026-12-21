---
schema_version: '2.2'
apk_package: org.dignityhealth.healthelife.chw_ca.play
mcp_server_name: dignity-health
app_label: Dignity Health
login_playbook: login.md
created_at: '2026-12-21T04:02:52.800885+00:00'
---

# Dignity Health — MCP Server Implementation Specification

> **How to use this file:** Review or edit any section below in plain English. The Rocky Bridge builder agent reads this Markdown file directly to implement, validate, and test your MCP server in `rocky/library/dignity-health/`.

## App Overview & User Goals
- **Android APK Package:** `org.dignityhealth.healthelife.chw_ca.play`
- **MCP Server Name:** `dignity-health`
- **Login Playbook:** `login.md` (with `login.lock.json` fast-path)
- **App Description:** Dignity Health patient portal Android app (migrated from legacy boucher repo).
- **Requested Goals:** View medications, Lab results, Visit summaries, Messages, Appointments, Send message, Request appointment

## 1. Auto-Approved for Agent Control

### `get_medications` — Get Medications
- **Description:** List active prescriptions and dosages in Dignity Health.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Medications
- **Observed UI Anchors:** `medications`

### `get_results` — Get Lab & Imaging Results
- **Description:** Read recent laboratory and imaging results.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Results
- **Observed UI Anchors:** `results`, `imaging`

### `get_visit_summaries` — Get Visit Summaries
- **Description:** Read clinical visit summaries and after-visit notes.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Visit Summary
- **Observed UI Anchors:** `visit summary`

### `list_messages` — List Messages
- **Description:** List inbox and sent message threads with care providers.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Messaging
- **Observed UI Anchors:** `messaging`

### `read_message` — Read Message Thread
- **Description:** Open and extract the full text of a provider message thread.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Messaging
- **Observed UI Anchors:** `messaging`

### `get_appointments` — Get Appointments
- **Description:** List upcoming and past Dignity Health appointments.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Appointments
- **Observed UI Anchors:** `appointments`

## 2. Requires Human Approval (Prior or During Operation)

### `send_message` — Send Care Team Message
- **Description:** Compose and send a message to a Dignity Health provider (server-side gated).
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `require_approval_during` (approval_timing: `during`)
- **Navigation Path:** Home -> Messaging
- **Observed UI Anchors:** `messaging`
- **Safety Boundary Button:** `Send`

### `request_appointment` — Request Appointment
- **Description:** Submit an appointment request with a Dignity Health provider (server-side gated).
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `require_approval_during` (approval_timing: `during`)
- **Navigation Path:** Home -> Appointments
- **Observed UI Anchors:** `appointments`, `find a doctor & schedule`
- **Safety Boundary Button:** `Request Appointment`

## 3. Forbidden for Any Agent to Use
- *(None configured)*

## 6. Builder Agent Implementation Rules
- Use `rocky-core` shared primitives (`AndroidDevice`, `ViewportMetrics`, `SelectorChain`, `LoginPlayer`, `MCPServer`).
- Zero hardcoded pixel coordinates; strip Android 16 launcher taskbar (`filter_non_system_nodes`).
- Keep MCP tool schemas flat (no recursive `$ref` / complex `oneOf`); return domain errors via `CallToolResult(is_error=True)`.
- Enforce all `Requires Human Approval` and `Forbidden` rules server-side against `~/.config/rocky/policies.yaml` (keyed by APK `org.dignityhealth.healthelife.chw_ca.play`).
- NEVER expose any feature listed in Section 3 (`Forbidden for Any Agent to Use`) as an MCP tool.
