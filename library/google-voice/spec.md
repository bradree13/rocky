---
schema_version: '2.2'
apk_package: com.google.android.apps.googlevoice
mcp_server_name: google-voice
app_label: Google Voice
login_playbook: login.md
created_at: '2026-12-21T04:02:52.801067+00:00'
---

# Google Voice — MCP Server Implementation Specification

> **How to use this file:** Review or edit any section below in plain English. The Rocky Bridge builder agent reads this Markdown file directly to implement, validate, and test your MCP server in `rocky/library/google-voice/`.

## App Overview & User Goals
- **Android APK Package:** `com.google.android.apps.googlevoice`
- **MCP Server Name:** `google-voice`
- **Login Playbook:** `login.md` (with `login.lock.json` fast-path)
- **App Description:** Google Voice Android messaging & voicemail app (migrated from legacy stockton repo).
- **Requested Goals:** List SMS messages, Read SMS threads, List voicemails, Read voicemail transcripts, Send SMS message

## 1. Auto-Approved for Agent Control

### `list_messages` — List SMS Messages
- **Description:** List recent Google Voice SMS threads with sender, time, and snippet.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Messages
- **Observed UI Anchors:** `navigation_bar_item_large_label_view`, `conversationlist_item_conversation_name`, `conversationlist_item_last_message_text`

### `read_message` — Read SMS Thread
- **Description:** Open a Google Voice SMS conversation and extract message history.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Messages
- **Observed UI Anchors:** `conversationlist_item_conversation_name`

### `list_voicemails` — List Voicemails
- **Description:** List Google Voice voicemail entries with caller, duration, and transcript preview.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Voicemail
- **Observed UI Anchors:** `voicemail_unexpanded_name`, `voicemail_unexpanded_snippet`, `voicemail_unexpanded_duration`

### `read_voicemail` — Read Voicemail Transcript
- **Description:** Open a voicemail entry and extract the full transcript.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Voicemail
- **Observed UI Anchors:** `voicemail_unexpanded_name`

## 2. Requires Human Approval (Prior or During Operation)

### `send_message` — Send SMS Message
- **Description:** Compose and send a Google Voice SMS message (server-side gated with allowed_recipients & daily limits).
- **Capability Type:** `tier2_commit` (External / Irreversible Commitment)
- **Agent Permission:** `require_approval_during` (approval_timing: `during`)
- **Navigation Path:** Messages
- **Observed UI Anchors:** `fab`, `conversationlist_item_conversation_name`
- **Safety Boundary Button:** `Send`

## 3. Forbidden for Any Agent to Use
- *(None configured)*

## 6. Builder Agent Implementation Rules
- Use `rocky-core` shared primitives (`AndroidDevice`, `ViewportMetrics`, `SelectorChain`, `LoginPlayer`, `MCPServer`).
- Zero hardcoded pixel coordinates; strip Android 16 launcher taskbar (`filter_non_system_nodes`).
- Keep MCP tool schemas flat (no recursive `$ref` / complex `oneOf`); return domain errors via `CallToolResult(is_error=True)`.
- Enforce all `Requires Human Approval` and `Forbidden` rules server-side against `~/.config/rocky/policies.yaml` (keyed by APK `com.google.android.apps.googlevoice`).
- NEVER expose any feature listed in Section 3 (`Forbidden for Any Agent to Use`) as an MCP tool.
