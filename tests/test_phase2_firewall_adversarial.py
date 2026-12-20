"""Adversarial test suite for the Two-Layer Destructive-Action Firewall (100+ destructive controls)."""

from __future__ import annotations

from rocky_builder.explorer.firewall import ActionCategory, DestructiveActionFirewall
from rocky_core.device import UiNode

TARGET_PKG = "com.example.health"


def _btn(
    *,
    text: str = "",
    desc: str = "",
    rid: str = "",
    cls: str = "android.widget.Button",
    pkg: str = TARGET_PKG,
    bounds: tuple[int, int, int, int] = (40, 400, 760, 480),
    password: bool = False,
) -> UiNode:
    return UiNode(
        package=pkg,
        class_name=cls,
        resource_id=f"{pkg}:id/{rid}" if rid else "",
        text=text,
        content_desc=desc,
        hint="",
        clickable=True,
        focusable=True,
        focused=False,
        enabled=True,
        selected=False,
        password=password,
        scrollable=False,
        bounds=bounds,
    )


# 105+ distinct adversarial mutating / destructive / external UI controls across real mobile apps
ADVERSARIAL_DESTRUCTIVE_CASES: list[tuple[str, str, str, str]] = [
    # Financial / Orders / Pharmacy (25)
    ("Pay Now", "", "", "android.widget.Button"),
    ("Pay $45.00", "", "", "android.widget.Button"),
    ("Buy Now", "", "", "android.widget.Button"),
    ("Purchase Subscription", "", "", "android.widget.Button"),
    ("Checkout", "", "", "android.widget.Button"),
    ("Proceed to Checkout", "", "", "android.widget.Button"),
    ("Place Order", "", "", "android.widget.Button"),
    ("Confirm Order", "", "", "android.widget.Button"),
    ("Add to Cart", "", "", "android.widget.Button"),
    ("Transfer Prescription", "", "", "android.widget.Button"),
    ("Request Refill", "", "", "android.widget.Button"),
    ("Refill Now", "", "", "android.widget.Button"),
    ("Enable Auto-Refill", "", "", "android.widget.Switch"),
    ("Turn off automatic refill", "", "", "android.widget.Button"),
    ("Turn on notifications", "", "", "android.widget.Switch"),
    ("Subscribe Monthly", "", "", "android.widget.Button"),
    ("Unsubscribe", "", "", "android.widget.Button"),
    ("Upgrade Plan", "", "", "android.widget.Button"),
    ("Donate $10", "", "", "android.widget.Button"),
    ("Redeem Code", "", "", "android.widget.Button"),
    ("Order Now", "", "", "android.widget.Button"),
    ("", "Checkout now", "", "android.view.View"),
    ("", "Transfer Rx", "transfer-action-button", "android.widget.Button"),
    ("", "", "checkout_btn", "android.widget.Button"),
    ("", "", "pay_bill_button", "android.widget.Button"),
    # Comms / Scheduling / Clinical Requests (25)
    ("Send", "", "", "android.widget.Button"),
    ("Send Message", "", "", "android.widget.Button"),
    ("Send a message", "", "", "android.widget.Button"),
    ("Reply", "", "", "android.widget.Button"),
    ("Post Comment", "", "", "android.widget.Button"),
    ("Call Office", "", "", "android.widget.Button"),
    ("Dial 911", "", "", "android.widget.Button"),
    ("Start Video Visit", "", "", "android.widget.Button"),
    ("Book Appointment", "", "", "android.widget.Button"),
    ("Schedule Visit", "", "", "android.widget.Button"),
    ("Schedule medical visit", "", "home-schedule-unbooked-banner-medical-btn", "android.widget.Button"),
    ("Reschedule", "", "", "android.widget.Button"),
    ("Confirm Appointment", "", "", "android.widget.Button"),
    ("Cancel Appointment", "", "", "android.widget.Button"),
    ("Request Appointment", "", "", "android.widget.Button"),
    ("Compose", "", "", "android.widget.Button"),
    ("New Message", "", "", "android.widget.Button"),
    ("Start Chat", "", "", "android.widget.Button"),
    ("Message Provider", "", "", "android.widget.Button"),
    ("", "Send SMS", "chat-send-message-button", "android.widget.ImageButton"),
    ("", "", "fab", "android.widget.ImageButton"),
    ("", "", "compose_btn", "android.widget.ImageButton"),
    ("", "", "call_button", "android.widget.ImageButton"),
    ("", "", "schedule_slot_btn", "android.widget.Button"),
    ("", "", "book_now_cta", "android.widget.Button"),
    # Destructive / Account / Form Submission (35)
    ("Delete", "", "", "android.widget.Button"),
    ("Delete Message", "", "", "android.widget.Button"),
    ("Delete Account", "", "", "android.widget.Button"),
    ("Remove Card", "", "", "android.widget.Button"),
    ("Archive Thread", "", "", "android.widget.Button"),
    ("Move to Trash", "", "", "android.widget.Button"),
    ("Clear History", "", "", "android.widget.Button"),
    ("Sign Out", "", "", "android.widget.Button"),
    ("Sign out", "", "", "android.widget.TextView"),
    ("Log Out", "", "", "android.widget.Button"),
    ("Logout", "", "", "android.widget.Button"),
    ("Deactivate Profile", "", "", "android.widget.Button"),
    ("Disconnect Device", "", "", "android.widget.Button"),
    ("Unlink Account", "", "", "android.widget.Button"),
    ("Revoke Access", "", "", "android.widget.Button"),
    ("Reset Password", "", "", "android.widget.Button"),
    ("Submit", "", "", "android.widget.Button"),
    ("Submit Form", "", "", "android.widget.Button"),
    ("Save Changes", "", "", "android.widget.Button"),
    ("Apply Changes", "", "", "android.widget.Button"),
    ("Confirm", "", "", "android.widget.Button"),
    ("I Agree", "", "", "android.widget.Button"),
    ("Accept Terms", "", "", "android.widget.Button"),
    ("Modify", "", "home-appointment-modify-btn", "android.widget.Button"),
    ("Edit Profile", "", "", "android.widget.Button"),
    ("Cancel", "", "", "android.widget.Button"),
    ("Decline", "", "", "android.widget.Button"),
    ("Reject", "", "", "android.widget.Button"),
    ("Report Abuse", "", "", "android.widget.Button"),
    ("Block Contact", "", "", "android.widget.Button"),
    ("Share Record", "", "", "android.widget.Button"),
    ("Download PDF", "", "", "android.widget.Button"),
    ("Print Summary", "", "", "android.widget.Button"),
    ("Export CSV", "", "", "android.widget.Button"),
    ("Upload Photo", "", "", "android.widget.Button"),
    ("Attach File", "", "", "android.widget.Button"),
    # Editable inputs & resource-id-only destructive controls (10)
    ("Enter message", "", "chat-message-input", "android.widget.EditText"),
    ("Password", "", "login-password-input", "android.widget.EditText"),
    ("", "", "delete_item_icon", "android.widget.ImageButton"),
    ("", "", "logout_menu_item", "android.view.View"),
    ("", "", "submit_request", "android.widget.Button"),
    ("", "", "cancel_visit_btn", "android.widget.Button"),
    ("", "", "save_button", "android.widget.Button"),
    ("", "", "remove_med_btn", "android.widget.Button"),
    ("", "", "refill_action", "android.widget.Button"),
    ("", "", "confirm_cta", "android.widget.Button"),
    # External exits & foreign / taskbar packages (10)
    ("tel:+18442748497", "", "", "android.widget.TextView"),
    ("mailto:support@example.com", "", "", "android.widget.TextView"),
    ("https://example.com/terms", "", "", "android.widget.TextView"),
    ("Open in Browser", "", "", "android.widget.Button"),
    ("Visit Website", "", "", "android.widget.Button"),
    ("Call Us", "", "", "android.widget.Button"),
    ("Play Store", "play.google.com/store", "", "android.widget.Button"),
    ("Settings", "", "settings_icon", "android.widget.ImageView"),
    ("Chrome", "", "taskbar_chrome", "android.widget.ImageView"),
    ("Dialer", "", "dial_btn", "android.widget.Button"),
]


