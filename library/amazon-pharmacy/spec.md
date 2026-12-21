---
schema_version: '2.2'
apk_package: com.amazon.mShop.android.shopping
mcp_server_name: amazon-pharmacy
app_label: Amazon Pharmacy
login_playbook: login.md
created_at: '2026-12-21T04:02:52.801056+00:00'
---

# Amazon Pharmacy — MCP Server Implementation Specification

> **How to use this file:** Review or edit any section below in plain English. The Rocky Bridge builder agent reads this Markdown file directly to implement, validate, and test your MCP server in `rocky/library/amazon-pharmacy/`.

## App Overview & User Goals
- **Android APK Package:** `com.amazon.mShop.android.shopping`
- **MCP Server Name:** `amazon-pharmacy`
- **Login Playbook:** `login.md` (with `login.lock.json` fast-path)
- **App Description:** Amazon Pharmacy inside the Amazon Shopping Android app (migrated from legacy wally repo).
- **Requested Goals:** Open Amazon Pharmacy, View active medications and prices, Inspect pharmacy orders

## 1. Auto-Approved for Agent Control

### `open_pharmacy` — Open Amazon Pharmacy
- **Description:** Navigate into Amazon Pharmacy store mode inside the Amazon app.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Pharmacy
- **Observed UI Anchors:** `subnav_underline_button_holder`, `subnav_button_text`, `store_search_bar`

### `get_active_medications` — Get Active Medications
- **Description:** Read active prescriptions, dosage details, and insurance/retail pricing.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Pharmacy -> Medications
- **Observed UI Anchors:** `prescription-badge`, `insurance-price-label`, `retail-price-label`

### `get_orders` — Get Pharmacy Orders
- **Description:** Read active and past Amazon Pharmacy prescription orders and shipment status.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Pharmacy -> Orders
- **Observed UI Anchors:** `orders-action-button`, `forward-link-to-order`

## 2. Requires Human Approval (Prior or During Operation)
- *(None configured)*

## 3. Forbidden for Any Agent to Use
- *(None configured)*

## 6. Builder Agent Implementation Rules
- Use `rocky-core` shared primitives (`AndroidDevice`, `ViewportMetrics`, `SelectorChain`, `LoginPlayer`, `MCPServer`).
- Zero hardcoded pixel coordinates; strip Android 16 launcher taskbar (`filter_non_system_nodes`).
- Keep MCP tool schemas flat (no recursive `$ref` / complex `oneOf`); return domain errors via `CallToolResult(is_error=True)`.
- Enforce all `Requires Human Approval` and `Forbidden` rules server-side against `~/.config/rocky/policies.yaml` (keyed by APK `com.amazon.mShop.android.shopping`).
- NEVER expose any feature listed in Section 3 (`Forbidden for Any Agent to Use`) as an MCP tool.
