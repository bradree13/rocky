"""Phase 3 tests: end-to-end forging pipeline, manifest-only bridge, AST validator, and bounded self-repair."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from rocky_builder.auth_interview import AuthCaptureSpec
from rocky_builder.codegen import StaticBridgeValidator, generate_bridge
from rocky_builder.explorer import ExplorerConfig, LocalPhiRedactor, SafeAppExplorer
from rocky_builder.planner import propose_features, select_features_interactive
from rocky_builder.profiler import profile_foreground_app
from rocky_builder.registry import register_bridge_in_mcp_config
from rocky_builder.verifier import generate_golden_tests, repair_bridge, run_offline_pytest
from rocky_core.device import UiNode, parse_hierarchy
from rocky_core.gateway import build_single_bridge_server
from rocky_core.mcp_app import validate_flat_tool_schema

PKG = "com.example.solarapp"


def _xml_doc(body: str) -> str:
    return f'<hierarchy rotation="0">{body}</hierarchy>'


def _xnode(
    *,
    pkg: str = PKG,
    cls: str = "android.widget.TextView",
    rid: str = "",
    text: str = "",
    desc: str = "",
    clickable: bool = False,
    selected: bool = False,
    bounds: str = "[20,120][780,180]",
) -> str:
    full_rid = f"{pkg}:id/{rid}" if rid and ":" not in rid else rid
    return (
        f'<node package="{pkg}" class="{cls}" resource-id="{full_rid}" '
        f'text="{text}" content-desc="{desc}" hint="" '
        f'clickable="{"true" if clickable else "false"}" '
        f'focusable="{"true" if clickable else "false"}" focused="false" enabled="true" '
        f'selected="{"true" if selected else "false"}" password="false" scrollable="false" '
        f'bounds="{bounds}" />'
    )


class _FakeNetNewAppDevice:
    """Simulates a brand-new Android app running on an 800x1280 Android 16 tablet."""

    def __init__(self, *, mutated_ids: bool = False) -> None:
        self.package_name = PKG
        self.serial = "BTAB_800"
        self.state = "home"
        self.mutated_ids = mutated_ids

        taskbar = _xnode(pkg="com.android.launcher3", text="Chrome", clickable=True, bounds="[40,1210][120,1280]")
        home_rid = "v2-tab-home" if mutated_ids else "tab-home"
        orders_rid = "v2-tab-orders" if mutated_ids else "tab-orders"
        header_rid = "v2-home-header" if mutated_ids else "home-header"

        tabs_home = (
            _xnode(rid=home_rid, text="Home", clickable=True, selected=True, bounds="[0,1120][380,1200]")
            + _xnode(rid=orders_rid, text="Orders", clickable=True, bounds="[400,1120][800,1200]")
        )
        tabs_orders = (
            _xnode(rid=home_rid, text="Home", clickable=True, bounds="[0,1120][380,1200]")
            + _xnode(rid=orders_rid, text="Orders", clickable=True, selected=True, bounds="[400,1120][800,1200]")
        )

        self.screens: dict[str, str] = {
            "home": _xml_doc(
                taskbar
                + _xnode(rid=header_rid, text="Medications", bounds="[20,40][360,90]")
                + _xnode(rid="v2-med-card-1" if mutated_ids else "med-card-1", text="Atorvastatin 40 MG", clickable=True, bounds="[20,160][780,260]")
                + _xnode(rid="v2-refill-btn" if mutated_ids else "refill-btn", text="Request Refill", clickable=True, bounds="[20,300][780,380]")
                + tabs_home
            ),
            "orders": _xml_doc(
                taskbar
                + _xnode(rid="orders-header", text="Orders", bounds="[20,40][360,90]")
                + _xnode(rid="order-card-1", text="Order Shipped 12/19/2026", clickable=True, bounds="[20,160][780,260]")
                + tabs_orders
            ),
        }

    def resolved_serial(self) -> str:
        return self.serial

    def get_prop(self, prop: str) -> str:
        return {"ro.product.model": "B-Tab", "ro.build.version.release": "16"}.get(prop, "unknown")

    def screen_size(self) -> tuple[int, int]:
        return (800, 1280)

    def clock_format(self) -> str:
        return "24h"

    def is_screen_on(self) -> bool:
        return True

    def is_locked(self) -> bool:
        return False

    def wake_screen(self) -> None:
        return None

    def current_app(self) -> tuple[str | None, str | None]:
        return PKG, ".MainActivity"

    def shell(self, cmd: str) -> str:
        if cmd.startswith("dumpsys package"):
            return "versionCode=10\nversionName=1.2.0\napplication-label:'Solar Rx'"
        return ""

    def dump_xml(self) -> str:
        return self.screens[self.state]

    def dump_nodes(self) -> list[UiNode]:
        return parse_hierarchy(self.dump_xml())

    def dismiss_autofill_dialog(self) -> bool:
        return False

    def nudge_webview(self) -> None:
        return None

    def launch_app(self, package_name: str | None = None, *, stop_first: bool = False, wait: float = 0.0) -> None:
        del package_name, stop_first, wait
        self.state = "home"

    def open_url(self, url: str, package_name: str | None = None, *, wait: float = 0.0) -> None:
        del url, package_name, wait
        self.state = "home"

    def tap_node(self, node: UiNode, pause: float = 0.0) -> None:
        del pause
        if "orders" in node.short_id:
            self.state = "orders"
        elif "home" in node.short_id:
            self.state = "home"

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: float = 0.35) -> None:
        del x1, y1, x2, y2, duration

    def press_back(self, pause: float = 0.0) -> None:
        del pause
        self.state = "home"


def test_end_to_end_forge_validate_golden_pytest_and_register(tmp_path: Path) -> None:
    """Exit Gate: Net-new app -> <850 LOC bridge -> AST & flat schema pass -> golden pytest PASS -> registered."""
    dev = _FakeNetNewAppDevice()
    profile = profile_foreground_app(dev)  # type: ignore[arg-type]

    work_dir = tmp_path / "work"
    explorer = SafeAppExplorer(
        dev,  # type: ignore[arg-type]
        profile,
        redactor=LocalPhiRedactor(),
        config=ExplorerConfig(max_screens=8, max_seconds=30.0, tap_pause_seconds=0.0),
    )
    graph = explorer.explore(out_dir=work_dir, acquire_lock=False)

    # Stage 4: Propose & select READ + WRITE workflow tools
    proposals = propose_features(graph)
    tool_names = [p.tool_spec.name for p in proposals]
    assert "get_medications" in tool_names
    assert "get_orders" in tool_names
    assert "request_refill" in tool_names
    selected = select_features_interactive(proposals, non_interactive=True, include_write=True)

    # Stage 5: Generate bridge into isolated test directory
    bridge_dir = tmp_path / "library" / "solar-rx"
    artifact = generate_bridge(
        slug="solar-rx",
        mcp_server_name="solar-rx",
        graph=graph,
        auth=AuthCaptureSpec(identity_name="brad", auth_archetype="pre_authenticated"),
        selected_tools=selected,
        source_work_dir=work_dir,
        target_dir=bridge_dir,
        update_index=False,
    )
    assert artifact.total_python_loc < 850

    test_file = generate_golden_tests(
        bridge_dir=bridge_dir,
        slug="solar-rx",
        package_name=PKG,
    )
    assert test_file.is_file()

    # Gate A: Static AST, Selector Grounding, No-Hardcoded-Pixels & Flat MCP Schema Validator
    val = StaticBridgeValidator().validate_directory(bridge_dir, check_mcp_schemas=True)
    assert val.passed, f"Unexpected static violations: {val.violations}"
    assert val.tools_validated >= 5

    # Gate B: Run auto-generated multi-condition golden pytest suite!
    ok, output = run_offline_pytest(bridge_dir)
    assert ok, f"Generated golden pytest failed:\n{output}"

    # Gate C: Atomic registration into mcp_config.json (with backup creation)
    mcp_cfg = tmp_path / "mcp_config.json"
    mcp_cfg.write_text('{"mcpServers": {"existing": {"command": "echo"}}}', encoding="utf-8")
    cfg_file, backup = register_bridge_in_mcp_config(
        server_name="solar-rx",
        slug="solar-rx",
        mcp_config_path=mcp_cfg,
        device_serial="192.168.1.251:5555",
    )
    assert backup is not None and backup.is_file()
    loaded_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert "existing" in loaded_cfg["mcpServers"]
    assert loaded_cfg["mcpServers"]["solar-rx"]["args"][-2:] == ["serve", "solar-rx"]


def test_manifest_only_zero_python_bridge_runs_and_passes_tests(tmp_path: Path) -> None:
    """Verifies Tier 1 pure-spec.yaml bridges run with 0 lines of custom Python."""
    dev = _FakeNetNewAppDevice()
    profile = profile_foreground_app(dev)  # type: ignore[arg-type]
    work_dir = tmp_path / "work_manifest"
    graph = SafeAppExplorer(
        dev,  # type: ignore[arg-type]
        profile,
        config=ExplorerConfig(max_screens=6, tap_pause_seconds=0.0),
    ).explore(out_dir=work_dir, acquire_lock=False)

    proposals = propose_features(graph)
    selected = select_features_interactive(proposals, non_interactive=True)

    overlay_root = tmp_path / "overlay"
    bridge_dir = overlay_root / "solar-manifest"
    artifact = generate_bridge(
        slug="solar-manifest",
        mcp_server_name="solar-manifest",
        graph=graph,
        auth=None,
        selected_tools=selected,
        source_work_dir=work_dir,
        target_dir=bridge_dir,
        manifest_only=True,
        update_index=False,
    )
    assert artifact.total_python_loc == 0
    assert not (bridge_dir / "bridge.py").exists()

    generate_golden_tests(
        bridge_dir=bridge_dir,
        slug="solar-manifest",
        package_name=PKG,
        manifest_only=True,
    )

    val = StaticBridgeValidator().validate_directory(bridge_dir, check_mcp_schemas=True)
    assert val.passed, val.violations
    ok, out = run_offline_pytest(bridge_dir)
    assert ok, out

    srv = build_single_bridge_server("solar-manifest", user_library_dir=overlay_root)
    tools = asyncio.run(srv.list_tools())
    assert len(tools) >= 4
    for t in tools:
        schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", {})
        assert validate_flat_tool_schema(schema, tool_name=t.name) == []


def test_static_validator_rejects_all_forbidden_patterns(tmp_path: Path) -> None:
    """Verifies AST validator catches hallucinated IDs, hardcoded pixels, systemui-only, print/stdout, and d.info."""
    bad_dir = tmp_path / "bad_bridge"
    (bad_dir / "tests" / "fixtures").mkdir(parents=True)
    (bad_dir / "tests" / "fixtures" / "home.xml").write_text(
        _xml_doc(_xnode(rid="real_id", text="Home")),
        encoding="utf-8",
    )
    (bad_dir / "spec.yaml").write_text(
        """schema_version: "1.0"
