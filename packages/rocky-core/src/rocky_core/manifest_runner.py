"""Manifest-first runtime interpreter for pure-spec.yaml Rocky Bridge apps."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

from .device import AndroidDevice, UiNode
from .library_loader import BridgeSpec, DiscoveredBridge
from .mcp_app import RockyMcpApp
from .navigation import (
    DeviceLockedError,
    expand_disclosure_toggle,
    scroll_to_top,
    wait_for_screens,
    wait_settled,
)
from .pagination import scroll_and_collect
from .profiles import resolve_app_runtime
from .selectors import Locator, SelectorChain
from .viewport import ViewportMetrics, app_nodes, sort_visual


class ManifestStep(BaseModel):
    action: Literal["open_url", "tap", "expand_disclosure", "wait_screen", "scroll_to_top"]
    url: str | None = None
    selector: Locator | None = None
    labels: list[str] = Field(default_factory=list)
    target_screen: str | None = None


class ManifestToolSpec(BaseModel):
    name: str
    description: str = ""
    mode: Literal["read", "write"] = "read"
    archetype: str = "paginated_list"
    require_confirm: bool = True
    target_screen: str | None = None
    entry_steps: list[ManifestStep] = Field(default_factory=list)
    disclosure_toggles: list[str] = Field(default_factory=list)
    limit_default: int = 30
    max_scrolls: int = 5


class ManifestItem(BaseModel):
    title: str
    lines: list[str] = Field(default_factory=list)


class ManifestListResult(BaseModel):
    status: Literal["ok", "error"] = "ok"
    screen: str
    items: list[ManifestItem] = Field(default_factory=list)
    message: str = ""


def parse_generic_cards(nodes: Sequence[UiNode], *, package_name: str) -> list[ManifestItem]:
    """Extract viewport-safe visual cards or text groups without hardcoded pixel bounds."""
    anodes = app_nodes(nodes, package_name)
    vp = ViewportMetrics.from_nodes(anodes, package_name=package_name)
    content = [n for n in sort_visual(anodes) if vp.in_content_y(n, bottom_pad=4)]
    cards = [
        n
        for n in content
        if n.clickable and n.width >= vp.min_card_width and n.height >= 56
    ]
    items: list[ManifestItem] = []
    if cards:
        text_nodes = [n for n in content if n.label]
        for card in cards:
            cx1, cy1, cx2, cy2 = card.bounds
            lines = [
                tn.label
                for tn in text_nodes
                if tn.bounds[0] >= cx1 - 8
                and tn.bounds[1] >= cy1 - 8
                and tn.bounds[2] <= cx2 + 8
                and tn.bounds[3] <= cy2 + 8
                and tn.label
            ]
            dedup = list(dict.fromkeys(lines))
            if dedup:
                items.append(ManifestItem(title=dedup[0], lines=dedup[1:]))
        return items

    for tn in content:
        if tn.text.strip():
            items.append(ManifestItem(title=tn.text.strip()))
    return items


def build_manifest_detector(
    spec: BridgeSpec,
    screens_raw: dict[str, Any],
) -> Any:
    """Compile a screen detector from `spec.yaml` screen fingerprint selectors."""
    chains: dict[str, list[SelectorChain]] = {}
    for screen_id, cfg in screens_raw.items():
        sels = cfg.get("fingerprint_selectors") or cfg.get("selectors") or []
        chains[screen_id] = [
            SelectorChain(name=f"{screen_id}_{i}", candidates=[Locator.model_validate(s)])
            for i, s in enumerate(sels)
            if isinstance(s, dict)
        ]

    def detect_screen(nodes: Sequence[UiNode], current_package: str | None = None) -> str:
        if current_package and current_package != spec.package_name and not any(
            n.package == spec.package_name for n in nodes
        ):
            return "other_app"
        for screen_id, req_chains in chains.items():
            if req_chains and any(c.resolve(nodes, package=spec.package_name) is not None for c in req_chains):
                return screen_id
        return "unknown"

    return detect_screen


def create_manifest_server(
    bridge: DiscoveredBridge,
    raw_spec: dict[str, Any],
    *,
    mcp_instance: Any = None,
    tool_prefix: str = "",
    device: AndroidDevice | None = None,
) -> RockyMcpApp:
    """Instantiate a working RockyMcpApp purely from a declarative `spec.yaml`."""
    spec = bridge.spec
    runtime = resolve_app_runtime(
        app_slug=spec.slug,
        package_name=spec.package_name,
        preferred_otp_kind="email" if spec.otp_kind == "email" else ("sms" if spec.otp_kind == "sms" else "none"),
        env_prefix=spec.env_prefix,
    )
    device = device or AndroidDevice(
        package_name=spec.package_name,
        serial=runtime.device_serial,
        ui_timeout_seconds=runtime.ui_timeout_seconds,
    )
    detect_screen = build_manifest_detector(spec, raw_spec.get("screens") or {})
    app = RockyMcpApp(
        name=spec.mcp_server_name,
        instructions=spec.description or f"Rocky Bridge manifest server for {spec.display_name}.",
        device=device,
        detect_screen=detect_screen,
        mcp_instance=mcp_instance,
        tool_prefix=tool_prefix,
    )

    tool_specs = [ManifestToolSpec.model_validate(t) for t in (raw_spec.get("tool_specs") or [])]

    def _run_steps(steps: list[ManifestStep], toggles: list[str]) -> list[UiNode]:
        device.wake_screen()
        if device.is_locked():
            raise DeviceLockedError("Android tablet is locked. Unlock the screen and retry.")
        pkg, _ = device.current_app()
        if pkg != spec.package_name:
            if spec.entry_intent_url:
                device.open_url(spec.entry_intent_url, spec.package_name, wait=2.5)
            else:
                device.launch_app(spec.package_name, stop_first=False, wait=2.0)
        nodes = wait_settled(device, package_name=spec.package_name, timeout=10.0)
        for step in steps:
            if step.action == "open_url" and step.url:
                device.open_url(step.url, spec.package_name, wait=2.5)
                nodes = wait_settled(device, package_name=spec.package_name, timeout=10.0)
            elif step.action == "tap" and step.selector is not None:
                node = step.selector.match(nodes, package=spec.package_name)
                if node is not None:
                    device.tap_node(node, pause=1.2)
                    nodes = wait_settled(device, package_name=spec.package_name, timeout=10.0)
            elif step.action == "expand_disclosure" and step.labels:
                _, nodes = expand_disclosure_toggle(device, nodes, step.labels, package_name=spec.package_name)
            elif step.action == "wait_screen" and step.target_screen:
                _, nodes = wait_for_screens(
                    device,
                    detect_screen=detect_screen,
                    targets={step.target_screen},
                    timeout=12.0,
                )
            elif step.action == "scroll_to_top":
                nodes = scroll_to_top(device, package_name=spec.package_name)
        for tog in toggles:
            _, nodes = expand_disclosure_toggle(device, nodes, (tog,), package_name=spec.package_name)
        return nodes

    for ts in tool_specs:
        if ts.mode == "read":
            def _make_read(tool_cfg: ManifestToolSpec) -> None:
                @app.read_tool(name=app._prefixed(tool_cfg.name))
                def _read_handler(limit: int = tool_cfg.limit_default) -> ManifestListResult:
                    nodes = _run_steps(tool_cfg.entry_steps, tool_cfg.disclosure_toggles)
                    items = scroll_and_collect(
                        device,
                        initial_nodes=nodes,
                        parse_page=lambda ns: parse_generic_cards(ns, package_name=spec.package_name),
                        key_fn=lambda item: f"{item.title}|{'|'.join(item.lines[:2])}",
                        package_name=spec.package_name,
                        limit=limit,
                        max_scrolls=tool_cfg.max_scrolls,
                        prefer_webview=spec.requires_webview_nudge,
                    )
                    pkg_now, _ = device.current_app()
                    return ManifestListResult(
                        status="ok",
                        screen=detect_screen(nodes, pkg_now),
                        items=items,
                        message=f"Retrieved {len(items)} item(s) via {tool_cfg.name}.",
                    )

                _read_handler.__doc__ = tool_cfg.description or f"Read workflow for {tool_cfg.name}."

            _make_read(ts)
        else:
            def _make_write(tool_cfg: ManifestToolSpec) -> None:
                @app.write_tool(name=app._prefixed(tool_cfg.name), require_confirm=tool_cfg.require_confirm)
                def _write_handler(payload: str = "", confirm: bool = False) -> dict[str, Any]:
                    del confirm
                    nodes = _run_steps(tool_cfg.entry_steps, tool_cfg.disclosure_toggles)
                    pkg_now, _ = device.current_app()
                    return {
                        "status": "executed",
                        "tool": tool_cfg.name,
                        "screen": detect_screen(nodes, pkg_now),
                        "payload": payload,
                    }

                _write_handler.__doc__ = (
                    tool_cfg.description
                    or f"Write workflow for {tool_cfg.name} (requires confirm=True)."
                )

            _make_write(ts)

    return app
