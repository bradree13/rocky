---
schema_version: '2.2'
slug: lowes
mcp_name: lowes
app_label: Lowes
package_name: com.lowes.android
login_pattern: pre_authenticated
identity_name: brad
authenticated_shell_ids:
- navHostFragment
- tabLayout
- bottomNavigationView
- entryToolbar
---

# Lowes — Login Playbook

## Logged-In Check
- Main navigation indicators are visible: `navHostFragment`, `tabLayout`, `bottomNavigationView`, `entryToolbar`

## Steps
1. App is already authenticated; verify the main screen loads.

## Notes
- Edit any step above in plain English, then run `uv run rocky replay-login <path>/login.md`.
- When Antigravity verifies your edits live, Rocky automatically locks a fast zero-token `login.lock.json`.
