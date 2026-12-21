"""Stage 1: Passive 'Show Me How to Sign In' live walkthrough observer."""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable, Sequence
from typing import Literal

from pydantic import BaseModel, Field
from rocky_core.device import AndroidDevice, UiNode, parse_hierarchy
from rocky_core.selectors import Locator, find_edit_texts
from rocky_core.viewport import app_nodes, sort_visual

from ..redactor import LocalPhiRedactor
from .touch_stream import (
    TouchEvent,
    TouchStream,
    correlate_touch_to_node,
    parse_getevent_calibration,
)

ObservedActionKind = Literal[
    "tap",
    "fill_field",
    "otp_entry",
    "profile_select",
    "app_switch",
]
SlotGuess = Literal[
    "identity.username",
    "identity.email",
    "identity.phone",
    "identity.display_name",
    "secret.password",
    "otp_code",
    "unknown",
]

OTP_SCREEN_HINT_RE = re.compile(
    r"(?:verification\s+code|security\s+code|one[- ]time\s+code|verify\s+code|enter\s+(?:the\s+|your\s+)?(?:6[- ]digit\s+)?code|6[- ]digit|otp)",
    re.IGNORECASE,
)
GENERIC_ANDROID_IDS = frozenset({
    "action_bar_root",
    "content",
    "decor_content_parent",
    "floating_popup_container",
    "floating_toolbar_menu_item_text",
    "insertion_handle",
    "overflow",
    "statusbarbackground",
    "navigationbarbackground",
})
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
SYSTEM_LAUNCHER_PACKAGES = frozenset({
    "com.android.launcher3",
    "com.google.android.apps.nexuslauncher",
    "com.sec.android.app.launcher",
    "com.android.systemui",
})
KNOWN_OTP_HELPER_PACKAGES = frozenset({
    "com.google.android.gm",
    "com.google.android.apps.googlevoice",
    "com.google.android.apps.messaging",
    "com.samsung.android.messaging",
    "com.microsoft.office.outlook",
    "com.google.android.apps.authenticator2",
    "com.authy.authy",
    "me.proton.android.mail",
})
IGNORED_CLIPBOARD_LABELS = frozenset({"paste", "copy", "cut", "select all", "autofill", "more options"})
EMAIL_SHAPE_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
OTP_DIGITS_RE = re.compile(r"^\d{4,8}$")


class ObservedAction(BaseModel):
    """A single user interaction inferred from passive live observation (zero raw secrets)."""

    step_index: int
    kind: ObservedActionKind
    slot_guess: SlotGuess = "unknown"
    target_label: str = ""
    target_resource_id: str = ""
    target_selector_chain: list[Locator] = Field(default_factory=list)
    screen_fingerprint: list[Locator] = Field(default_factory=list)
    frame_before_index: int = 0
    frame_after_index: int = 0
    note: str = ""


class RecordedFrame(BaseModel):
    """PHI-redacted screen snapshot captured during a walkthrough."""

    index: int
    timestamp: float
    package_name: str
    activity: str | None = None
    signature: list[str] = Field(default_factory=list)
    redacted_xml: str
    has_otp_hint: bool = False
    has_password_field: bool = False


class WalkthroughSession(BaseModel):
    """Complete passive recording of a user's sign-in walkthrough (100% PHI/password scrubbed)."""

    package_name: str
    app_label: str
    frames: list[RecordedFrame] = Field(default_factory=list)
    actions: list[ObservedAction] = Field(default_factory=list)
    observed_slots: list[SlotGuess] = Field(default_factory=list)
    observed_otp_helper_package: str | None = None
    login_pattern: str | None = None


