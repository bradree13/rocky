"""Generates multi-condition golden XML pytest suites (taskbar noise, cross-resolution, 12h/24h)."""

from __future__ import annotations

from pathlib import Path


def generate_golden_tests(
    *,
    bridge_dir: Path,
    slug: str,
    package_name: str,
    manifest_only: bool = False,
) -> Path:
    """Write `tests/test_bridge.py` backed by captured redacted XML fixtures."""
    tests_dir = bridge_dir / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    test_file = tests_dir / "test_bridge.py"

    content = f'''"""Auto-generated multi-condition golden-fixture tests for {slug} Rocky Bridge."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

from rocky_core.device import UiNode, parse_hierarchy
from rocky_core.gateway import _instantiate_bridge
from rocky_core.library_loader import BridgeSpec, DiscoveredBridge
from rocky_core.mcp_app import validate_flat_tool_schema
from rocky_core.time_utils import is_timestamp_fresh
import yaml

BRIDGE_DIR = Path(__file__).resolve().parents[1]
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
PACKAGE_NAME = {package_name!r}


def _scale_nodes(nodes: list[UiNode], sx: float, sy: float) -> list[UiNode]:
    scaled: list[UiNode] = []
    for n in nodes:
        x1, y1, x2, y2 = n.bounds
        scaled.append(
            UiNode(
                package=n.package,
                class_name=n.class_name,
                resource_id=n.resource_id,
                text=n.text,
                content_desc=n.content_desc,
                hint=n.hint,
                clickable=n.clickable,
                focusable=n.focusable,
                focused=n.focused,
                enabled=n.enabled,
                selected=n.selected,
                password=n.password,
                scrollable=n.scrollable,
                bounds=(int(x1 * sx), int(y1 * sy), int(x2 * sx), int(y2 * sy)),
            )
        )
    return scaled


def _inject_android16_taskbar(nodes: list[UiNode]) -> list[UiNode]:
    return list(nodes) + [
        UiNode(
            package="com.android.launcher3",
            class_name="android.widget.TextView",
            resource_id="com.android.launcher3:id/hotseat",
            text="Chrome",
            content_desc="Chrome",
            hint="",
            clickable=True,
            focusable=True,
            focused=False,
            enabled=True,
            selected=False,
            password=False,
            scrollable=False,
            bounds=(40, 1210, 140, 1280),
        ),
        UiNode(
            package="com.sec.android.app.launcher",
            class_name="android.widget.TextView",
            resource_id="com.sec.android.app.launcher:id/taskbar",
            text="Files",
            content_desc="Files",
            hint="",
            clickable=True,
            focusable=True,
            focused=False,
            enabled=True,
            selected=False,
            password=False,
            scrollable=False,
            bounds=(160, 1210, 260, 1280),
        ),
    ]


def test_fixtures_taskbar_noise_and_cross_resolution_parity() -> None:
    """Verify screen detection and parsing hold under Android 16 taskbar noise and phone/tablet scaling."""
    raw_spec = yaml.safe_load((BRIDGE_DIR / "spec.yaml").read_text(encoding="utf-8"))
    spec = BridgeSpec.model_validate(raw_spec)
    bridge = DiscoveredBridge(spec=spec, directory=BRIDGE_DIR, source="user_overlay")
    app_obj = _instantiate_bridge(bridge)
    detect_screen = app_obj.detect_screen

    fixture_files = sorted(FIXTURES_DIR.glob("*.xml"))
    assert fixture_files, "Expected at least one captured redacted XML fixture"

    for xf in fixture_files:
        nodes = parse_hierarchy(xf.read_text(encoding="utf-8"))
        base_screen = detect_screen(nodes, PACKAGE_NAME)
        noisy_screen = detect_screen(_inject_android16_taskbar(nodes), PACKAGE_NAME)
        scaled_screen = detect_screen(_scale_nodes(nodes, 1.5, 1.5), PACKAGE_NAME)
        assert noisy_screen == base_screen
        assert scaled_screen == base_screen
'''

    if not manifest_only:
        content += '''

def test_pure_parser_parity_under_taskbar_and_scaling() -> None:
    """Verify generated pure parser produces identical records across resolutions and taskbar noise."""
    import importlib
    from rocky_core.library_loader import ensure_bridge_package

    raw_spec = yaml.safe_load((BRIDGE_DIR / "spec.yaml").read_text(encoding="utf-8"))
    spec = BridgeSpec.model_validate(raw_spec)
    bridge = DiscoveredBridge(spec=spec, directory=BRIDGE_DIR, source="user_overlay")
    full_pkg = ensure_bridge_package(bridge)
    features_mod = importlib.import_module(f"{full_pkg}.flows.features")

    for xf in sorted(FIXTURES_DIR.glob("*.xml")):
        nodes = parse_hierarchy(xf.read_text(encoding="utf-8"))
        base_items = features_mod.parse_screen_items(nodes)
        noisy_items = features_mod.parse_screen_items(_inject_android16_taskbar(nodes))
        scaled_items = features_mod.parse_screen_items(_scale_nodes(nodes, 1.5, 1.5))
        assert [i.title for i in noisy_items] == [i.title for i in base_items]
        assert [i.title for i in scaled_items] == [i.title for i in base_items]
'''

    content += '''

def test_12h_and_24h_clock_freshness_support() -> None:
    req = datetime(2026, 12, 20, 14, 15, 0)
    assert is_timestamp_fresh("2:15 PM", req)
    assert is_timestamp_fresh("14:15", req)
    assert not is_timestamp_fresh("12:00", req)


def test_mcp_tools_load_with_flat_schemas() -> None:
    raw_spec = yaml.safe_load((BRIDGE_DIR / "spec.yaml").read_text(encoding="utf-8"))
    spec = BridgeSpec.model_validate(raw_spec)
    bridge = DiscoveredBridge(spec=spec, directory=BRIDGE_DIR, source="user_overlay")
    app_obj = _instantiate_bridge(bridge)
    mcp_srv = app_obj.mcp if hasattr(app_obj, "mcp") else app_obj
    tools = asyncio.run(mcp_srv.list_tools())
    assert len(tools) >= 2
    for t in tools:
        schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", {})
        assert validate_flat_tool_schema(schema, tool_name=t.name) == []
'''

    test_file.write_text(content, encoding="utf-8")
    return test_file
