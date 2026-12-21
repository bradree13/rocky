"""RockyMcpApp: MCPServer server wrapper enforcing Gotabot MCP schema & transport hygiene.

Enforces:
- Zero stdout log pollution (all logging routed exclusively to stderr)
- Simple flat tool JSON schemas (rejects recursive $ref and deeply nested oneOf/anyOf)
- Domain failures returned via CallToolResult(is_error=True) with actionable recovery hints
- Server-side DeviceLock acquisition, hard per-tool timeouts, and write-tool confirmation gates
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import json
import logging
import sys
from collections.abc import Callable
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - mcp v1 fallback
    from mcp.server.fastmcp import MCPServer as MCPServer
from mcp.types import CallToolResult, TextContent

from .approval import (
    ApprovalEngine,
    ApprovalError,
    compute_screen_digest,
    extract_order_total_usd,
)
from .device import AndroidDevice, DeviceError, UiNode
from .lock import DeviceLock, DeviceLockTimeoutError
from .models import ActionableError, DeviceStatus
from .navigation import DeviceLockedError, SessionRequiredError
from .selectors import extract_visible_items

logger = logging.getLogger("rocky.mcp_app")


def configure_stderr_logging(level: int = logging.INFO) -> None:
    """Route all Python logging exclusively to stderr so MCP stdio stdout stays 100% clean."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    root.addHandler(stderr_handler)
    root.setLevel(level)


def error_tool_result(
    *,
    error_code: str,
    message: str,
    recovery_hint: str,
    detected_screen: str | None = None,
) -> CallToolResult:
    """Construct a compliant MCP CallToolResult(is_error=True) with actionable recovery details."""
    err = ActionableError(
        error_code=error_code,
        message=message,
        recovery_hint=recovery_hint,
        detected_screen=detected_screen,
    )
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(err.model_dump(exclude_none=True)))],
        is_error=True,
    )


def validate_flat_tool_schema(schema: dict[str, Any], *, tool_name: str = "<tool>") -> list[str]:
    """Verify an MCP tool input JSON schema stays simple (no recursive $ref or complex oneOf/anyOf)."""
    violations: list[str] = []

    def _walk(node: Any, path: str, seen_refs: set[str]) -> None:
        if not isinstance(node, dict):
            return
        if "$ref" in node:
            ref = str(node["$ref"])
            if ref in seen_refs:
                violations.append(f"{tool_name}:{path} contains recursive $ref ({ref})")
                return
            next_refs = seen_refs | {ref}
            defs = schema.get("$defs") or schema.get("definitions") or {}
            ref_key = ref.rsplit("/", 1)[-1]
            if ref_key in defs:
                _walk(defs[ref_key], f"{path}->{ref_key}", next_refs)
            return

        for combinator in ("oneOf", "anyOf"):
            if combinator in node and isinstance(node[combinator], list):
                branches = node[combinator]
                # Allow simple Optional[T] represented as [{"type": "..."}, {"type": "null"}]
                non_null = [b for b in branches if not (isinstance(b, dict) and b.get("type") == "null")]
                if len(non_null) > 1:
                    violations.append(
                        f"{tool_name}:{path} uses complex {combinator} with {len(non_null)} non-null branches"
                    )
                for idx, branch in enumerate(branches):
                    _walk(branch, f"{path}.{combinator}[{idx}]", seen_refs)

        props = node.get("properties")
        if isinstance(props, dict):
            for k, v in props.items():
                _walk(v, f"{path}.{k}", seen_refs)
        if isinstance(node.get("items"), dict):
            _walk(node["items"], f"{path}[]", seen_refs)

    _walk(schema, "$", set())
    return violations