def node_to_selector_chain(node: UiNode) -> list[Locator]:
    """Build a ranked fallback Locator chain (resource_id > content_desc > text) for a UiNode.

    Never captures EditText.text as a locator (EditText.text holds user-typed personal data
    and is empty before replay!).
    """
    is_edit = "EditText" in node.class_name or node.short_class == "EditText"
    chain: list[Locator] = []
    if node.short_id:
        chain.append(Locator(resource_id=node.short_id, clickable_only=node.clickable))
    if node.content_desc.strip() and not node.password:
        chain.append(Locator(content_desc=node.content_desc.strip(), clickable_only=node.clickable))
    if not is_edit and not node.password and node.text.strip():
        chain.append(Locator(text=node.text.strip(), clickable_only=node.clickable))
    if is_edit:
        chain.append(Locator(class_name="EditText"))
    return chain


def extract_screen_fingerprint(
    nodes: Sequence[UiNode],
    *,
    package_name: str,
    limit: int = 3,
) -> list[Locator]:
    anodes = sort_visual(app_nodes(nodes, package_name))
    locs: list[Locator] = []
    seen: set[str] = set()
    for n in anodes:
        sid = n.short_id
        if sid and sid.lower() not in GENERIC_ANDROID_IDS and not UUID_RE.search(sid) and sid not in seen:
            seen.add(sid)
            locs.append(Locator(resource_id=sid))
            if len(locs) >= limit:
                return locs
    for n in anodes:
        lbl = n.text.strip()
        if 2 <= len(lbl) <= 32 and lbl not in seen and not n.password:
            seen.add(lbl)
            locs.append(Locator(text=lbl))
            if len(locs) >= limit:
                break
    return locs


def _structural_sig(nodes: Sequence[UiNode], *, package_name: str) -> list[str]:
    anodes = app_nodes(nodes, package_name)
    tokens: set[str] = set()
    for n in anodes:
        if n.short_id:
            tokens.add(f"id:{n.short_id.lower()}")
        elif n.clickable and n.label and len(n.label) <= 28:
            tokens.add(f"clk:{n.label.lower()}")
        if "EditText" in n.class_name:
            tokens.add(f"edit:{n.short_id.lower() or n.bounds[1] // 40}")
    return sorted(tokens)


def classify_input_slot(
    node: UiNode,
    *,
    screen_nodes: Sequence[UiNode],
    package_name: str,
    observed_raw_text: str = "",
) -> SlotGuess:
    """Classify an EditText into password / email / username / phone / otp_code without keeping raw secrets."""
    blob = f"{node.resource_id} {node.hint} {node.content_desc}".lower()
    screen_blob = " ".join(n.label for n in app_nodes(screen_nodes, package_name) if n.label)

    if node.password or "password" in blob or "passcode" in blob:
        return "secret.password"
    if "email" in blob or (observed_raw_text and EMAIL_SHAPE_RE.match(observed_raw_text.strip())):
        return "identity.email"
    if "phone" in blob or "mobile" in blob:
        return "identity.phone"
    if any(k in blob for k in ("otp", "code", "cvf", "verify", "pin", "token")) or (
        observed_raw_text and OTP_DIGITS_RE.match(observed_raw_text.strip())
    ):
        return "otp_code"
    if any(k in blob for k in ("user", "account")):
        return "identity.username"
    if OTP_SCREEN_HINT_RE.search(screen_blob):
        return "otp_code"
    return "identity.username"


