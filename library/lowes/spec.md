---
schema_version: '2.2'
apk_package: com.lowes.android
mcp_server_name: lowes
app_label: Lowes
login_playbook: login.md
created_at: '2026-12-24T06:27:17.583721+00:00'
---

# Lowes — MCP Server Implementation Specification

> **How to use this file:** Review or edit any section below in plain English. The Rocky Bridge builder agent reads this Markdown file directly to implement, validate, and test your MCP server in `rocky/library/lowes/`.

## App Overview & User Goals
- **Android APK Package:** `com.lowes.android`
- **MCP Server Name:** `lowes`
- **Login Playbook:** `login.md` (with `login.lock.json` fast-path)
- **App Description:** I want to be able to search for products to see if they are in stock, where they are located and what the current price is. I also want to be able to add items to my cart. I want to be able to manage my cart: list items, remove items.
- **Requested Goals:** Search for a product based on a description and then return potential matches, search for a product based on an item #, search for a product based on a model number, retrieve a price for a product, for a given product determine how many are in stock, add the product to my cart for pickup, add a product to my cart for shipping, tell me what products are in my cart, change the count of the product in my cart, remove a product from my cart, tell me the total cost for my cart.

## 1. Auto-Approved for Agent Control

### `get_store_overview` — Get Store Overview
- **Description:** Retrieve the currently selected local Lowe's store and featured shopping departments from the Home screen.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`

### `search_products` — Search Products
- **Description:** Search for Lowe's products by description, item number, or model number and return potential matches.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`

### `get_product_details` — Get Product Price, Stock, and Location
- **Description:** Retrieve the current price, available in-stock count, and in-store location for a given product.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`

### `add_to_cart_for_pickup` — Add Product to Cart for Pickup
- **Description:** Add a selected product to the shopping cart with store pickup fulfillment.
- **Capability Type:** `tier1_stage` (Safe Reversible Staging)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`

### `add_to_cart_for_shipping` — Add Product to Cart for Shipping
- **Description:** Add a selected product to the shopping cart with shipping delivery fulfillment.
- **Capability Type:** `tier1_stage` (Safe Reversible Staging)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`

### `get_cart_summary` — Get Cart Items and Total Cost
- **Description:** List all products currently in the shopping cart along with their quantities and the total cart cost.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`

### `update_cart_item_quantity` — Update Cart Item Quantity
- **Description:** Change the quantity count of an existing product in the shopping cart.
- **Capability Type:** `tier1_stage` (Safe Reversible Staging)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`

### `remove_from_cart` — Remove Product from Cart
- **Description:** Remove a specified product from the shopping cart.
- **Capability Type:** `tier1_stage` (Safe Reversible Staging)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`

## 2. Requires Human Approval (Prior or During Operation)
- *(None configured)*

## 3. Forbidden for Any Agent to Use
- *(None configured)*

## 6. Builder Agent Implementation Rules
- Use `rocky-core` shared primitives (`AndroidDevice`, `ViewportMetrics`, `SelectorChain`, `LoginPlayer`, `MCPServer`).
- Zero hardcoded pixel coordinates; strip Android 16 launcher taskbar (`filter_non_system_nodes`).
- Keep MCP tool schemas flat (no recursive `$ref` / complex `oneOf`); return domain errors via `CallToolResult(is_error=True)`.
- Enforce all `Requires Human Approval` and `Forbidden` rules server-side against `~/.config/rocky/policies.yaml` (keyed by APK `com.lowes.android`).
- NEVER expose any feature listed in Section 3 (`Forbidden for Any Agent to Use`) as an MCP tool.
