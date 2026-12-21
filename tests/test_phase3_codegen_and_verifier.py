"""Phase 3 Exit Gate Tests (Build Phase A — Tier 1 Safe Codegen, Static Validator, Golden Pytest & Repair)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from rocky_builder.cli import app
from rocky_builder.codegen import StaticBridgeValidator, scaffold_tier1_bridge
from rocky_builder.discovery.models import (
    AppGraph,
    ApprovedFeature,
    DiscoveredElement,
    DiscoveredScreen,
    DiscoveryGuidance,
    FeaturePlan,
)
from rocky_builder.verifier import run_bounded_repair, run_bridge_pytest
from rocky_core.antigravity import AgyRunResult
from rocky_core.library_loader import list_library_bridges, resolve_bridge_dir
from rocky_core.policies import Tier2FeaturePolicy
from typer.testing import CliRunner

PKG = "com.example.healthshop"


def _create_sample_work_dir(base: Path) -> Path:
    work_dir = base / ".rocky-work" / PKG
    disc_dir = work_dir / "discovery"
    fx_dir = disc_dir / "fixtures"
    fx_dir.mkdir(parents=True, exist_ok=True)

    # Save redacted discovery fixtures
    fx0 = f"""<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="Health Shop Home" resource-id="{PKG}:id/hdr_home" class="android.widget.TextView" package="{PKG}" content-desc="" clickable="false" enabled="true" password="false" bounds="[40,80][760,140]" />
  <node index="1" text="Medications" resource-id="{PKG}:id/tab_meds" class="android.view.ViewGroup" package="{PKG}" content-desc="Medications" clickable="true" enabled="true" password="false" bounds="[0,1150][260,1240]" />
  <node index="2" text="Cart" resource-id="{PKG}:id/tab_cart" class="android.view.ViewGroup" package="{PKG}" content-desc="Cart" clickable="true" enabled="true" password="false" bounds="[260,1150][520,1240]" />
</hierarchy>"""
    fx1 = f"""<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="My Medications" resource-id="{PKG}:id/hdr_meds" class="android.widget.TextView" package="{PKG}" content-desc="" clickable="false" enabled="true" password="false" bounds="[40,80][760,140]" />
  <node index="1" text="Lisinopril 10mg — Active" resource-id="{PKG}:id/med_row_1" class="android.widget.TextView" package="{PKG}" content-desc="" clickable="false" enabled="true" password="false" bounds="[40,220][760,300]" />