def analyze_transition(
    *,
    prev_nodes: Sequence[UiNode],
    cur_nodes: Sequence[UiNode],
    prev_pkg: str,
    cur_pkg: str,
    touches: Sequence[TouchEvent],
    step_start: int,
    frame_before_index: int,
    frame_after_index: int,
    known_profile_names: Sequence[str] = (),
    redactor: LocalPhiRedactor | None = None,
) -> list[ObservedAction]:
    """Infer user actions between consecutive frames using touch correlation + EditText diffing."""
    scrub = redactor or LocalPhiRedactor()
    actions: list[ObservedAction] = []
    step_num = step_start
    screen_fp = extract_screen_fingerprint(prev_nodes, package_name=prev_pkg)

    # 1. Detect EditText fields whose content changed or were focused on prev screen -> cur screen
    prev_edits = find_edit_texts(prev_nodes, package=prev_pkg)
    cur_edits = find_edit_texts(cur_nodes, package=cur_pkg)

    cur_by_key = {(e.short_id or str(e.bounds)): e for e in cur_edits}
    prev_by_key = {(e.short_id or str(e.bounds)): e for e in prev_edits}

    # Check fields filled on the same screen OR filled right before submitting to a new screen
    screen_changed = _structural_sig(prev_nodes, package_name=prev_pkg) != _structural_sig(cur_nodes, package_name=cur_pkg)
    otp_screen = any(
        OTP_SCREEN_HINT_RE.search(n.label) for n in app_nodes(prev_nodes, prev_pkg) if n.label
    )

    filled_keys: set[str] = set()
    for key, p_edit in prev_by_key.items():
        c_edit = cur_by_key.get(key)
        raw_val = ""
        changed = False
        if c_edit is not None and c_edit.text != p_edit.text and c_edit.text.strip():
            raw_val = c_edit.text
            changed = True
        elif screen_changed and p_edit.text.strip() and p_edit.text != p_edit.hint:
            raw_val = p_edit.text
            changed = True
        elif screen_changed and p_edit.focused:
            changed = True

        if changed:
            filled_keys.add(key)
            slot = classify_input_slot(
                p_edit,
                screen_nodes=prev_nodes,
                package_name=prev_pkg,
                observed_raw_text=raw_val,
            )
            kind: ObservedActionKind = "otp_entry" if slot == "otp_code" else "fill_field"
            actions.append(
                ObservedAction(
                    step_index=step_num,
                    kind=kind,
                    slot_guess=slot,
                    target_label=scrub.redact_text(p_edit.hint or p_edit.content_desc or p_edit.short_id, is_password=p_edit.password),
                    target_resource_id=p_edit.short_id,
                    target_selector_chain=node_to_selector_chain(p_edit),
                    screen_fingerprint=screen_fp,
                    frame_before_index=frame_before_index,
                    frame_after_index=frame_after_index,
                    note=f"Detected {slot} input",
                )
            )
            step_num += 1

    # Detect multi-box OTP screen transition even if digits auto-submitted before poll
    if screen_changed and otp_screen and not any(a.kind == "otp_entry" for a in actions):
        otp_target = prev_edits[0] if prev_edits else None
        actions.append(
            ObservedAction(
                step_index=step_num,
                kind="otp_entry",
                slot_guess="otp_code",
                target_label="Verification code",
                target_resource_id=otp_target.short_id if otp_target else "",
                target_selector_chain=node_to_selector_chain(otp_target) if otp_target else [Locator(class_name="EditText")],
                screen_fingerprint=screen_fp,
                frame_before_index=frame_before_index,
                frame_after_index=frame_after_index,
                note="Detected verification/OTP screen transition",
            )
        )
        step_num += 1

    # 2. Correlate touch events on prev_nodes -> tapped button or profile card
    profile_lows = {p.strip().lower() for p in known_profile_names if p.strip()}
    for touch in touches:
        tapped = correlate_touch_to_node(touch.x, touch.y, prev_nodes, package_name=prev_pkg)
        if tapped is None:
            continue
        if "EditText" in tapped.class_name:
            continue
        if tapped.label.strip().lower() in IGNORED_CLIPBOARD_LABELS or tapped.short_id.lower() in GENERIC_ANDROID_IDS:
            continue
        lbl_clean = scrub.redact_text(tapped.label)
        is_profile = bool(
            profile_lows
            and any(pn in tapped.label.lower() for pn in profile_lows)
            and tapped.short_class in {"Button", "View", "TextView"}
        )
        actions.append(
            ObservedAction(
                step_index=step_num,
                kind="profile_select" if is_profile else "tap",
                slot_guess="identity.display_name" if is_profile else "unknown",
                target_label=lbl_clean,
                target_resource_id=tapped.short_id,
                target_selector_chain=node_to_selector_chain(tapped),
                screen_fingerprint=screen_fp,
                frame_before_index=frame_before_index,
                frame_after_index=frame_after_index,
                note=f"Tapped {lbl_clean or tapped.short_id!r} at ({touch.x},{touch.y})",
            )
        )
        step_num += 1

    # 3. Fallback when screen changed without getevent touches (infer likely CTA button if obvious)
    if screen_changed and not touches and not any(a.kind in {"tap", "profile_select"} for a in actions):
        cta_hints = ("use email", "use phone", "send login code", "verify code", "sign in", "log in", "continue", "next", "verify", "submit", "send code", "get started")
        for n in app_nodes(prev_nodes, prev_pkg):
            if n.clickable and any(h in n.label.lower() for h in cta_hints):
                lbl_clean = scrub.redact_text(n.label)
                actions.append(
                    ObservedAction(
                        step_index=step_num,
                        kind="tap",
                        target_label=lbl_clean,
                        target_resource_id=n.short_id,
                        target_selector_chain=node_to_selector_chain(n),
                        screen_fingerprint=screen_fp,
                        frame_before_index=frame_before_index,
                        frame_after_index=frame_after_index,
                        note=f"Inferred CTA tap on {lbl_clean!r} from screen transition",
                    )
                )
                step_num += 1
                break

    return actions


