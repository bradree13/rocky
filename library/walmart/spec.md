---
schema_version: '2.2'
apk_package: com.walmart.android
mcp_server_name: walmart
app_label: Walmart
login_playbook: login.md
created_at: '2026-12-24T17:17:51.768232+00:00'
---

# Walmart — MCP Server Implementation Specification

> **How to use this file:** Review or edit any section below in plain English. The Rocky Bridge builder agent reads this Markdown file directly to implement, validate, and test your MCP server in `rocky/library/walmart/`.

## App Overview & User Goals
- **Android APK Package:** `com.walmart.android`
- **MCP Server Name:** `walmart`
- **Login Playbook:** `login.md` (with `login.lock.json` fast-path)
- **App Description:** I want to be able to search for products to see if they are in stock, where they are located and what the current price is. I also want to be able to add items to my cart. I want to be able to manage my cart: list items, remove items. A core feature I would like is the ability to put a link from amazon or target and see how much a similar product from walmart would cost.
- **Requested Goals:** Search for a product based on a description and then return potential matches, search for a product based on a model number, retrieve a price for a product, for a given product determine how many are in stock, add the product to my cart for pickup, add a product to my cart for shipping, tell me what products are in my cart, change the count of the product in my cart, remove a product from my cart, tell me the total cost for my cart. Price compare a product based on a link from amazon.com or target.com.

## 1. Auto-Approved for Agent Control

### `search_products` — Search Products
- **Description:** Search Walmart by product description or model number to return matching items with current prices, stock availability, and store location.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Cart contains 0 items, order total is $0.00 0 $0.00 -> Search Walmart Opens barcode scanner
- **Grounded Screens:** `screen_00`, `screen_02`
- **Observed UI Anchors:** `search_view`, `search_api_view`

### `lookup_product_by_barcode` — Look Up Product by Barcode
- **Description:** Enter a barcode or UPC manually in the scanner to check a product's price, stock availability, and details.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> scan barcodes qr codes and more
- **Grounded Screens:** `screen_00`, `screen_03`
- **Observed UI Anchors:** `search_view_scanner_entry_point`, `global_scanner_manual_entry_barcode_button`

### `compare_product_price` — Compare Product Price
- **Description:** Compare a product from an Amazon or Target link against matching Walmart listings to find equivalent items, prices, and availability.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Cart contains 0 items, order total is $0.00 0 $0.00 -> Search Walmart Opens barcode scanner
- **Grounded Screens:** `screen_00`, `screen_02`
- **Observed UI Anchors:** `search_view`, `search_api_view`

### `get_store_and_fulfillment_info` — Get Store & Fulfillment Info
- **Description:** Read the currently selected Walmart store location and pickup or delivery fulfillment setting.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`, `screen_07`
- **Observed UI Anchors:** `global_intent_center_collapsed_view`, `global_intent_center_collapsed_chevron`

### `get_cart_summary` — Get Cart Summary
- **Description:** List all products currently in your Walmart cart along with item quantities and the total cart cost.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Cart contains 0 items, order total is $0.00 0 $0.00
- **Grounded Screens:** `screen_00`, `screen_01`
- **Observed UI Anchors:** `cart_summary_view`

### `add_to_cart_for_pickup` — Add to Cart for Pickup
- **Description:** Find a product and stage it in your Walmart cart for local store pickup without checking out.
- **Capability Type:** `tier1_stage` (Safe Reversible Staging)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`, `screen_02`
- **Observed UI Anchors:** `search_view`, `global_intent_center_collapsed_view`, `cart_summary_view`

### `add_to_cart_for_shipping` — Add to Cart for Shipping
- **Description:** Find a product and stage it in your Walmart cart for shipping without checking out.
- **Capability Type:** `tier1_stage` (Safe Reversible Staging)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home
- **Grounded Screens:** `screen_00`, `screen_02`
- **Observed UI Anchors:** `search_view`, `global_intent_center_collapsed_view`, `cart_summary_view`

### `update_cart_item_quantity` — Update Cart Item Quantity
- **Description:** Change the quantity of a product currently in your Walmart cart.
- **Capability Type:** `tier1_stage` (Safe Reversible Staging)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Cart contains 0 items, order total is $0.00 0 $0.00
- **Grounded Screens:** `screen_00`, `screen_01`
- **Observed UI Anchors:** `cart_summary_view`

### `remove_from_cart` — Remove from Cart
- **Description:** Remove a product from your Walmart cart.
- **Capability Type:** `tier1_stage` (Safe Reversible Staging)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Cart contains 0 items, order total is $0.00 0 $0.00
- **Grounded Screens:** `screen_00`, `screen_01`
- **Observed UI Anchors:** `cart_summary_view`

### `track_shipment` — Track Shipment
- **Description:** Check the delivery progress, carrier details, and estimated arrival date for an active Walmart shipment.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Shipping order On the way, Arrives by Wed, Dec 30, 8pm, Track
- **Grounded Screens:** `screen_05`, `screen_06`
- **Observed UI Anchors:** `order_details_cta`, `carrier_name`, `see_more_cta`

### `list_purchase_history` — List Purchase History
- **Description:** View your past and current Walmart orders from your account purchase history.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Account, New notification
- **Grounded Screens:** `screen_08`, `screen_09`
- **Observed UI Anchors:** `order_tracker_carousel_view_all_orders_button`

### `list_messages` — List Account Messages
- **Description:** Read unread notifications and messages in your Walmart account inbox.
- **Capability Type:** `tier1_read` (Safe Read)
- **Agent Permission:** `auto_approved` (approval_timing: `none`)
- **Navigation Path:** Home -> Account, New notification -> Messages (16 unread)
- **Grounded Screens:** `screen_09`, `screen_10`
- **Observed UI Anchors:** `account_inbox_settings_layout`, `notification_list_item`

## 2. Requires Human Approval (Prior or During Operation)
- *(None configured)*

## 3. Forbidden for Any Agent to Use
- *(None configured)*

## 6. Builder Agent Implementation Rules
- Use `rocky-core` shared primitives (`AndroidDevice`, `ViewportMetrics`, `SelectorChain`, `LoginPlayer`, `MCPServer`).
- Zero hardcoded pixel coordinates; strip Android 16 launcher taskbar (`filter_non_system_nodes`).
- Keep MCP tool schemas flat (no recursive `$ref` / complex `oneOf`); return domain errors via `CallToolResult(is_error=True)`.
- Enforce all `Requires Human Approval` and `Forbidden` rules server-side against `~/.config/rocky/policies.yaml` (keyed by APK `com.walmart.android`).
- NEVER expose any feature listed in Section 3 (`Forbidden for Any Agent to Use`) as an MCP tool.