</hierarchy>"""
    (fx_dir / "screen_00.xml").write_text(fx0, encoding="utf-8")
    (fx_dir / "screen_01.xml").write_text(fx1, encoding="utf-8")

    graph = AppGraph(
        package_name=PKG,
        mcp_name="health-shop",
        app_label="Health Shop",
        user_guidance=DiscoveryGuidance(
            app_description="Demo health & pharmacy app",
            desired_features=["view medications", "add to cart"],
        ),
        screens=[
            DiscoveredScreen(
                screen_id="screen_00",
                title="Health Shop Home",
                package_name=PKG,
                nav_path=["Home"],
                fixture_file="fixtures/screen_00.xml",
                visible_headings=["Health Shop Home"],
                interactive_elements=[
                    DiscoveredElement(short_id="tab_meds", label="Medications", clickable=True),
                    DiscoveredElement(short_id="tab_cart", label="Cart", clickable=True),
                ],
            ),
            DiscoveredScreen(
                screen_id="screen_01",
                title="My Medications",
                package_name=PKG,
                nav_path=["Home", "Medications"],
                fixture_file="fixtures/screen_01.xml",
                visible_headings=["My Medications", "Lisinopril 10mg — Active"],
                interactive_elements=[DiscoveredElement(short_id="med_row_1", label="Lisinopril 10mg — Active")],
            ),
        ],
    )
    graph.save(disc_dir / "app_graph.json")

    plan = FeaturePlan(
        package_name=PKG,
        mcp_name="health-shop",
        app_label="Health Shop",
        user_guidance=graph.user_guidance,
        tier1_features=[
            ApprovedFeature(
                feature_id="list_medications",
                tool_name="list_medications",
                title="View Medications",
                description="Read active prescriptions from the Medications tab.",
                bucket="tier1_read",
                runtime_tier="tier1_safe",
                screen_ids=["screen_01"],
                nav_path=["Home", "Medications"],
                anchor_ids=["tab_meds", "hdr_meds"],
                permission_mode="auto_approved",
                approval_timing="none",
            ),
            ApprovedFeature(
                feature_id="add_to_cart",
                tool_name="add_to_cart",
                title="Add Product to Cart",
                description="Stage an item in the shopping cart without checking out.",
                bucket="tier1_stage",
                runtime_tier="tier1_safe",
                screen_ids=["screen_00"],
                nav_path=["Home", "Cart"],
                anchor_ids=["tab_cart"],
                boundary_label="Add to Cart",
                permission_mode="auto_approved",
                approval_timing="none",
            ),
            ApprovedFeature(
                feature_id="log_food_entry",
                tool_name="log_food_entry",
                title="Log Food Entry",
                description="Stage a food log entry with user confirmation.",
                bucket="tier1_stage",
                runtime_tier="tier1_safe",
                screen_ids=["screen_00"],
                nav_path=["Home"],
                permission_mode="require_approval_during",
                approval_timing="during",
            ),
        ],
        forbidden_features=[
            ApprovedFeature(
                feature_id="delete_account",
                tool_name="delete_account",
                title="Delete Account",
                description="Permanently close account.",
                bucket="tier2_commit",
                runtime_tier="tier2_gated",
                permission_mode="forbidden",
                approval_timing="none",
                tier2_policy=Tier2FeaturePolicy(mode="forbidden", approval_timing="none"),
            )
        ],
    )
    spec_path = plan.save_markdown(work_dir / "mcp_spec.md")
    (work_dir / "login.md").write_text(
        f"---\nschema_version: '2.2'\nslug: health-shop\napp_label: Health Shop\npackage_name: {PKG}\n---\n\n# Health Shop — Login Playbook\n\n## Logged-In Check\n- `tab_meds` visible\n\n## Steps\n1. Already authenticated.\n",
        encoding="utf-8",
    )
    return spec_path


def test_phase3_build_validates_passes_golden_tests_and_registers_library(tmp_path: Path) -> None:
    """Exit Gate: `rocky build` produces a <850 LOC bridge passing AST, flat-schema, & golden pytest."""
    spec_md = _create_sample_work_dir(tmp_path)
    lib_dir = tmp_path / "library"

    res = scaffold_tier1_bridge(spec_md, library_dir=lib_dir, use_agy_refine=False)
    assert res.bridge_dir == lib_dir / "health-shop"
    assert res.total_python_loc < 850
    assert res.fixtures_copied == 2
    assert res.skipped_forbidden == ["delete_account"]
    assert "list_medications" in res.tier1_tools
    assert "add_to_cart" in res.tier1_tools
    assert "delete_account" not in res.tier1_tools

    # Static AST + flat-schema + forbidden-tool check
    val = StaticBridgeValidator().validate(res.bridge_dir)
    assert val.ok is True, f"Validation failed: {val.issues}"
    assert "list_medications" in val.registered_tools
    assert "add_to_cart" in val.registered_tools
    assert "log_food_entry" in val.registered_tools
    assert "login" in val.registered_tools
    assert "delete_account" not in val.registered_tools

    # Execute the auto-generated multi-condition golden pytest suite!
    pytest_ok, pytest_out = run_bridge_pytest(res.bridge_dir)
    assert pytest_ok is True, f"Generated golden pytest failed:\n{pytest_out}"

    # Verify library registry lookup by BOTH mcp_name and apk_package!
    entries = list_library_bridges(library_dir=lib_dir)
    assert any(e.mcp_name == "health-shop" and e.apk_package == PKG for e in entries)
    assert resolve_bridge_dir("health-shop", library_dir=lib_dir) == res.bridge_dir
    assert resolve_bridge_dir(PKG, library_dir=lib_dir) == res.bridge_dir

    # Verify CLI `rocky build` & `rocky list` via Typer CliRunner
    runner = CliRunner()
    build_out = runner.invoke(app, ["build", str(spec_md), "--library-dir", str(lib_dir), "--no-agent"])
    assert build_out.exit_code == 0, build_out.output
    list_out = runner.invoke(app, ["list", "--library-dir", str(lib_dir)])
    assert list_out.exit_code == 0 and "health-shop" in list_out.output


def test_static_validator_catches_hardcoded_pixels_stdout_systemui_and_forbidden_tools(tmp_path: Path) -> None:
    """Exit Gate: StaticBridgeValidator catches every forbidden anti-pattern cleanly."""
    spec_md = _create_sample_work_dir(tmp_path)
    lib_dir = tmp_path / "library"
    res = scaffold_tier1_bridge(spec_md, library_dir=lib_dir, use_agy_refine=False)

    # Inject multiple anti-patterns into flows/tier1_safe.py and expose forbidden tool in bridge.py!
    flows_py = res.bridge_dir / "flows" / "tier1_safe.py"
    flows_py.write_text(
        flows_py.read_text(encoding="utf-8")
        + '\n# Injected violations for test\n'
        + 'def _bad(device):\n'
        + '    print("leaking to stdout")\n'
        + '    device.tap_xy(400, 900)\n'
        + '    pkg = "com.android.systemui"\n'
        + '    email = "realperson@gmail.com"\n'
        + '    return pkg, email\n',
        encoding="utf-8",
    )
    bridge_py = res.bridge_dir / "bridge.py"
    bridge_py.write_text(
        bridge_py.read_text(encoding="utf-8").replace(
            "    return app",
            '    @app.read_tool(name="delete_account")\n    def tool_bad_forbidden() -> dict:\n        return {"ok": True}\n\n    return app',
        ),
        encoding="utf-8",
    )

    val = StaticBridgeValidator().validate(res.bridge_dir)
    assert val.ok is False
    codes = {i.code for i in val.errors}
    assert "STDOUT_PRINT_FORBIDDEN" in codes
    assert "HARDCODED_PIXELS" in codes
    assert "SYSTEMUI_TARGETING" in codes
    assert "LEAKED_PII" in codes
    assert "FORBIDDEN_TOOL_EXPOSED" in codes


def test_bounded_repair_fixes_ast_violation_and_caps_iterations(tmp_path: Path) -> None:
    """Exit Gate: Bounded 3-iteration self-repair fixes an injected print() violation cleanly."""
    spec_md = _create_sample_work_dir(tmp_path)
    lib_dir = tmp_path / "library"
    res = scaffold_tier1_bridge(spec_md, library_dir=lib_dir, use_agy_refine=False)

    flows_py = res.bridge_dir / "flows" / "tier1_safe.py"
    clean_src = flows_py.read_text(encoding="utf-8")
    # Inject a bare print() violation
    flows_py.write_text(clean_src + '\ndef _oops():\n    print("bad stdout")\n', encoding="utf-8")

    fake_patch = f"```python path=flows/tier1_safe.py\n{clean_src}```"
    with (
        patch("rocky_builder.verifier.repair.find_agy_binary", return_value=Path("/usr/local/bin/agy")),
        patch(
            "rocky_builder.verifier.repair.run_agy_prompt",
            return_value=AgyRunResult(ok=True, text=fake_patch),
        ) as mock_agy,
    ):
        v_res = run_bounded_repair(res.bridge_dir, max_iterations=3, allow_agy_repair=True)

    assert v_res.ok is True
    assert v_res.iterations_used == 2  # Iter 1 detected print(), patched; Iter 2 passed cleanly!
    mock_agy.assert_called_once()
