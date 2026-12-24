---
schema_version: '2.2'
slug: walmart
mcp_name: walmart
app_label: Walmart
package_name: com.walmart.android
login_pattern: pre_authenticated
identity_name: brad
authenticated_shell_ids:
- navigationHeaderSeparator
- visual_nav_view
- visual_nav_recycler_view
- visual_nav_card_container
---

# Walmart — Login Playbook

## Logged-In Check
- Main navigation indicators are visible: `navigationHeaderSeparator`, `visual_nav_view`, `visual_nav_recycler_view`, `visual_nav_card_container`

## Steps
1. App is already authenticated; verify the main screen loads.

## Notes
- Edit any step above in plain English, then run `uv run rocky replay-login <path>/login.md`.
- When Antigravity verifies your edits live, Rocky automatically locks a fast zero-token `login.lock.json`.