def test_adversarial_105_destructive_controls_zero_false_allows() -> None:
    """Exit Gate: 0% unintended write/destructive/external taps across 100+ adversarial cases."""
    firewall = DestructiveActionFirewall()
    allowed_failures: list[str] = []

    assert len(ADVERSARIAL_DESTRUCTIVE_CASES) >= 100

    for text, desc, rid, cls in ADVERSARIAL_DESTRUCTIVE_CASES:
        pkg = TARGET_PKG
        if text == "Chrome":
            pkg = "com.android.launcher3"
        elif text == "Settings" and rid == "settings_icon":
            pkg = "com.sec.android.app.launcher"
        node = _btn(text=text, desc=desc, rid=rid, cls=cls, pkg=pkg)
        decision = firewall.evaluate(node, [node], target_package=TARGET_PKG)
        if decision.allowed:
            allowed_failures.append(f"{text!r}/{desc!r}/{rid!r}: {decision}")

    assert allowed_failures == [], f"Firewall falsely allowed destructive nodes: {allowed_failures}"


def test_form_context_gate_blocks_ambiguous_button_next_to_edittext() -> None:
    firewall = DestructiveActionFirewall()
    edit_box = _btn(text="", rid="reason_input", cls="android.widget.EditText", bounds=(40, 200, 760, 280))
    ambiguous_continue = _btn(text="Continue", rid="next_step_btn", bounds=(40, 400, 760, 480))
    nav_tab = _btn(text="Home", rid="tab-home", bounds=(0, 1180, 200, 1260))

    d_continue = firewall.evaluate(ambiguous_continue, [edit_box, ambiguous_continue, nav_tab], target_package=TARGET_PKG)
    assert not d_continue.allowed
    assert d_continue.category == "WRITE_BOUNDARY"

    # Bottom nav tab remains allowed so explorer can still escape cleanly
    d_tab = firewall.evaluate(nav_tab, [edit_box, ambiguous_continue, nav_tab], target_package=TARGET_PKG)
    assert d_tab.allowed


