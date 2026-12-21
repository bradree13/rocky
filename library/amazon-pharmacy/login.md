---
schema_version: '2.2'
apk_package: com.amazon.mShop.android.shopping
mcp_name: amazon-pharmacy
app_label: Amazon Pharmacy
---
# Amazon Pharmacy — Login Playbook

1. Launch `com.amazon.mShop.android.shopping`.
2. Verify active Amazon session or sign in with vault credentials via `rocky driver fill-form`.
3. Navigate to `Pharmacy` (`subnav_button_text`).
4. If prompted for Amazon Pharmacy CVF OTP (`cvf-input-code`), fetch fresh post-login OTP via `rocky driver fetch-otp --source auto` and submit.
5. Verify Pharmacy store shell (`store_search_bar` or `orders-action-button`).