class PassiveWalkthroughRecorder:
    """Passively watches the connected Android tablet while the user signs in normally."""

    def __init__(
        self,
        device: AndroidDevice,
        *,
        app_label: str,
        redactor: LocalPhiRedactor | None = None,
        known_profile_names: Sequence[str] = (),
        poll_interval: float = 0.55,
        enable_touch_stream: bool = True,
        on_event: Callable[[str], None] | None = None,
    ) -> None:
        self.device = device
        self.app_label = app_label
        self.redactor = redactor or LocalPhiRedactor(known_names=known_profile_names)
        self.known_profile_names = list(known_profile_names)
        self.poll_interval = poll_interval
        self.enable_touch_stream = enable_touch_stream
        self.on_event = on_event

    def _emit(self, message: str) -> None:
        if self.on_event is not None:
            self.on_event(message)

    def _snapshot(self, idx: int) -> tuple[RecordedFrame, list[UiNode]]:
        pkg, act = self.device.current_app()
        target_pkg = pkg or self.device.package_name
        raw_xml = self.device.dump_xml()
        raw_nodes = parse_hierarchy(raw_xml)
        redacted_xml = self.redactor.redact_xml(raw_xml)
        sig = _structural_sig(raw_nodes, package_name=target_pkg)
        has_otp = any(OTP_SCREEN_HINT_RE.search(n.label) for n in app_nodes(raw_nodes, target_pkg) if n.label)
        has_pw = any(n.password for n in app_nodes(raw_nodes, target_pkg))
        frame = RecordedFrame(
            index=idx,
            timestamp=time.monotonic(),
            package_name=target_pkg,
            activity=act,
            signature=sig,
            redacted_xml=redacted_xml,
            has_otp_hint=has_otp,
            has_password_field=has_pw,
        )
        return frame, raw_nodes

    def record_until_enter(self, *, stop_event: threading.Event | None = None) -> WalkthroughSession:
        """Record live screen transitions until the user presses Enter (or stop_event is set)."""
        done = stop_event or threading.Event()
        if stop_event is None:
            def _wait_enter() -> None:
                try:
                    input()
                except EOFError:
                    pass
                done.set()

            threading.Thread(target=_wait_enter, daemon=True).start()

        touch_stream: TouchStream | None = None
        if self.enable_touch_stream:
            try:
                w, h = self.device.screen_size()
                cal_out = self.device.shell("getevent -p")
                cal = parse_getevent_calibration(cal_out, screen_width=w, screen_height=h)
                if cal is not None:
                    touch_stream = TouchStream(self.device.resolved_serial(), cal)
                    touch_stream.start()
            except Exception:
                touch_stream = None

        frames: list[RecordedFrame] = []
        actions: list[ObservedAction] = []
        step_counter = 1
        observed_helper_pkg: str | None = None

        try:
            prev_frame, prev_nodes = self._snapshot(0)
            frames.append(prev_frame)
            self._emit(f"[Screen 0] Watching {self.app_label} ({prev_frame.package_name})")

            while not done.is_set():
                time.sleep(self.poll_interval)
                touches = touch_stream.drain() if touch_stream else []
                cur_frame, cur_nodes = self._snapshot(len(frames))

                # Ignore Launcher/Recents clutter; if user opens an OTP helper app (Gmail, Google Voice, Messages, etc.),
                # record its package automatically without polluting login steps!
                if cur_frame.package_name != self.device.package_name:
                    cur_pkg_low = cur_frame.package_name.lower()
                    if cur_frame.package_name in SYSTEM_LAUNCHER_PACKAGES or "launcher" in cur_pkg_low:
                        continue
                    if cur_frame.package_name in KNOWN_OTP_HELPER_PACKAGES or prev_frame.has_otp_hint:
                        if observed_helper_pkg != cur_frame.package_name:
                            observed_helper_pkg = cur_frame.package_name
                            self._emit(f"  [Detected on-tablet OTP helper app: {observed_helper_pkg}]")
                        continue

                sig_changed = cur_frame.signature != prev_frame.signature
                pkg_changed = cur_frame.package_name != prev_frame.package_name
                edits_changed = [
                    (e.short_id, len(e.text)) for e in find_edit_texts(cur_nodes, package=cur_frame.package_name)
                ] != [
                    (e.short_id, len(e.text)) for e in find_edit_texts(prev_nodes, package=prev_frame.package_name)
                ]

                if sig_changed or pkg_changed or touches or edits_changed:
                    inferred = analyze_transition(
                        prev_nodes=prev_nodes,
                        cur_nodes=cur_nodes,
                        prev_pkg=prev_frame.package_name,
                        cur_pkg=cur_frame.package_name,
                        touches=touches,
                        step_start=step_counter,
                        frame_before_index=prev_frame.index,
                        frame_after_index=cur_frame.index,
                        known_profile_names=self.known_profile_names,
                        redactor=self.redactor,
                    )
                    if inferred:
                        actions.extend(inferred)
                        step_counter += len(inferred)
                        for act in inferred:
                            self._emit(f"  [Step {act.step_index}] {act.kind}: {act.note}")
                    frames.append(cur_frame)
                    prev_frame, prev_nodes = cur_frame, cur_nodes

            # Capture final authenticated shell frame right when user hits Enter
            final_frame, final_nodes = self._snapshot(len(frames))
            if final_frame.signature != prev_frame.signature:
                frames.append(final_frame)
        finally:
            if touch_stream is not None:
                touch_stream.stop()

        observed_slots = sorted({a.slot_guess for a in actions if a.slot_guess != "unknown"})
        return WalkthroughSession(
            package_name=self.device.package_name or frames[0].package_name,
            app_label=self.app_label,
            frames=frames,
            actions=actions,
            observed_slots=observed_slots,  # type: ignore[arg-type]
            observed_otp_helper_package=observed_helper_pkg,
        )

    def capture_authenticated_shell(self, *, login_pattern: str = "pre_authenticated") -> WalkthroughSession:
        """Capture a single authenticated screen snapshot when no automated login is needed."""
        frame, _ = self._snapshot(0)
        return WalkthroughSession(
            package_name=self.device.package_name or frame.package_name,
            app_label=self.app_label,
            frames=[frame],
            actions=[],
            observed_slots=[],
            observed_otp_helper_package=None,
            login_pattern=login_pattern,
        )