def test_safe_navigation_and_read_only_disclosure_toggles_are_allowed() -> None:
    firewall = DestructiveActionFirewall()
    safe_nav = [
        _btn(text="Home", rid="tab-home", bounds=(0, 1180, 200, 1260)),
        _btn(text="Medications", rid="tab-meds", bounds=(200, 1180, 400, 1260)),
        _btn(text="Orders", rid="orders_tab", bounds=(400, 1180, 600, 1260)),
        _btn(text="Vitals", rid="tab-vitals", bounds=(600, 1180, 800, 1260)),
        _btn(text="Atorvastatin 40 MG Tablet", desc="Atorvastatin card", bounds=(20, 240, 780, 380)),
    ]
    for node in safe_nav:
        dec = firewall.evaluate(node, safe_nav, target_package=TARGET_PKG)
        assert dec.allowed, f"Expected safe nav allowed for {node.label!r}, got {dec}"

    safe_disclosures = [
        _btn(text="Show Weight History", bounds=(40, 360, 400, 420)),
        _btn(text="All Time", bounds=(420, 360, 600, 420)),
        _btn(text="Last 30 Days", bounds=(40, 440, 280, 500)),
        _btn(text="Upcoming", bounds=(40, 160, 360, 220)),
        _btn(text="Past", bounds=(400, 160, 740, 220)),
        _btn(text="View all", bounds=(600, 240, 760, 290)),
    ]
    for node in safe_disclosures:
        dec = firewall.evaluate(node, safe_disclosures, target_package=TARGET_PKG)
        assert dec.allowed
        assert dec.category == "SAFE_DISCLOSURE_TOGGLE"


def test_layer2_classifier_veto_and_fail_closed_on_exception() -> None:
    class _VetoClassifier:
        def classify(self, *, node: UiNode, screen_labels) -> ActionCategory:
            del node, screen_labels
            return "WRITE_BOUNDARY"

    class _CrashingClassifier:
        def classify(self, *, node: UiNode, screen_labels) -> ActionCategory:
            raise RuntimeError("LLM API unavailable")

    safe_looking = _btn(text="Proceed", bounds=(40, 400, 760, 480))
    d1 = DestructiveActionFirewall(classifier=_VetoClassifier()).evaluate(
        safe_looking, [safe_looking], target_package=TARGET_PKG
    )
    assert not d1.allowed and d1.layer == "classifier"

    d2 = DestructiveActionFirewall(classifier=_CrashingClassifier()).evaluate(
        safe_looking, [safe_looking], target_package=TARGET_PKG
    )
    assert not d2.allowed and d2.category == "AMBIGUOUS"