slug: "bad-bridge"
display_name: "Bad"
mcp_server_name: "bad-bridge"
package_name: "com.example.solarapp"
plugin_module: "bridge.py"
screens:
  home:
    fingerprint_selectors:
      - resource_id: "hallucinated_id"
""",
        encoding="utf-8",
    )
    (bad_dir / "bridge.py").write_text(
        """import sys
def bad_helper(device, nodes):
    print("leaked to stdout!")
    _ = sys.stdout
    _ = device.d.info
    return [n for n in nodes if n.package != "com.android.systemui" and n.bounds[1] <= 1810]
""",
        encoding="utf-8",
    )

    report = StaticBridgeValidator().validate_directory(bad_dir, check_mcp_schemas=False)
    assert not report.passed
    rules = {v.rule for v in report.violations}
    assert "HALLUCINATED_SELECTOR" in rules
    assert "STDOUT_POLLUTION" in rules
    assert "FORBIDDEN_D_INFO" in rules
    assert "SYSTEMUI_ONLY_FILTER" in rules
    assert "HARDCODED_PIXEL_BOUND" in rules


def test_bounded_self_repair_heals_drifted_selectors_after_app_update(tmp_path: Path) -> None:
    """Simulates a Play Store update renaming resource-ids and verifies repair_bridge() heals within <=3 iterations."""
    v1_dev = _FakeNetNewAppDevice(mutated_ids=False)
    profile = profile_foreground_app(v1_dev)  # type: ignore[arg-type]
    work_dir = tmp_path / "work_repair"
    graph = SafeAppExplorer(
        v1_dev,  # type: ignore[arg-type]
        profile,
        config=ExplorerConfig(max_screens=6, tap_pause_seconds=0.0),
    ).explore(out_dir=work_dir, acquire_lock=False)

    proposals = propose_features(graph)
    selected = select_features_interactive(proposals, non_interactive=True)

    bridge_dir = tmp_path / "repair_target" / "solar-repair"
    generate_bridge(
        slug="solar-repair",
        mcp_server_name="solar-repair",
        graph=graph,
        auth=None,
        selected_tools=selected[:1],
        source_work_dir=work_dir,
        target_dir=bridge_dir,
        manifest_only=True,
        update_index=False,
    )
    generate_golden_tests(
        bridge_dir=bridge_dir,
        slug="solar-repair",
        package_name=PKG,
        manifest_only=True,
    )

    # Now simulate Play Store v2 update where home resource-ids were renamed!
    v2_dev = _FakeNetNewAppDevice(mutated_ids=True)
    rep = repair_bridge(
        bridge_dir=bridge_dir,
        device=v2_dev,  # type: ignore[arg-type]
        max_iterations=3,
        run_pytest=True,
    )
    assert rep.repaired is True
    assert rep.smoke_passed is True
    assert rep.pytest_passed is True
    assert rep.iterations_used <= 3
    assert any("refreshed fingerprint_selectors" in ch for ch in rep.changes_made)
    assert list((bridge_dir / "tests" / "fixtures").glob("repaired_*.xml"))
