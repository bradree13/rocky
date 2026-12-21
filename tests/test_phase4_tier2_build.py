"""End-to-end tests for Phase 4 (Tier 2 codegen, validator gate, CLI policy/export, and 5-app fleet)."""

from __future__ import annotations

import json
from pathlib import Path

from rocky_builder.cli import app as rocky_cli
from rocky_builder.codegen.scaffold import scaffold_bridge
from rocky_builder.codegen.validator import StaticBridgeValidator
from rocky_builder.discovery.models import ApprovedFeature, FeaturePlan
from rocky_core.library_loader import find_repo_library_dir, list_library_bridges
from rocky_core.policies import RockyPoliciesConfig
from typer.testing import CliRunner


def test_validator_rejects_tier2_bridge_without_approval_engine(tmp_path: Path) -> None:
    plan = FeaturePlan(
        package_name="com.example.bank",
        mcp_name="example-bank",
        app_label="Example Bank",
        tier1_features=[
            ApprovedFeature(
                feature_id="get_balance",
                tool_name="get_balance",
                title="Get Balance",
                description="Read account balance.",
                bucket="tier1_read",
                runtime_tier="tier1_safe",
                permission_mode="auto_approved",
                approval_timing="none",
            )
        ],
        tier2_features=[
            ApprovedFeature(
                feature_id="transfer_funds",
                tool_name="transfer_funds",
                title="Transfer Funds",
                description="Transfer funds externally.",
                bucket="tier2_commit",
                runtime_tier="tier2_gated",
                boundary_label="Transfer Now",
                permission_mode="require_approval_during",
                approval_timing="during",
            )
        ],
    )
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    spec_path = work_dir / "mcp_spec.md"
    spec_path.write_text(plan.to_markdown(), encoding="utf-8")

    lib_dir = tmp_path / "library"
    res = scaffold_bridge(spec_path, library_dir=lib_dir, work_dir=work_dir, include_tier2=True)
    assert res.phase == "phase_b_ready"
    assert res.tier2_tools == ["transfer_funds"]

    validator = StaticBridgeValidator()
    ok_report = validator.validate(res.bridge_dir)
    assert ok_report.ok is True
    assert "approve_pending_action" in ok_report.registered_tools
    assert "transfer_funds" in ok_report.registered_tools

    # Sabotage bridge.py by stripping ApprovalEngine + register_approval_tools -> validator MUST catch it!
    bridge_py = res.bridge_dir / "bridge.py"
    bad_src = (
        bridge_py.read_text(encoding="utf-8")
        .replace("from rocky_core.approval import ApprovalEngine", "")
        .replace("    approval_engine = ApprovalEngine(\n        package_name=PACKAGE_NAME,\n        mcp_name=MCP_NAME,\n        policies_path=pol_path,\n        ledger_path=ledger_path,\n    )\n    app.register_approval_tools(approval_engine)", "    approval_engine = None")
    )
    bridge_py.write_text(bad_src, encoding="utf-8")
    bad_report = validator.validate(res.bridge_dir)
    assert bad_report.ok is False
    assert any(i.code == "TIER2_GATE_MISSING" for i in bad_report.errors)


def test_all_migrated_library_bridges_validate_cleanly() -> None:
    lib_dir = find_repo_library_dir()
    entries = list_library_bridges(library_dir=lib_dir)
    names = {e.mcp_name for e in entries}
    for required in ("dignity-health", "amazon-pharmacy", "google-voice", "included-health", "form-health"):
        assert required in names, f"Missing migrated legacy bridge: {required}"

    validator = StaticBridgeValidator()
    for e in entries:
        bdir = lib_dir / e.bridge_dir
        report = validator.validate(bdir)
        assert report.ok, f"Bridge {e.mcp_name} failed validation: {report.errors}"
        if e.tier2_tool_count > 0:
            assert "approve_pending_action" in report.registered_tools


def test_cli_policy_and_export_gotabot(tmp_path: Path) -> None:
    runner = CliRunner()
    pol_path = tmp_path / "policies.yaml"

    set_res = runner.invoke(
        rocky_cli,
        [
            "policy",
            "set",
            "com.google.android.apps.googlevoice",
            "send_message",
            "--mode",
            "require_approval_prior",
            "--max-per-day",
            "5",
            "--allow-recipient",
            "+15551234567",
            "--policies",
            str(pol_path),
        ],
    )
    assert set_res.exit_code == 0, set_res.output
    loaded = RockyPoliciesConfig.load(pol_path)
    pol = loaded.get_feature_policy(
        package_name="com.google.android.apps.googlevoice",
        feature_id="send_message",
    )
    assert pol.mode == "require_approval_prior"
    assert pol.max_executions_per_day == 5
    assert "+15551234567" in pol.allowed_recipients

    show_res = runner.invoke(rocky_cli, ["policy", "show", "--policies", str(pol_path)])
    assert show_res.exit_code == 0
    assert "send_message" in show_res.output

    out_cfg = tmp_path / "mcp_config.json"
    exp_res = runner.invoke(
        rocky_cli,
        [
            "export-gotabot",
            "--target",
            "192.168.1.251:5555",
            "--apply",
            "--mcp-config",
            str(out_cfg),
        ],
    )
    assert exp_res.exit_code == 0, exp_res.output
    data = json.loads(out_cfg.read_text(encoding="utf-8"))
    assert "dignity-health" in data["mcpServers"]
    assert "google-voice" in data["mcpServers"]
    assert data["mcpServers"]["dignity-health"]["command"] == "uv"
    assert "--target" in data["mcpServers"]["dignity-health"]["args"]
