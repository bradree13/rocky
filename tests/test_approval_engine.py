"""Unit tests for Phase 4 Server-Side Tier 2 Approval & Pre-Approval Engine."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from rocky_core.approval import (
    ApprovalAlreadyUsedError,
    ApprovalDeniedError,
    ApprovalEngine,
    ApprovalExpiredError,
    ApprovalForbiddenError,
    ApprovalScreenChangedError,
    ApprovalTamperedError,
    compute_screen_digest,
    extract_order_total_usd,
)
from rocky_core.device import parse_hierarchy
from rocky_core.policies import RockyPoliciesConfig, Tier2FeaturePolicy

PKG = "com.example.shop"


def _make_engine(
    tmp_path: Path,
    *,
    policies: RockyPoliciesConfig | None = None,
    now_box: list[datetime] | None = None,
) -> tuple[ApprovalEngine, Path]:
    pol_path = tmp_path / "policies.yaml"
    if policies is not None:
        policies.save(pol_path)
    ledger_path = tmp_path / "ledger.json"
    clock_box = now_box if now_box is not None else [datetime(2026, 12, 20, 18, 0, 0, tzinfo=timezone.utc)]
    engine = ApprovalEngine(
        package_name=PKG,
        mcp_name="example-shop",
        policies_path=pol_path,
        ledger_path=ledger_path,
        signing_key=b"test-signing-key-32-bytes-012345",
        default_ttl_seconds=300,
        clock=lambda: clock_box[0],
    )
    return engine, pol_path


def test_fail_closed_default_stages_and_never_commits(tmp_path: Path) -> None:
    engine, _ = _make_engine(tmp_path)
    committed = False

    def prepare() -> dict:
        return {"screen_digest": "sha256:abc", "preview": {"total": "$42.50"}, "order_total_usd": 42.50}

    def commit(_pending) -> dict:
        nonlocal committed
        committed = True
        return {"confirmation": "ORD-123"}

    res = engine.execute_or_stage(
        feature_id="complete_order",
        tool_name="complete_order",
        action_summary="Place order",
        boundary_label="Place Order",
        arguments={},
        prepare_fn=prepare,
        commit_fn=commit,
    )
    assert committed is False
    assert res["status"] == "awaiting_user_approval"
    assert res["approval_id"].startswith("apr_")
    assert len(engine.list_pending()) == 1

    # Approve and commit succeeds ONCE
    approved = engine.approve_and_commit(
        res["approval_id"],
        current_screen_digest="sha256:abc",
        current_order_total_usd=42.50,
    )
    assert committed is True
    assert approved["status"] == "executed"
    assert approved["confirmation"] == "ORD-123"
    assert approved["daily_execution_count"] == 1
    assert engine.list_pending() == []

    # Replay MUST fail
    with pytest.raises(ApprovalAlreadyUsedError):
        engine.approve_and_commit(res["approval_id"], current_screen_digest="sha256:abc")


def test_toctou_screen_and_price_drift_blocked(tmp_path: Path) -> None:
    engine, _ = _make_engine(tmp_path)
    res = engine.execute_or_stage(
        feature_id="complete_order",
        tool_name="complete_order",
        action_summary="Place order",
        boundary_label="Place Order",
        arguments={},
        prepare_fn=lambda: {
            "screen_digest": "sha256:screen1",
            "preview": {"total": "$30.00"},
            "order_total_usd": 30.00,
        },
        commit_fn=lambda _p: {"status": "executed"},
    )
    with pytest.raises(ApprovalScreenChangedError):
        engine.approve_and_commit(res["approval_id"], current_screen_digest="sha256:screen2")

    with pytest.raises(ApprovalScreenChangedError):
        engine.approve_and_commit(
            res["approval_id"],
            current_screen_digest="sha256:screen1",
            current_order_total_usd=99.00,
        )


def test_ttl_expiration_and_signature_tamper_and_cancel(tmp_path: Path) -> None:
    now_box = [datetime(2026, 12, 20, 18, 0, 0, tzinfo=timezone.utc)]
    engine, _ = _make_engine(tmp_path, now_box=now_box)

    # Expiration test
    staged = engine.execute_or_stage(
        feature_id="send_message",
        tool_name="send_message",
        action_summary="Send message",
        boundary_label="Send",
        arguments={"body": "hi"},
        prepare_fn=lambda: {"screen_digest": "sha256:msg1", "preview": {"body": "hi"}},
        commit_fn=lambda _p: {"status": "executed"},
    )
    now_box[0] = now_box[0] + timedelta(seconds=301)
    with pytest.raises(ApprovalExpiredError):
        engine.approve_and_commit(staged["approval_id"], current_screen_digest="sha256:msg1")

    # Tampered signature test
    staged2 = engine.execute_or_stage(
        feature_id="send_message",
        tool_name="send_message",
        action_summary="Send message",
        boundary_label="Send",
        arguments={"body": "hello"},
        prepare_fn=lambda: {"screen_digest": "sha256:msg2", "preview": {"body": "hello"}},
        commit_fn=lambda _p: {"status": "executed"},
    )
    engine._pending[staged2["approval_id"]].signature = "deadbeef"
    with pytest.raises(ApprovalTamperedError):
        engine.approve_and_commit(staged2["approval_id"], current_screen_digest="sha256:msg2")

    # Cancel test
    staged3 = engine.execute_or_stage(
        feature_id="send_message",
        tool_name="send_message",
        action_summary="Send message",
        boundary_label="Send",
        arguments={"body": "cancel me"},
        prepare_fn=lambda: {"screen_digest": "sha256:msg3", "preview": {"body": "cancel me"}},
        commit_fn=lambda _p: {"status": "executed"},
    )
    c = engine.cancel_pending(staged3["approval_id"])
    assert c["status"] == "cancelled"
    with pytest.raises(ApprovalAlreadyUsedError):
        engine.approve_and_commit(staged3["approval_id"], current_screen_digest="sha256:msg3")


def test_pre_approved_limits_live_spoof_defense_and_daily_cap(tmp_path: Path) -> None:
    pols = RockyPoliciesConfig()
    pols.set_feature_policy(
        package_name=PKG,
        feature_id="complete_order",
        policy=Tier2FeaturePolicy(
            mode="pre_approved_with_limits",
            approval_timing="prior",
            max_order_total_usd=35.00,
            max_executions_per_day=1,
            require_intervention_if_exceeded=True,
        ),
    )
    pols.set_feature_policy(
        package_name=PKG,
        feature_id="send_message",
        policy=Tier2FeaturePolicy(
            mode="require_approval_prior",
            approval_timing="prior",
            allowed_recipients=["+1 (678) 485-8013"],
            max_executions_per_day=2,
            require_intervention_if_exceeded=False,
        ),
    )
    engine, pol_path = _make_engine(tmp_path, policies=pols)

    # 1. Spoofed low argument ($10) but LIVE screen total ($62.40) -> MUST escalate!
    escalated = engine.execute_or_stage(
        feature_id="complete_order",
        tool_name="complete_order",
        action_summary="Checkout",
        boundary_label="Place Order",
        arguments={"max_expected_total": 10.0},
        order_total_usd=10.0,
        prepare_fn=lambda: {
            "screen_digest": "sha256:cart62",
            "preview": {"total": "$62.40"},
            "order_total_usd": 62.40,
        },
        commit_fn=lambda _p: {"status": "executed"},
    )
    assert escalated["status"] == "awaiting_user_approval"
    assert any("62.40" in r for r in escalated["escalation_reasons"])

    # 2. Genuine under-limit live total ($24.99) -> auto-commits under pre-approval!
    ok = engine.execute_or_stage(
        feature_id="complete_order",
        tool_name="complete_order",
        action_summary="Checkout",
        boundary_label="Place Order",
        arguments={},
        prepare_fn=lambda: {
            "screen_digest": "sha256:cart24",
            "preview": {"total": "$24.99"},
            "order_total_usd": 24.99,
        },
        commit_fn=lambda _p: {"status": "executed", "confirmation": "OK-24"},
    )
    assert ok["status"] == "executed"
    assert ok["pre_approved_by"].startswith(f"{PKG}.complete_order")
    assert ok["daily_execution_count"] == 1

    # 3. Second under-limit call same day hits max_executions_per_day=1 -> escalates!
    second = engine.execute_or_stage(
        feature_id="complete_order",
        tool_name="complete_order",
        action_summary="Checkout 2",
        boundary_label="Place Order",
        arguments={},
        prepare_fn=lambda: {
            "screen_digest": "sha256:cart12",
            "preview": {"total": "$12.00"},
            "order_total_usd": 12.00,
        },
        commit_fn=lambda _p: {"status": "executed"},
    )
    assert second["status"] == "awaiting_user_approval"
    assert any("Daily execution limit" in r for r in second["escalation_reasons"])

    # 4. Allowed recipient normalized match -> pre-approved commit
    msg_ok = engine.execute_or_stage(
        feature_id="send_message",
        tool_name="send_message",
        action_summary="Send SMS",
        boundary_label="Send",
        arguments={"recipient": "+16784858013"},
        recipient="+16784858013",
        prepare_fn=lambda: {"screen_digest": "sha256:sms1", "preview": {"to": "+16784858013"}, "recipient": "+16784858013"},
        commit_fn=lambda _p: {"status": "executed"},
    )
    assert msg_ok["status"] == "executed"

    # 5. Disallowed recipient with require_intervention_if_exceeded=False -> hard denied!
    with pytest.raises(ApprovalDeniedError):
        engine.execute_or_stage(
            feature_id="send_message",
            tool_name="send_message",
            action_summary="Send SMS",
            boundary_label="Send",
            arguments={"recipient": "+19995551234"},
            recipient="+19995551234",
            prepare_fn=lambda: {"screen_digest": "sha256:sms2", "preview": {"to": "+19995551234"}, "recipient": "+19995551234"},
            commit_fn=lambda _p: {"status": "executed"},
        )

    # 6. Mid-flight flip to forbidden blocks pending approval commit!
    pols.set_feature_policy(
        package_name=PKG,
        feature_id="complete_order",
        policy=Tier2FeaturePolicy(mode="forbidden", approval_timing="none"),
    )
    pols.save(pol_path)
    with pytest.raises(ApprovalForbiddenError):
        engine.approve_and_commit(second["approval_id"], current_screen_digest="sha256:cart12")


def test_screen_digest_strips_taskbar_and_extracts_order_total() -> None:
    xml_base = (
        "<?xml version='1.0' encoding='UTF-8'?><hierarchy rotation='0'>"
        f'<node index="0" text="Order Total: $62.40" resource-id="{PKG}:id/total" class="android.widget.TextView" '
        f'package="{PKG}" content-desc="" clickable="false" enabled="true" password="false" bounds="[0,200][800,260]" />'
        "</hierarchy>"
    )
    taskbar = (
        '<node index="99" text="Taskbar" resource-id="com.android.launcher3:id/hotseat" '
        'class="android.view.ViewGroup" package="com.android.launcher3" content-desc="Home" '
        'clickable="true" enabled="true" password="false" bounds="[0,1200][800,1280]" />'
    )
    n1 = parse_hierarchy(xml_base)
    n2 = parse_hierarchy(xml_base.replace("</hierarchy>", taskbar + "</hierarchy>"))
    assert compute_screen_digest(n1, PKG) == compute_screen_digest(n2, PKG)
    assert extract_order_total_usd(n2, PKG) == pytest.approx(62.40)
