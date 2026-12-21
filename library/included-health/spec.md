---
schema_version: '2.2'
apk_package: com.grandroundshealth.m
mcp_server_name: included-health
app_label: Included Health
login_playbook: login.md
created_at: '2026-12-21T04:02:52.801082+00:00'
---

# Included Health — MCP Server Implementation Specification

> **How to use this file:** Review or edit any section below in plain English. The Rocky Bridge builder agent reads this Markdown file directly to implement, validate, and test your MCP server in `rocky/library/included-health/`.

## App Overview & User Goals
- **Android APK Package:** `com.grandroundshealth.m`
- **MCP Server Name:** `included-health`
- **Login Playbook:** `login.md` (with `login.lock.json` fast-path)
- **App Description:** Included Health care navigation & benefits Android app (migrated from legacy flowers repo).
- **Requested Goals:** Documents, Labs & imaging, Prescriptions, Care cases, Doctor recommendations, Claims history, Care messages, Send message

## 1. Auto-Approved for Agent Control

### `get_documents` — Get Documents
- **Description:** List medical documents and uploaded records in Included Health.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Activity -> Documents
- **Observed UI Anchors:** `tab_view_activity`

### `read_document` — Read Document
- **Description:** Open and extract text from an Included Health document.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Activity -> Documents
- **Observed UI Anchors:** `tab_view_activity`

### `get_labs_and_imaging` — Get Labs & Imaging
- **Description:** List laboratory results and imaging reports.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Activity -> Labs
- **Observed UI Anchors:** `tab_view_activity`

### `get_prescriptions` — Get Prescriptions
- **Description:** List current and historical prescriptions in Included Health.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Me -> Prescriptions
- **Observed UI Anchors:** `tab_view_me`

### `get_cases` — Get Care Cases
- **Description:** List active and closed care coordination cases.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Activity -> Cases
- **Observed UI Anchors:** `tab_view_activity`

### `get_doctor_recommendations` — Get Doctor Recommendations
- **Description:** Read provider recommendations prepared by Included Health.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Activity -> Recommendations
- **Observed UI Anchors:** `tab_view_activity`

### `get_claims_history` — Get Claims History
- **Description:** Read insurance claims history and benefit breakdowns.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Me -> Claims
- **Observed UI Anchors:** `tab_view_me`

### `list_messages` — List Care Messages
- **Description:** List Included Health care team message threads.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Messages
- **Observed UI Anchors:** `tab_view_messages`, `tab_view_talk`

### `read_message` — Read Care Message
- **Description:** Open a care team thread and read message contents.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Messages
- **Observed UI Anchors:** `tab_view_messages`, `tab_view_talk`

## 2. Requires Human Approval (Prior or During Operation)

### `send_message` — Send Care Team Message
- **Description:** Send a message to the Included Health care team (server-side gated).
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `require_approval_during` (approval_timing: `during`)
- **Navigation Path:** Home -> Messages
- **Observed UI Anchors:** `tab_view_messages`, `tab_view_talk`
- **Safety Boundary Button:** `Send`

## 3. Forbidden for Any Agent to Use
- *(None configured)*

## 6. Builder Agent Implementation Rules
- Use `rocky-core` shared primitives (`AndroidDevice`, `ViewportMetrics`, `SelectorChain`, `LoginPlayer`, `MCPServer`).
- Zero hardcoded pixel coordinates; strip Android 16 launcher taskbar (`filter_non_system_nodes`).
- Keep MCP tool schemas flat (no recursive `$ref` / complex `oneOf`); return domain errors via `CallToolResult(is_error=True)`.
- Enforce all `Requires Human Approval` and `Forbidden` rules server-side against `~/.config/rocky/policies.yaml` (keyed by APK `com.grandroundshealth.m`).
- NEVER expose any feature listed in Section 3 (`Forbidden for Any Agent to Use`) as an MCP tool.
