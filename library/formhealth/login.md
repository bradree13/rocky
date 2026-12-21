---
schema_version: '2.2'
slug: formhealth
mcp_name: formhealth
app_label: Formhealth
package_name: co.formhealth
login_pattern: email_gmail
identity_name: default

otp_helper_package: com.google.android.gm
otp_sender_hint: Form Health Notifications

authenticated_shell_ids: ["tab-home", "tab-food-log", "tab-support", "tab-vitals"]
---

# Formhealth — Login Playbook

## Logged-In Check
- The user is already logged in if any authenticated shell element is visible (`tab-home`, `tab-food-log`, `tab-support`, `tab-vitals`, or `home-scroll-view` / `settings-header-btn`).

## Steps
1. If the phone login screen (`login-phone-input`) is shown, tap **Use Email Instead** (`login-use-email-link`) to switch to email login.
2. Enter `{{identity.email}}` into `login-email-input` and tap **Send Login Code** (`login-send-code-btn`).
3. Wait for the **Check your email** screen (`login-code-input`), retrieve the one-time code from on-tablet Gmail (`com.google.android.gm`, sender hint: `Form Health Notifications`), enter it into `login-code-input`, and tap **Verify Code** (`login-verify-code-btn`).
4. Wait for the loading overlay (`loading-overlay`) to clear and the authenticated home screen (`tab-home`, `home-scroll-view`) to appear.
