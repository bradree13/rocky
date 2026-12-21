---
schema_version: '2.2'
apk_package: co.formhealth
mcp_name: form-health
app_label: Form Health
---
# Form Health — Login Playbook

1. Launch `co.formhealth`.
2. Tap `Use Email` (`login-use-email-link`), fill email (`login-email-input`), and tap `Send Code` (`login-send-code-btn`).
3. Fetch fresh post-login OTP via `rocky driver fetch-otp --source gmail`, fill `login-code-input`, and submit (`login-verify-btn`).
4. Confirm bottom navigation tabs (`tab-home`, `tab-food-log`, `tab-support`, `tab-vitals`).