class RockyMcpApp:
    """Standardized MCP server wrapper shared by every bridge in rocky/library/."""

    def __init__(
        self,
        *,
        name: str,
        instructions: str,
        device: AndroidDevice,
        detect_screen: Callable[[list[UiNode], str | None], str],
        extract_signed_in_user: Callable[[list[UiNode]], str | None] | None = None,
        default_timeout_seconds: float = 90.0,
        lock_timeout_seconds: float = 60.0,
        register_base_tools: bool = True,
        mcp_instance: MCPServer | None = None,
        tool_prefix: str = "",
    ) -> None:
        configure_stderr_logging()
        self.name = name
        self.device = device
        self.detect_screen = detect_screen
        self.extract_signed_in_user = extract_signed_in_user
        self.default_timeout_seconds = default_timeout_seconds
        self.lock_timeout_seconds = lock_timeout_seconds
        self.tool_prefix = tool_prefix
        self.mcp = mcp_instance or MCPServer(name=name, instructions=instructions)

        self.approval_engine: ApprovalEngine | None = None

        if register_base_tools:
            self._register_base_tools()

    def register_approval_tools(self, approval_engine: ApprovalEngine) -> None:
        """Attach a server-side Tier 2 ApprovalEngine and expose approve/cancel/list MCP tools."""
        self.approval_engine = approval_engine

        @self.write_tool(name=self._prefixed("approve_pending_action"), require_confirm=False)
        def approve_pending_action(approval_id: str) -> dict[str, Any]:
            """Commit a previously staged Tier 2 action after explicit human confirmation."""
            nodes = self.device.dump_nodes()
            digest = compute_screen_digest(nodes, self.device.package_name)
            total = extract_order_total_usd(nodes, self.device.package_name)
            return approval_engine.approve_and_commit(
                approval_id,
                current_screen_digest=digest,
                current_order_total_usd=total,
                require_screen_match=True,
            )

        @self.read_tool(name=self._prefixed("cancel_pending_action"), acquire_lock=False)
        def cancel_pending_action(approval_id: str) -> dict[str, Any]:
            """Cancel a staged Tier 2 action so its approval token can never be committed."""
            return approval_engine.cancel_pending(approval_id)

        @self.read_tool(name=self._prefixed("list_pending_approvals"), acquire_lock=False)
        def list_pending_approvals() -> dict[str, Any]:
            """List active, unexpired Tier 2 actions awaiting human approval."""
            pending = approval_engine.list_pending()
            return {"count": len(pending), "pending": pending}

    def _prefixed(self, tool_name: str) -> str:
        return f"{self.tool_prefix}{tool_name}" if self.tool_prefix else tool_name

    def _device_lock(self) -> DeviceLock:
        serial = self.device.serial or "default"
        try:
            serial = self.device.resolved_serial()
        except Exception:
            pass
        return DeviceLock(serial)

    def _register_base_tools(self) -> None:
        @self.read_tool(name=self._prefixed("get_device_status"))
        def get_device_status() -> DeviceStatus:
            """Check connected Android device status, resolution, clock format, and detected screen."""
            pkg, _ = self.device.current_app()
            nodes = self.device.dump_nodes()
            screen = self.detect_screen(nodes, pkg)
            signed_in = self.extract_signed_in_user(nodes) if self.extract_signed_in_user else None
            owner = self._device_lock().current_owner()
            return self.device.get_status(
                detected_screen=screen,
                signed_in_user=signed_in,
                active_lease_owner=owner,
            )

        @self.read_tool(name=self._prefixed("inspect_current_screen"))
        def inspect_current_screen(limit: int = 60) -> dict[str, Any]:
            """Inspect the active Android screen accessibility summary (excluding tablet taskbar)."""
            pkg, act = self.device.current_app()
            nodes = self.device.dump_nodes()
            screen = self.detect_screen(nodes, pkg)
            return {
                "current_package": pkg,
                "current_activity": act,
                "detected_screen": screen,
                "signed_in_user": (
                    self.extract_signed_in_user(nodes) if self.extract_signed_in_user else None
                ),
                "visible_items": extract_visible_items(
                    nodes,
                    package=self.device.package_name,
                    limit=limit,
                ),
            }

    def read_tool(
        self,
        *,
        name: str | None = None,
        timeout_seconds: float | None = None,
        acquire_lock: bool = True,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Register a read-only workflow tool guarded by DeviceLock, hard timeout, and error recovery."""
        return self._wrap_tool(
            name=name,
            timeout_seconds=timeout_seconds,
            acquire_lock=acquire_lock,
            require_confirm=False,
        )

    def write_tool(
        self,
        *,
        name: str | None = None,
        timeout_seconds: float | None = None,
        acquire_lock: bool = True,
        require_confirm: bool = True,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Register a mutating tool with mandatory server-side confirm=True enforcement."""
        return self._wrap_tool(
            name=name,
            timeout_seconds=timeout_seconds,
            acquire_lock=acquire_lock,
            require_confirm=require_confirm,
        )

    def _wrap_tool(
        self,
        *,
        name: str | None,
        timeout_seconds: float | None,
        acquire_lock: bool,
        require_confirm: bool,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        deadline = timeout_seconds or self.default_timeout_seconds

        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            tool_name = name or self._prefixed(fn.__name__)
            is_coro = inspect.iscoroutinefunction(fn)

            @functools.wraps(fn)
            async def wrapper(*args: Any, **kwargs: Any) -> Any:
                if require_confirm and not bool(kwargs.get("confirm", False)):
                    return error_tool_result(
                        error_code="CONFIRMATION_REQUIRED",
                        message=(
                            f"Tool '{tool_name}' performs a mutating action and requires explicit "
                            "server-side confirmation."
                        ),
                        recovery_hint=(
                            f"Review the intended action parameters and re-call '{tool_name}' "
                            "with confirm=True to execute."
                        ),
                    )

                async def _exec() -> Any:
                    if acquire_lock:
                        lock = self._device_lock()
                        with lock.acquire(owner=self.name, timeout=self.lock_timeout_seconds):
                            if is_coro:
                                return await fn(*args, **kwargs)
                            return await asyncio.to_thread(fn, *args, **kwargs)
                    if is_coro:
                        return await fn(*args, **kwargs)
                    return await asyncio.to_thread(fn, *args, **kwargs)

                try:
                    return await asyncio.wait_for(_exec(), timeout=deadline)
                except TimeoutError:
                    return error_tool_result(
                        error_code="TOOL_TIMEOUT",
                        message=f"Tool '{tool_name}' timed out after {deadline:.0f}s.",
                        recovery_hint="Check tablet connectivity via get_device_status() and retry.",
                    )
                except DeviceLockTimeoutError as exc:
                    return error_tool_result(
                        error_code="DEVICE_BUSY",
                        message=str(exc),
                        recovery_hint="Another Rocky Bridge tool is using this tablet; retry shortly.",
                    )
                except DeviceLockedError as exc:
                    return error_tool_result(
                        error_code="DEVICE_LOCKED",
                        message=str(exc),
                        recovery_hint="Unlock the connected Android tablet screen and retry.",
                    )
                except SessionRequiredError as exc:
                    return error_tool_result(
                        error_code="SESSION_EXPIRED",
                        message=str(exc),
                        recovery_hint="Call login() to re-authenticate before retrying this tool.",
                    )
                except ApprovalError as exc:
                    return error_tool_result(
                        error_code=exc.error_code,
                        message=str(exc),
                        recovery_hint=exc.recovery_hint,
                    )
                except DeviceError as exc:
                    return error_tool_result(
                        error_code="DEVICE_ERROR",
                        message=str(exc),
                        recovery_hint="Verify USB/ADB connection (`adb devices`) and retry.",
                    )

            self.mcp.tool(name=tool_name)(wrapper)
            return wrapper

        return decorator

    def run_stdio(self) -> None:
        self.mcp.run(transport="stdio")
