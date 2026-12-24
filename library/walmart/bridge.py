"""Rocky Bridge MCP Server for Walmart (`com.walmart.android`).

Generated from `mcp_spec.md` (Phase A: Tier 1 Safe Autonomous + server-side policy guard).
Run over stdio via: `uv run rocky serve walmart`
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rocky_core.antigravity import replay_playbook_hybrid

from rocky_core.device import AndroidDevice
from rocky_core.mcp_app import RockyMcpApp, error_tool_result
from rocky_core.policies import DEFAULT_POLICIES_PATH, RockyPoliciesConfig
from rocky_core.profiles import RockyUserConfig, resolve_app_runtime

from .flows.tier1_safe import (
    search_products,
    lookup_product_by_barcode,
    compare_product_price,
    get_store_and_fulfillment_info,
    get_cart_summary,
    add_to_cart_for_pickup,
    add_to_cart_for_shipping,
    update_cart_item_quantity,
    remove_from_cart,
    track_shipment,
    list_purchase_history,
    list_messages,
)
from .selectors import APP_LABEL, FORBIDDEN_FEATURES, MCP_NAME, PACKAGE_NAME, detect_screen

BRIDGE_DIR = Path(__file__).resolve().parent


def create_bridge_app(
    *,
    device: AndroidDevice | None = None,
    serial: str | None = None,
    policies_path: Path | None = None,
    ledger_path: Path | None = None,
    tool_prefix: str = "",
) -> RockyMcpApp:
    """Create the standardized RockyMcpApp server for Walmart."""
    cfg = RockyUserConfig.load()
    runtime = resolve_app_runtime(app_slug=MCP_NAME, package_name=PACKAGE_NAME, user_config=cfg)
    dev = device or AndroidDevice(package_name=PACKAGE_NAME, serial=serial or runtime.device_serial)
    pol_path = policies_path or DEFAULT_POLICIES_PATH

    app = RockyMcpApp(
        name=MCP_NAME,
        instructions=(
            f"Rocky Bridge MCP server for {APP_LABEL} ({PACKAGE_NAME}). "
            "Enforces server-side permissions from ~/.config/rocky/policies.yaml."
        ),
        device=dev,
        detect_screen=detect_screen,
        tool_prefix=tool_prefix,
    )
    del ledger_path

    def _enforce_policy(feature_id: str) -> Any | None:
        if feature_id in FORBIDDEN_FEATURES:
            return error_tool_result(
                error_code="FORBIDDEN_BY_POLICY",
                message=f"Feature '{feature_id}' is forbidden for any agent to use.",
                recovery_hint="This action cannot be invoked by AI agents.",
            )
        pols = RockyPoliciesConfig.load(pol_path)
        if pols.is_forbidden(package_name=PACKAGE_NAME, feature_id=feature_id, mcp_name=MCP_NAME):
            return error_tool_result(
                error_code="FORBIDDEN_BY_POLICY",
                message=f"Feature '{feature_id}' is marked forbidden in ~/.config/rocky/policies.yaml.",
                recovery_hint="Update policy via `rocky review` if you wish to permit this feature.",
            )
        return None

    @app.read_tool(name=app._prefixed("login"), acquire_lock=False)
    def tool_login(fast_only: bool = True) -> dict[str, Any]:
        """Ensure Walmart is signed in using the locked fast-path playbook (0 tokens)."""
        login_md = BRIDGE_DIR / "login.md"
        login_lock = BRIDGE_DIR / "login.lock.json"
        target_file = login_md if login_md.is_file() else login_lock
        if not target_file.is_file():
            return {"ok": True, "status": "no_login_playbook", "message": "No login playbook required."}
        res = replay_playbook_hybrid(
            target_file,
            target_serial=dev.resolved_serial(),
            mode="fast" if fast_only else "auto",
        )
        return {
            "ok": res.ok,
            "mode_used": res.mode_used,
            "message": res.message,
            "steps_executed": res.steps_executed,
        }

    @app.read_tool(name=app._prefixed('search_products'))
    def tool_search_products(query: str = "", limit: int = 15, max_scrolls: int = 2) -> Any:
        """Search Walmart by product description or model number to return matching items with current prices, stock availability, and store location."""
        denied = _enforce_policy('search_products')
        if denied is not None:
            return denied
        if not (query or "").strip():
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="query must be a non-empty search string.",
                recovery_hint="Pass a search term via query='...'.",
            )
        res = search_products(dev, query=query, limit=limit, max_scrolls=max_scrolls)
        if not res.get("ok"):
            return error_tool_result(
                error_code="SEARCH_FAILED",
                message=str(res.get("error") or "Search failed."),
                recovery_hint="Verify the app is open and retry with a valid query.",
                detected_screen=res.get("detected_screen"),
            )
        return res

    @app.read_tool(name=app._prefixed('lookup_product_by_barcode'))
    def tool_lookup_product_by_barcode(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Enter a barcode or UPC manually in the scanner to check a product's price, stock availability, and details."""
        denied = _enforce_policy('lookup_product_by_barcode')
        if denied is not None:
            return denied
        return lookup_product_by_barcode(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('compare_product_price'))
    def tool_compare_product_price(query: str = "", limit: int = 15, max_scrolls: int = 2) -> Any:
        """Compare a product from an Amazon or Target link against matching Walmart listings to find equivalent items, prices, and availability."""
        denied = _enforce_policy('compare_product_price')
        if denied is not None:
            return denied
        return compare_product_price(dev, query=query, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_store_and_fulfillment_info'))
    def tool_get_store_and_fulfillment_info(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Read the currently selected Walmart store location and pickup or delivery fulfillment setting."""
        denied = _enforce_policy('get_store_and_fulfillment_info')
        if denied is not None:
            return denied
        return get_store_and_fulfillment_info(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('get_cart_summary'))
    def tool_get_cart_summary(limit: int = 25, max_scrolls: int = 2) -> Any:
        """List all products currently in your Walmart cart along with item quantities and the total cart cost."""
        denied = _enforce_policy('get_cart_summary')
        if denied is not None:
            return denied
        return get_cart_summary(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('add_to_cart_for_pickup'))
    def tool_add_to_cart_for_pickup(item_number: str = "", query: str = "", quantity: int = 1, index: int = 0) -> Any:
        """Find a product and stage it in your Walmart cart for local store pickup without checking out."""
        denied = _enforce_policy('add_to_cart_for_pickup')
        if denied is not None:
            return denied
        if quantity < 1:
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="quantity must be >= 1.",
                recovery_hint="Pass a positive integer quantity.",
            )
        if index < 0:
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="index must be >= 0.",
                recovery_hint="Use index=0 for the top match.",
            )
        res = add_to_cart_for_pickup(dev, item_number=item_number, query=query, quantity=quantity, index=index)
        if not res.get("ok"):
            return error_tool_result(
                error_code="ADD_TO_CART_FAILED",
                message=str(res.get("error") or "Could not add item to cart for pickup."),
                recovery_hint="Verify the product query/index and store pickup availability.",
                detected_screen=res.get("detected_screen"),
            )
        return res

    @app.read_tool(name=app._prefixed('add_to_cart_for_shipping'))
    def tool_add_to_cart_for_shipping(item_number: str = "", query: str = "", quantity: int = 1, index: int = 0) -> Any:
        """Find a product and stage it in your Walmart cart for shipping without checking out."""
        denied = _enforce_policy('add_to_cart_for_shipping')
        if denied is not None:
            return denied
        if quantity < 1:
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="quantity must be >= 1.",
                recovery_hint="Pass a positive integer quantity.",
            )
        if index < 0:
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="index must be >= 0.",
                recovery_hint="Use index=0 for the top match.",
            )
        res = add_to_cart_for_shipping(dev, item_number=item_number, query=query, quantity=quantity, index=index)
        if not res.get("ok"):
            return error_tool_result(
                error_code="ADD_TO_CART_FAILED",
                message=str(res.get("error") or "Could not add item to cart for shipping."),
                recovery_hint="Verify the product query/index and shipping availability.",
                detected_screen=res.get("detected_screen"),
            )
        return res

    @app.read_tool(name=app._prefixed('update_cart_item_quantity'))
    def tool_update_cart_item_quantity(query: str = "", value: str = "", limit: int = 20) -> Any:
        """Change the quantity of a product currently in your Walmart cart."""
        denied = _enforce_policy('update_cart_item_quantity')
        if denied is not None:
            return denied
        return update_cart_item_quantity(dev, query=query, value=value, limit=limit)

    @app.read_tool(name=app._prefixed('remove_from_cart'))
    def tool_remove_from_cart(query: str = "", value: str = "", limit: int = 20) -> Any:
        """Remove a product from your Walmart cart."""
        denied = _enforce_policy('remove_from_cart')
        if denied is not None:
            return denied
        return remove_from_cart(dev, query=query, value=value, limit=limit)

    @app.read_tool(name=app._prefixed('track_shipment'))
    def tool_track_shipment(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Check the delivery progress, carrier details, and estimated arrival date for an active Walmart shipment."""
        denied = _enforce_policy('track_shipment')
        if denied is not None:
            return denied
        return track_shipment(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('list_purchase_history'))
    def tool_list_purchase_history(limit: int = 25, max_scrolls: int = 2) -> Any:
        """View your past and current Walmart orders from your account purchase history."""
        denied = _enforce_policy('list_purchase_history')
        if denied is not None:
            return denied
        return list_purchase_history(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed('list_messages'))
    def tool_list_messages(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Read unread notifications and messages in your Walmart account inbox."""
        denied = _enforce_policy('list_messages')
        if denied is not None:
            return denied
        return list_messages(dev, limit=limit, max_scrolls=max_scrolls)

    return app


def main() -> None:
    create_bridge_app().run_stdio()


if __name__ == "__main__":
    main()
