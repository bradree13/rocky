---
schema_version: '2.2'
apk_package: com.grandroundshealth.m
mcp_name: included-health
app_label: Included Health
---
# Included Health — Login Playbook

1. Launch `com.grandroundshealth.m`.
2. If native unlock screen appears (`btn_unlock`), tap Unlock or Log In.
3. On Chrome Custom Tab (`login.includedhealth.com`), fill email (`email-field-input`) and encrypted password (`login-password-input`) via `rocky driver fill-form` and tap `Log in`.
4. Confirm authenticated bottom tabs (`tab_view_home`, `tab_view_messages`, `tab_view_activity`, `tab_view_me`).
