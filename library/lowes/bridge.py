"""Rocky Bridge MCP Server for Lowes (`com.lowes.android`).

Generated from `mcp_spec.md` (Phase A: Tier 1 Safe Autonomous + server-side policy guard).
Run over stdio via: `uv run rocky serve lowes`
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
    get_store_overview,
    search_products,
    get_product_details,
    add_to_cart_for_pickup,
    add_to_cart_for_shipping,
    get_cart_summary,
    update_cart_item_quantity,
    remove_from_cart,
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
    """Create the standardized RockyMcpApp server for Lowes."""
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
        """Ensure Lowes is signed in using the locked fast-path playbook (0 tokens)."""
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

    @app.read_tool(name=app._prefixed("get_store_overview"))
    def tool_get_store_overview(limit: int = 25, max_scrolls: int = 2) -> Any:
        """Retrieve the currently selected local Lowe's store and featured shopping departments from the Home screen."""
        denied = _enforce_policy("get_store_overview")
        if denied is not None:
            return denied
        return get_store_overview(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed("search_products"), timeout_seconds=120.0)
    def tool_search_products(
        query: str,
        limit: int = 15,
        max_scrolls: int = 2,
        include_item_numbers: bool = True,
        detail_limit: int = 5,
    ) -> Any:
        """Search for Lowe's products by description, item number, or model number and return matches with item_number, model_number, price, stock availability, and aisle/bay location."""
        denied = _enforce_policy("search_products")
        if denied is not None:
            return denied
        if not (query or "").strip():
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="query must be a non-empty product description, item number, or model number.",
                recovery_hint="Pass a search term such as query='15 Amp outlet' or an item/model number.",
            )
        if detail_limit < 0:
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="detail_limit must be >= 0.",
                recovery_hint="Use detail_limit=5 (default) or set include_item_numbers=False for faster results without item/model numbers.",
            )
        res = search_products(
            dev,
            query=query,
            limit=limit,
            max_scrolls=max_scrolls,
            include_item_numbers=include_item_numbers,
            detail_limit=detail_limit,
        )
        if not res.get("ok"):
            return error_tool_result(
                error_code="SEARCH_FAILED",
                message=str(res.get("error") or "Product search failed."),
                recovery_hint="Verify the Lowe's app is open and retry search_products.",
                detected_screen=res.get("detected_screen"),
            )
        return res

    @app.read_tool(name=app._prefixed("get_product_details"))
    def tool_get_product_details(
        query: str = "",
        index: int = 0,
        limit: int = 25,
        max_scrolls: int = 2,
    ) -> Any:
        """Retrieve price, available in-stock count, item/model numbers, and aisle/bay location for a product. Pass query (description, item #, or model #) to search and open the matching result (0-based index, default 0), or omit query to inspect the currently open product."""
        denied = _enforce_policy("get_product_details")
        if denied is not None:
            return denied
        if index < 0:
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="index must be >= 0.",
                recovery_hint="Use index=0 for the top matching search result.",
            )
        res = get_product_details(
            dev,
            query=query,
            index=index,
            limit=limit,
            max_scrolls=max_scrolls,
        )
        if not res.get("ok"):
            return error_tool_result(
                error_code="NOT_FOUND",
                message=str(res.get("error") or "Product details could not be loaded."),
                recovery_hint="Pass a query (e.g., query='15 Amp outlet' or item number) to search and open a product.",
                detected_screen=res.get("detected_screen"),
            )
        return res

    @app.read_tool(name=app._prefixed("add_to_cart_for_pickup"))
    def tool_add_to_cart_for_pickup(
        item_number: str = "",
        query: str = "",
        quantity: int = 1,
        index: int = 0,
    ) -> Any:
        """Add a product to the shopping cart with store pickup fulfillment. Pass item_number (preferred, e.g. '72604') or query (description/model #), plus quantity (default 1)."""
        denied = _enforce_policy("add_to_cart_for_pickup")
        if denied is not None:
            return denied
        if quantity < 1:
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="quantity must be >= 1.",
                recovery_hint="Pass a positive integer quantity, e.g. quantity=4.",
            )
        if index < 0:
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="index must be >= 0.",
                recovery_hint="Use index=0 for the top matching product.",
            )
        res = add_to_cart_for_pickup(
            dev,
            item_number=item_number,
            query=query,
            quantity=quantity,
            index=index,
        )
        if not res.get("ok"):
            return error_tool_result(
                error_code="ADD_TO_CART_FAILED",
                message=str(res.get("error") or "Could not add product to cart for pickup."),
                recovery_hint="Pass a valid item_number (from search_products) or query and retry.",
                detected_screen=res.get("detected_screen"),
            )
        return res

    @app.read_tool(name=app._prefixed("add_to_cart_for_shipping"))
    def tool_add_to_cart_for_shipping(
        item_number: str = "",
        query: str = "",
        quantity: int = 1,
        index: int = 0,
    ) -> Any:
        """Add a product to the shopping cart with shipping delivery fulfillment. Pass item_number (preferred, e.g. '72604') or query (description/model #), plus quantity (default 1)."""
        denied = _enforce_policy("add_to_cart_for_shipping")
        if denied is not None:
            return denied
        if quantity < 1:
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="quantity must be >= 1.",
                recovery_hint="Pass a positive integer quantity, e.g. quantity=4.",
            )
        if index < 0:
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="index must be >= 0.",
                recovery_hint="Use index=0 for the top matching product.",
            )
        res = add_to_cart_for_shipping(
            dev,
            item_number=item_number,
            query=query,
            quantity=quantity,
            index=index,
        )
        if not res.get("ok"):
            return error_tool_result(
                error_code="ADD_TO_CART_FAILED",
                message=str(res.get("error") or "Could not add product to cart for shipping."),
                recovery_hint="Pass a valid item_number (from search_products) or query and retry.",
                detected_screen=res.get("detected_screen"),
            )
        return res

    @app.read_tool(name=app._prefixed("get_cart_summary"))
    def tool_get_cart_summary(limit: int = 25, max_scrolls: int = 2) -> Any:
        """List all products currently in the shopping cart along with their quantities and the total cart cost."""
        denied = _enforce_policy("get_cart_summary")
        if denied is not None:
            return denied
        return get_cart_summary(dev, limit=limit, max_scrolls=max_scrolls)

    @app.read_tool(name=app._prefixed("update_cart_item_quantity"))
    def tool_update_cart_item_quantity(query: str = "", value: str = "", limit: int = 20) -> Any:
        """Change the quantity count of an existing product in the shopping cart."""
        denied = _enforce_policy("update_cart_item_quantity")
        if denied is not None:
            return denied
        return update_cart_item_quantity(dev, query=query, value=value, limit=limit)

    @app.read_tool(name=app._prefixed("remove_from_cart"))
    def tool_remove_from_cart(query: str = "", value: str = "", limit: int = 20) -> Any:
        """Remove a specified product from the shopping cart."""
        denied = _enforce_policy("remove_from_cart")
        if denied is not None:
            return denied
        return remove_from_cart(dev, query=query, value=value, limit=limit)

    return app


def main() -> None:
    create_bridge_app().run_stdio()


if __name__ == "__main__":
    main()
