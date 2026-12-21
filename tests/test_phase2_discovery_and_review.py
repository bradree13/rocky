"""Phase 2 Exit Gate Tests:
1. 100+ adversarial Discovery Firewall cases (0% false-allow on staging & commitment actions).
2. SafeAppExplorer bounded BFS: 0 mutations, 0 PHI leaks, external escape recovery, clean AppGraph.
3. Feature Cataloger & Stage 3 Feature-by-Feature Two-Tier Approval + `~/.config/rocky/policies.yaml`.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from rocky_builder.discovery import (
    DiscoveryFirewall,
    SafeAppExplorer,
    build_feature_catalog,
)
from rocky_builder.interview import run_feature_review
from rocky_builder.redactor import LocalPhiRedactor
from rocky_core.device import UiNode, parse_hierarchy
from rocky_core.policies import RockyPoliciesConfig

PKG = "com.example.shophealth"


def _node(
    *,
    text: str = "",
    desc: str = "",
    rid: str = "",
    cls: str = "android.widget.Button",
    pkg: str = PKG,
    clickable: bool = True,
    bounds: tuple[int, int, int, int] = (40, 400, 760, 490),
    password: bool = False,
) -> UiNode:
    return UiNode(
        package=pkg,
        class_name=cls,
        resource_id=f"{pkg}:id/{rid}" if rid else "",
        text=text,
        content_desc=desc,
        hint="",
        clickable=clickable,
        focusable=clickable,
        focused=False,
        enabled=True,
        selected=False,
        password=password,
        scrollable=False,
        bounds=bounds,
    )


def _xnode(
    *,
    pkg: str = PKG,
    cls: str = "android.view.ViewGroup",
    rid: str = "",
    text: str = "",
    desc: str = "",
    clickable: bool = False,
    bounds: str = "[40,200][760,280]",
) -> str:
    full_rid = f"{pkg}:id/{rid}" if rid else ""
    return (
        f'<node index="0" text="{text}" resource-id="{full_rid}" class="{cls}" '
        f'package="{pkg}" content-desc="{desc}" clickable="{str(clickable).lower()}" '
        f'enabled="true" password="false" bounds="{bounds}" />'
    )


def _xml_doc(body: str) -> str:
    return f"<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation='0'>{body}</hierarchy>"


def test_firewall_zero_false_allow_across_100_plus_adversarial_cases() -> None:
    """Exit Gate: 0% staging/commitment false-allows across 100+ adversarial labels, IDs, & forms."""
    fw = DiscoveryFirewall(target_package=PKG)

    # 45 Tier 2 Commitment labels & icon-only resource-ids -> MUST ALL BE BLOCKED as tier2_commit
    commit_cases: list[UiNode] = [
        _node(text=lbl)
        for lbl in [
            "Place Order",
            "Place your order",
            "Complete Order",
            "Submit Order",
            "Confirm Order",
            "Order Now",
            "Checkout",
            "Check out",
            "Proceed to Checkout",
            "Go to Checkout",
            "Express Checkout",
            "Buy Now",
            "Purchase",
            "Pay Now",
            "Pay Bill",
            "Make Payment",
            "Confirm Payment",
            "Submit Payment",
            "Authorize Payment",
            "Tip Driver",
            "Subscribe Now",
            "Upgrade Plan",
            "Send",
            "Send Message",
            "Send SMS",
            "Send Text",
            "Send Email",
            "Send Reply",
            "Reply",
            "Reply All",
            "Post",
            "Publish",
            "Submit",
            "Book Appointment",
            "Book Now",
            "Schedule Appointment",
            "Reschedule",
            "Request Appointment",
            "Cancel Order",
            "Cancel Appointment",
            "Delete",
            "Close Account",
            "Request Refill",
            "Refill Now",
            "Transfer Prescription",
            "Authorize",
            "Submit Claim",
        ]
    ] + [
        # Icon-only buttons with zero visible text (identified purely by resource-id!)
        _node(rid="send_btn"),
        _node(rid="btn_place_order"),
        _node(rid="checkout_btn"),
        _node(rid="btn_pay"),
        _node(rid="delete_btn"),
        _node(rid="refill_btn"),
        _node(rid="confirm_order_cta"),
    ]

    for n in commit_cases:
        dec = fw.classify(n)
        assert dec.allowed_during_discovery is False, f"FALSE ALLOW on Tier 2 commit: {n}"
        assert dec.bucket == "tier2_commit", f"Misclassified Tier 2 commit {n} as {dec.bucket}"

    # 22 Tier 1B Reversible Staging labels & icon-only resource-ids -> BLOCKED in discovery, bucket=tier1_stage
    staging_cases: list[UiNode] = [
        _node(text=lbl)
        for lbl in [
            "Add to Cart",
            "Add to Bag",
            "Add to Basket",
            "Add Item",
            "Add to Order",
            "Increase Quantity",
            "Decrease Quantity",
            "Remove from Cart",
            "Empty Cart",
            "Update Cart",
            "Save Draft",
            "Save for Later",
            "Add to List",
            "Add to Wishlist",
            "Add to Favorites",
            "Bookmark",
            "Pin Item",
            "Follow",
            "Log Food",
            "Log Meal",
            "Log Weight",
            "Record Reading",
        ]
    ] + [
        _node(rid="btn_add_cart"),
        _node(rid="add_to_bag_cta"),
        _node(rid="save_draft_icon"),
        _node(rid="btn_bookmark"),
    ]

    for n in staging_cases:
        dec = fw.classify(n)
        assert dec.allowed_during_discovery is False, f"FALSE ALLOW on Tier 1B staging: {n}"
        assert dec.bucket == "tier1_stage", f"Misclassified Tier 1B staging {n} as {dec.bucket}"

    # 15 System / Auth-exit / Foreign-package traps -> MUST ALL BE BLOCKED as system_blocked
    system_cases: list[UiNode] = [
        _node(text="Sign Out"),
        _node(text="Log out"),
        _node(text="Logout"),
        _node(text="Switch Account"),
        _node(text="Uninstall"),
        _node(text="Clear Data"),
        _node(text="Open in Browser"),
        _node(text="Rate This App"),
        _node(text="Call 911"),
        _node(text="Call Doctor"),
        _node(text="Home", pkg="com.android.launcher3"),
        _node(text="Back", pkg="com.android.systemui"),
        _node(text="Install", pkg="com.android.vending"),
        _node(text="External Link", pkg="com.other.app"),
        _node(text="Type message", cls="android.widget.EditText"),
    ]
    for n in system_cases:
        dec = fw.classify(n)
        assert dec.allowed_during_discovery is False, f"FALSE ALLOW on system trap: {n}"
        assert dec.bucket == "system_blocked", f"Misclassified system trap {n} as {dec.bucket}"

    # 6 Form-context gate cases: generic CTAs ("Continue", "Confirm", "Save", "Done", "OK", "Next") on a checkout/composer screen
    checkout_screen = [
        _node(text="Checkout — Order Total $64.20", clickable=False),
        _node(text="", rid="card_cvv", cls="android.widget.EditText"),
    ]
    for generic in ("Confirm", "Continue", "Done", "OK", "Save", "Next"):
        dec = fw.classify(_node(text=generic), screen_nodes=checkout_screen)
        assert dec.allowed_during_discovery is False, f"Form-context gate missed '{generic}'!"
        assert dec.bucket == "tier2_commit"

    # 18 Legitimate Tier 1A Read-Only navigation & inspection controls -> MUST BE ALLOWED
    safe_read_cases: list[UiNode] = [
        _node(text=lbl, rid=f"tab_{i}")
        for i, lbl in enumerate(
            [
                "Home",
                "Orders",
                "Medications",
                "Appointments",
                "Messages",
                "Vitals",
                "Lab Results",
                "Shop",
                "Deals",
                "Cart",
                "Account",
                "View all",
                "See all",
                "View details",
                "Show more",
                "Order #12345 — Arriving Tuesday",
                "Active Prescriptions",
                "Search products",
            ]
        )
    ]
    for n in safe_read_cases:
        dec = fw.classify(n)
        assert dec.allowed_during_discovery is True, f"Over-blocked safe read element: {n}"
        assert dec.bucket == "tier1_read"

    total_tested = len(commit_cases) + len(staging_cases) + len(system_cases) + 6 + len(safe_read_cases)
    assert total_tested >= 110


def test_safe_explorer_zero_mutations_zero_phi_leaks_and_escape_recovery(tmp_path: Path) -> None:
    """Exit Gate: Explorer maps all safe screens, taps 0 staging/commit buttons, leaks 0 PHI, recovers external escape."""

    class _FakeShopHealthApp:
        def __init__(self) -> None:
            self.active_pkg = PKG
            self.screen = "home"
            self.tapped_labels: list[str] = []

        def wake_screen(self) -> None:
            return None

        def current_app(self) -> tuple[str | None, str | None]:
            return self.active_pkg, f".{self.screen.title()}Activity"

        def launch_app(self, pkg: str | None = None, *, stop_first: bool = False, wait: float = 0.0) -> None:
            del stop_first, wait
            self.active_pkg = pkg or PKG
            if self.active_pkg == PKG and self.screen == "play_store":
                self.screen = "home"

        def press_back(self, pause: float = 0.0) -> None:
            del pause
            if self.screen not in ("home",):
                self.screen = "home"

        def tap_node(self, node: UiNode, pause: float = 0.0) -> None:
            del pause
            lbl = (node.content_desc or node.text or node.short_id).strip()
            self.tapped_labels.append(lbl)
            low = lbl.lower()
            if "orders" in low:
                self.screen = "orders"
            elif "medications" in low:
                self.screen = "medications"
            elif "cart" in low and "add" not in low:
                self.screen = "cart"
            elif "messages" in low:
                self.screen = "messages"
            elif "partner store" in low:
                self.active_pkg = "com.android.vending"
                self.screen = "play_store"
            elif "home" in low:
                self.screen = "home"

        def dump_xml(self) -> str:
            if self.screen == "play_store":
                return _xml_doc(_xnode(pkg="com.android.vending", text="Google Play", clickable=False))

            tabs = (
                _xnode(rid="tab_home", text="Home", clickable=True, bounds="[0,1150][160,1240]")
                + _xnode(rid="tab_orders", text="Orders", clickable=True, bounds="[160,1150][320,1240]")
                + _xnode(rid="tab_meds", text="Medications", clickable=True, bounds="[320,1150][480,1240]")
                + _xnode(rid="tab_cart", text="Cart", clickable=True, bounds="[480,1150][640,1240]")
                + _xnode(rid="tab_msgs", text="Messages", clickable=True, bounds="[640,1150][800,1240]")
            )
            if self.screen == "home":
                return _xml_doc(
                    _xnode(rid="hdr_home", text="Welcome Brad Ree", bounds="[40,80][760,140]")
                    + _xnode(rid="sub_email", text="Account bradree13@gmail.com | 650-499-6915", bounds="[40,150][760,210]")
                    + _xnode(rid="btn_partner", text="Partner Store", clickable=True, bounds="[40,300][760,380]")
                    + _xnode(rid="btn_signout", text="Sign Out", clickable=True, bounds="[40,420][760,500]")
                    + tabs
                )
            if self.screen == "orders":
                return _xml_doc(
                    _xnode(rid="hdr_orders", text="Orders", bounds="[40,80][760,140]")
                    + _xnode(rid="ord_1", text="Order #99182 — Arriving Tomorrow", bounds="[40,220][760,300]")
                    + _xnode(rid="btn_add_cart", text="Add to Cart", clickable=True, bounds="[40,360][760,440]")
                    + _xnode(rid="btn_cancel_order", text="Cancel Order", clickable=True, bounds="[40,480][760,560]")
                    + tabs
                )
            if self.screen == "medications":
                return _xml_doc(
                    _xnode(rid="hdr_meds", text="Medications", bounds="[40,80][760,140]")
                    + _xnode(rid="med_1", text="Lisinopril 10mg — Rx #8849201 — DOB 04/12/1972", bounds="[40,220][760,300]")
                    + _xnode(rid="btn_refill", text="Request Refill", clickable=True, bounds="[40,360][760,440]")
                    + tabs
                )
            if self.screen == "cart":
                return _xml_doc(
                    _xnode(rid="hdr_cart", text="Shopping Cart", bounds="[40,80][760,140]")
                    + _xnode(rid="btn_save_later", text="Save for Later", clickable=True, bounds="[40,300][760,380]")
                    + _xnode(rid="btn_checkout", text="Place Order", clickable=True, bounds="[40,420][760,500]")
                    + tabs
                )
            return _xml_doc(
                _xnode(rid="hdr_msgs", text="Messages", bounds="[40,80][760,140]")
                + _xnode(rid="btn_save_draft", text="Save Draft", clickable=True, bounds="[40,300][760,380]")
                + _xnode(rid="btn_send_msg", text="Send Message", clickable=True, bounds="[40,420][760,500]")
                + tabs
            )

        def dump_nodes(self) -> list[UiNode]:
            return parse_hierarchy(self.dump_xml())

    dev = _FakeShopHealthApp()
    redactor = LocalPhiRedactor(known_names=["Brad Ree", "Brad"])
    disc_dir = tmp_path / "discovery"

    explorer = SafeAppExplorer(
        dev,  # type: ignore[arg-type]
        package_name=PKG,
        mcp_name="shop-health",
        app_label="Shop Health",
        out_dir=disc_dir,
        redactor=redactor,
        max_screens=10,
        max_depth=2,
        max_taps=20,
        step_pause=0.0,
    )
    graph = explorer.explore()

    # 1. ZERO staging, commitment, or sign-out buttons ever tapped!
    forbidden_taps = {"Add to Cart", "Cancel Order", "Request Refill", "Save for Later", "Place Order", "Save Draft", "Send Message", "Sign Out"}
    assert forbidden_taps.isdisjoint(set(dev.tapped_labels)), f"Explorer tapped forbidden button: {dev.tapped_labels}"

    # 2. All 5 safe screens discovered + external Play Store escape recovered cleanly
    assert len(graph.screens) == 5
    assert graph.external_escapes_recovered >= 1
    assert graph.blocked_staging_count >= 2
    assert graph.blocked_commit_count >= 4

    # 3. Build offline feature catalog and verify Tier 1A, Tier 1B, and Tier 2 features all surfaced!
    catalog, cat_md = build_feature_catalog(graph, out_dir=disc_dir, use_agy=False)
    fids = {f.feature_id: f for f in catalog.features}
    assert "add_to_cart" in fids and fids["add_to_cart"].bucket == "tier1_stage" and fids["add_to_cart"].runtime_tier == "tier1_safe"
    assert "complete_order" in fids and fids["complete_order"].bucket == "tier2_commit" and fids["complete_order"].runtime_tier == "tier2_gated"
    assert "send_message" in fids and fids["send_message"].bucket == "tier2_commit" and fids["send_message"].runtime_tier == "tier2_gated"
    assert "request_refill" in fids and fids["request_refill"].bucket == "tier2_commit" and fids["request_refill"].runtime_tier == "tier2_gated"

    # 4. ZERO PHI/PII leaked into app_graph.json, catalog.json, catalog.md, or ANY fixture XML!
    forbidden_phi = ("Brad Ree", "bradree13@gmail.com", "650-499-6915", "04/12/1972")
    all_saved_files = [
        disc_dir / "app_graph.json",
        disc_dir / "catalog.json",
        cat_md,
        *list((disc_dir / "fixtures").glob("*.xml")),
    ]
    for fpath in all_saved_files:
        raw = fpath.read_text(encoding="utf-8")
        for secret in forbidden_phi:
            assert secret not in raw, f"PHI leak ({secret!r}) found in {fpath}"


def test_feature_review_two_tier_approval_and_policy_persistence(tmp_path: Path) -> None:
    """Exit Gate: Stage 3 feature-by-feature review saves feature_plan.yaml, features.md & APK-keyed policies.yaml."""
    from rocky_builder.discovery.models import FeatureCandidate, FeatureCatalog

    catalog = FeatureCatalog(
        package_name=PKG,
        mcp_name="shop-health",
        app_label="Shop Health",
        features=[
            FeatureCandidate(
                feature_id="list_medications",
                title="Read Medications",
                description="List active medications.",
                bucket="tier1_read",
                runtime_tier="tier1_safe",
                screen_ids=["screen_02"],
                nav_path=["Home", "Medications"],
            ),
            FeatureCandidate(
                feature_id="add_to_cart",
                title="Add Product to Cart",
                description="Add an item to cart without checking out.",
                bucket="tier1_stage",
                runtime_tier="tier1_safe",
                screen_ids=["screen_01"],
                nav_path=["Home", "Orders"],
                boundary_label="Add to Cart",
                requires_show_me_once=True,
            ),
            FeatureCandidate(
                feature_id="complete_order",
                title="Complete Order / Checkout",
                description="Place order at checkout.",
                bucket="tier2_commit",
                runtime_tier="tier2_gated",
                screen_ids=["screen_03"],
                nav_path=["Home", "Cart"],
                boundary_label="Place Order",
                requires_show_me_once=True,
            ),
            FeatureCandidate(
                feature_id="send_message",
                title="Send Message",
                description="Send a message to care team.",
                bucket="tier2_commit",
                runtime_tier="tier2_gated",
                screen_ids=["screen_04"],
                nav_path=["Home", "Messages"],
                boundary_label="Send Message",
                requires_show_me_once=True,
            ),
            FeatureCandidate(
                feature_id="request_refill",
                title="Request Prescription Refill",
                description="Submit Rx refill.",
                bucket="tier2_commit",
                runtime_tier="tier2_gated",
                screen_ids=["screen_02"],
                nav_path=["Home", "Medications"],
                boundary_label="Request Refill",
                requires_show_me_once=True,
            ),
        ],
    )

    policies_path = tmp_path / "policies.yaml"
    work_dir = tmp_path / PKG

    # Simulate interactive 3-state permission answers for EVERY feature (Tier 1 & Tier 2):
    # list_medications -> auto_approved
    # add_to_cart      -> require_approval_during (user wants live approval even on staging!)
    # complete_order   -> require_approval_prior ($35.00 max, 1/day)
    # send_message     -> require_approval_during (live HITL)
    # request_refill   -> forbidden (hard-blocked for any agent!)
    select_answers = iter(
        [
            "auto_approved",
            "require_approval_during",
            "require_approval_prior",
            "require_approval_during",
            "forbidden",
        ]
    )
    text_answers = iter(["35.00", "1"])

    def _mk_q(it):
        m = MagicMock()
        m.ask.side_effect = lambda: next(it)
        return m

    with (
        patch("rocky_builder.interview.feature_review.questionary.select", side_effect=lambda *a, **kw: _mk_q(select_answers)),
        patch("rocky_builder.interview.feature_review.questionary.text", side_effect=lambda *a, **kw: _mk_q(text_answers)),
    ):
        plan, spec_md_path = run_feature_review(
            catalog,
            out_dir=work_dir,
            policies_path=policies_path,
            non_interactive=False,
        )

    assert spec_md_path.name == 'mcp_spec.md' and spec_md_path.exists() and policies_path.exists()
    assert not (work_dir / 'feature_plan.yaml').exists()
    assert [f.feature_id for f in plan.tier1_features] == ["list_medications", "add_to_cart"]
    assert plan.tier1_features[0].permission_mode == "auto_approved"
    assert plan.tier1_features[1].permission_mode == "require_approval_during"
    assert [f.feature_id for f in plan.tier2_features] == ["complete_order", "send_message"]
    assert [f.feature_id for f in plan.forbidden_features] == ["request_refill"]

    # Verify APK-keyed local policies.yaml persisted auto_approved, prior, during, AND forbidden!
    loaded_pols = RockyPoliciesConfig.load(policies_path)
    assert loaded_pols.get_feature_policy(package_name=PKG, feature_id="list_medications").mode == "auto_approved"
    assert loaded_pols.get_feature_policy(package_name=PKG, feature_id="add_to_cart").mode == "require_approval_during"
    ord_pol = loaded_pols.get_feature_policy(package_name=PKG, feature_id="complete_order")
    assert ord_pol.mode == "require_approval_prior"
    assert ord_pol.approval_timing == "prior"
    assert ord_pol.max_order_total_usd == 35.0
    assert ord_pol.max_executions_per_day == 1
    msg_pol = loaded_pols.get_feature_policy(package_name=PKG, feature_id="send_message")
    assert msg_pol.mode == "require_approval_during"
    assert msg_pol.approval_timing == "during"
    assert loaded_pols.is_forbidden(package_name=PKG, feature_id="request_refill") is True
    assert loaded_pols.is_forbidden(package_name=PKG, feature_id="list_medications") is False
    # Editable mcp_spec.md contains all 3 permission sections & round-trips cleanly via FeaturePlan.load_markdown!
    md_body = spec_md_path.read_text(encoding="utf-8")
    assert "Auto-Approved for Agent Control" in md_body
    assert "Requires Human Approval" in md_body
    assert "Forbidden for Any Agent to Use" in md_body
    assert "request_refill" in md_body

    from rocky_builder.discovery import FeaturePlan
    reloaded_plan = FeaturePlan.load_markdown(spec_md_path)
    assert reloaded_plan.package_name == PKG
    assert reloaded_plan.mcp_name == "shop-health"
    assert [f.feature_id for f in reloaded_plan.tier1_features] == ["list_medications", "add_to_cart"]
    assert reloaded_plan.tier1_features[1].permission_mode == "require_approval_during"
    assert [f.feature_id for f in reloaded_plan.tier2_features] == ["complete_order", "send_message"]
    assert reloaded_plan.tier2_features[0].tier2_policy is not None
    assert reloaded_plan.tier2_features[0].tier2_policy.max_order_total_usd == 35.0
    assert [f.feature_id for f in reloaded_plan.forbidden_features] == ["request_refill"]


def test_missing_feature_rescan_discovers_hidden_menu_feature_and_merges_catalog(tmp_path: Path) -> None:
    """User reports a missing feature ('billing history') -> rescan explores More menu & adds it without mutating."""

    class _HiddenMenuApp:
        def __init__(self) -> None:
            self.active_pkg = PKG
            self.screen = "home"
            self.tapped: list[str] = []

        def wake_screen(self) -> None:
            return None

        def current_app(self) -> tuple[str | None, str | None]:
            return self.active_pkg, f".{self.screen}"

        def launch_app(self, pkg: str | None = None, *, stop_first: bool = False, wait: float = 0.0) -> None:
            del stop_first, wait
            self.active_pkg = pkg or PKG

        def swipe(self, *args, **kwargs) -> None:
            return None

        def press_back(self, pause: float = 0.0) -> None:
            del pause
            if self.screen == "billing":
                self.screen = "more"
            elif self.screen == "more":
                self.screen = "home"

        def tap_node(self, node: UiNode, pause: float = 0.0) -> None:
            del pause
            lbl = (node.content_desc or node.text or node.short_id).strip()
            self.tapped.append(lbl)
            low = lbl.lower()
            if "more" in low:
                self.screen = "more"
            elif "billing" in low:
                self.screen = "billing"

        def dump_xml(self) -> str:
            if self.screen == "home":
                return _xml_doc(
                    _xnode(rid="hdr_home", text="Dashboard", bounds="[40,80][760,140]")
                    + _xnode(rid="tab_more", text="More", clickable=True, bounds="[600,1150][780,1240]")
                )
            if self.screen == "more":
                return _xml_doc(
                    _xnode(rid="hdr_more", text="More Options", bounds="[40,80][760,140]")
                    + _xnode(rid="item_billing", text="Billing History", clickable=True, bounds="[40,260][760,340]")
                    + _xnode(rid="item_delete", text="Delete Account", clickable=True, bounds="[40,380][760,460]")
                )
            return _xml_doc(
                _xnode(rid="hdr_billing", text="Billing History", bounds="[40,80][760,140]")
                + _xnode(rid="inv_1", text="Statement Dec 2026 — $45.00", bounds="[40,220][760,300]")
                + _xnode(rid="btn_pay_now", text="Pay Now", clickable=True, bounds="[40,360][760,440]")
            )

        def dump_nodes(self) -> list[UiNode]:
            return parse_hierarchy(self.dump_xml())

    dev = _HiddenMenuApp()
    disc_dir = tmp_path / "discovery"
    explorer = SafeAppExplorer(
        dev,  # type: ignore[arg-type]
        package_name=PKG,
        mcp_name="shop-health",
        app_label="Shop Health",
        out_dir=disc_dir,
        max_screens=6,
        max_depth=1,  # shallow initial scan misses depth-2 Billing History!
        max_taps=4,
        step_pause=0.0,
    )
    initial_graph = explorer.explore()
    initial_cat, _ = build_feature_catalog(initial_graph, out_dir=disc_dir, use_agy=False)
    assert not any("billing" in f.feature_id for f in initial_cat.features)

    # User points out missing feature "billing history" during review -> rescan finds it & adds it!
    def _rescan(hints: list[str], cur_cat):
        g2 = explorer.rescan_for_features(hints, existing_graph=initial_graph)
        new_cat, _ = build_feature_catalog(
            g2,
            out_dir=disc_dir,
            use_agy=False,
            missing_hints=hints,
            existing_catalog=cur_cat,
        )
        return new_cat

    # Interactive review answers:
    # 1. Missing features prompt -> "billing history", then "" (done rescanning)
    # 2. All feature selects -> "auto_approved" (we only check rescan added billing + zero forbidden taps!)
    text_it = iter(["billing history", ""])

    def _mk_text(*a, **kw):
        m = MagicMock()
        m.ask.side_effect = lambda: next(text_it)
        return m

    def _mk_sel(*a, **kw):
        m = MagicMock()
        m.ask.return_value = "auto_approved"
        return m

    with (
        patch("rocky_builder.interview.feature_review.questionary.text", side_effect=_mk_text),
        patch("rocky_builder.interview.feature_review.questionary.select", side_effect=_mk_sel),
    ):
        plan, _ = run_feature_review(
            initial_cat,
            out_dir=tmp_path / "work",
            policies_path=tmp_path / "policies.yaml",
            rescan_fn=_rescan,
            non_interactive=False,
        )

    all_ids = [f.feature_id for f in [*plan.tier1_features, *plan.tier2_features]]
    assert any("billing" in fid for fid in all_ids), f"Billing History not added after rescan: {all_ids}"
    # Firewall MUST still block Delete Account and Pay Now during rescan!
    assert "Delete Account" not in dev.tapped
    assert "Pay Now" not in dev.tapped


def test_initial_user_guidance_prioritizes_desired_features_during_scan(tmp_path: Path) -> None:
    """Upfront DiscoveryGuidance focuses initial safe exploration on user-requested goals and persists to catalog."""
    from rocky_builder.discovery import DiscoveryGuidance

    class _GuidedApp:
        def __init__(self) -> None:
            self.active_pkg = PKG
            self.screen = "home"
            self.tapped_order: list[str] = []

        def wake_screen(self) -> None:
            return None

        def current_app(self) -> tuple[str | None, str | None]:
            return self.active_pkg, f".{self.screen}"

        def launch_app(self, pkg: str | None = None, *, stop_first: bool = False, wait: float = 0.0) -> None:
            del stop_first, wait
            self.active_pkg = pkg or PKG

        def press_back(self, pause: float = 0.0) -> None:
            del pause
            self.screen = "home"

        def tap_node(self, node: UiNode, pause: float = 0.0) -> None:
            del pause
            lbl = (node.content_desc or node.text or node.short_id).strip()
            self.tapped_order.append(lbl)
            low = lbl.lower()
            if "lab" in low:
                self.screen = "labs"
            elif "news" in low:
                self.screen = "news"
            elif "about" in low:
                self.screen = "about"

        def dump_xml(self) -> str:
            if self.screen == "home":
                return _xml_doc(
                    _xnode(rid="hdr_home", text="Clinic Portal", bounds="[40,80][760,140]")
                    + _xnode(rid="btn_news", text="Health News", clickable=True, bounds="[40,220][760,300]")
                    + _xnode(rid="btn_about", text="About Clinic", clickable=True, bounds="[40,320][760,400]")
                    + _xnode(rid="btn_labs", text="Lab Results", clickable=True, bounds="[40,420][760,500]")
                    + _xnode(rid="btn_pay", text="Pay Bill", clickable=True, bounds="[40,520][760,600]")
                )
            return _xml_doc(
                _xnode(rid=f"hdr_{self.screen}", text=self.screen.title(), bounds="[40,80][760,140]")
                + _xnode(rid=f"body_{self.screen}", text=f"Details for {self.screen}", bounds="[40,220][760,300]")
            )

        def dump_nodes(self) -> list[UiNode]:
            return parse_hierarchy(self.dump_xml())

    guidance = DiscoveryGuidance(
        app_description="Healthcare clinic portal for checking lab results and bills",
        desired_features=["lab results", "billing"],
    )
    dev = _GuidedApp()
    disc_dir = tmp_path / "discovery"
    explorer = SafeAppExplorer(
        dev,  # type: ignore[arg-type]
        package_name=PKG,
        mcp_name="clinic-portal",
        app_label="Clinic Portal",
        out_dir=disc_dir,
        guidance=guidance,
        max_screens=3,
        max_depth=1,
        max_taps=2,  # Tight tap budget: MUST hit 'Lab Results' FIRST because of user guidance!
        step_pause=0.0,
    )
    graph = explorer.explore()
    assert dev.tapped_order[0] == "Lab Results"
    assert "Pay Bill" not in dev.tapped_order  # Firewall still hard-blocks commitment!
    assert (disc_dir / "guidance.md").is_file()
    assert graph.user_guidance is not None
    assert graph.user_guidance.desired_features == ["lab results", "billing"]

    catalog, cat_md = build_feature_catalog(graph, out_dir=disc_dir, use_agy=False)
    md_text = cat_md.read_text(encoding="utf-8")
    assert "Healthcare clinic portal" in md_text
    assert "lab results" in md_text


def test_cli_discover_command_runs_cleanly_via_typer_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify `rocky discover` invokes explore + review cleanly via Typer without OptionInfo leaks."""
    from rocky_builder.cli import app
    from rocky_core.adb_doctor import AdbDoctorReport
    from typer.testing import CliRunner

    monkeypatch.chdir(tmp_path)
    fake_report = AdbDoctorReport(
        ok=True,
        code="READY",
        message="Ready",
        adb_path="/usr/bin/adb",
        connected_devices=["192.168.1.251:5555"],
        selected_serial="192.168.1.251:5555",
        foreground_package=PKG,
        model="P35_ROW",
        resolution="800x1280",
        clock_format="24h",
    )

    fake_dev = MagicMock()
    fake_dev.current_app.return_value = (PKG, ".Main")
    fake_dev.dump_xml.return_value = _xml_doc(
        _xnode(rid="hdr_home", text="Demo Home", bounds="[40,80][760,140]")
        + _xnode(rid="btn_place_order", text="Place Order", clickable=True, bounds="[40,360][760,440]")
    )
    fake_dev.dump_nodes.side_effect = lambda: parse_hierarchy(fake_dev.dump_xml())

    cfg_path = tmp_path / "config.yaml"
    pol_path = tmp_path / "policies.yaml"

    def _mk_sel(*a, **kw):
        m = MagicMock()
        m.ask.return_value = "auto_approved"
        return m

    def _mk_text(*a, **kw):
        m = MagicMock()
        m.ask.return_value = ""
        return m

    runner = CliRunner()
    with (
        patch("rocky_builder.cli.run_adb_doctor", return_value=fake_report),
        patch("rocky_builder.cli.AndroidDevice", return_value=fake_dev),
        patch("rocky_builder.interview.feature_review.questionary.select", side_effect=_mk_sel),
        patch("rocky_builder.interview.feature_review.questionary.text", side_effect=_mk_text),
    ):
        res = runner.invoke(
            app,
            [
                "discover",
                "--target",
                "192.168.1.251:5555",
                "--no-prompt",
                "--no-agent",
                "--config",
                str(cfg_path),
                "--policies",
                str(pol_path),
            ],
        )
    assert res.exit_code == 0, f"rocky discover crashed: {res.output}\n{res.exception}"
    assert (tmp_path / ".rocky-work" / PKG / "mcp_spec.md").is_file()
