---
schema_version: '2.2'
apk_package: org.dignityhealth.healthelife.chw_ca.play
mcp_name: dignity-health
app_label: Dignity Health
---
# Dignity Health — Login Playbook

1. Launch `org.dignityhealth.healthelife.chw_ca.play`.
2. If on welcome screen, tap `Sign in to your account` (`login_button_id`).
3. Fill username/email (`txtEmailID`) and encrypted password (`txtPassword`) via secret-safe `rocky driver fill-form`, then tap `Sign In` (`signIn`).
4. If prompted for a verification code (`verificationCode`), fetch a fresh post-login OTP via `rocky driver fetch-otp --source auto` and submit (`btnVerify`).
5. Confirm authenticated home tiles (`Medications`, `Results`, `Messaging`, `Appointments`).
