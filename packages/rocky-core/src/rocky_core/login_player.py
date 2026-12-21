"""Replay engine for compiled `login_recipe.yaml` files (with HITL pause on CAPTCHA/biometrics)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from datetime import datetime

from .device import AndroidDevice, UiNode
from .lock import DeviceLock
from .login_recipe import FieldFillSpec, LoginRecipe, LoginStep
from .models import LoginResult
from .otp import (
    AndroidNotificationOtpProvider,
    GmailOtpProvider,
    GoogleVoiceOtpProvider,
    OnTabletOtpProvider,
    OtpFetchError,
    OtpProvider,
    TotpOtpProvider,
)
from .profiles import ResolvedAppRuntime, RockyUserConfig, resolve_app_runtime
from .secrets import SecretStore
from .selectors import Locator, SelectorChain, find_by_label, find_edit_texts
from .viewport import app_nodes, sort_visual

logger = logging.getLogger("rocky.login_player")

CAPTCHA_OR_BIOMETRIC_HINTS: tuple[str, ...] = (
    "i'm not a robot",
    "verify you are human",
    "captcha",
    "recaptcha",
    "biometric",
    "fingerprint",
    "face unlock",
    "passkey",
    "confirm your screen lock",
)


def _matches_any(locators: Sequence[Locator], nodes: Sequence[UiNode], *, package_name: str) -> bool:
    if not locators:
        return False
    return any(loc.match(nodes, package=package_name) is not None for loc in locators)


def _resolve_chain(
    name: str,
    locators: Sequence[Locator],
    nodes: Sequence[UiNode],
    *,
    package_name: str,
) -> UiNode | None:
    if not locators:
        return None
    chain = SelectorChain(name=name, candidates=list(locators))
    return chain.resolve(nodes, package=package_name)


def _has_hitl_gate(nodes: Sequence[UiNode], *, package_name: str) -> str | None:
    for n in app_nodes(nodes, package_name):
        low = n.label.lower()
        for hint in CAPTCHA_OR_BIOMETRIC_HINTS:
            if hint in low:
                return n.label
    return None


def _resolve_field_value(spec: FieldFillSpec, runtime: ResolvedAppRuntime) -> str | None:
    if spec.slot == "identity.username":
        return runtime.username or runtime.email
    if spec.slot == "identity.email":
        return runtime.email or runtime.username
    if spec.slot == "identity.display_name":
        return runtime.display_name
    if spec.slot == "identity.phone":
        return str(runtime.defaults.get("phone") or "") or None
    if spec.slot == "secret.password":
        return runtime.password
    if spec.slot == "literal":
        return spec.literal_value
    return None


def _enter_otp_code(
    device: AndroidDevice,
    nodes: Sequence[UiNode],
    step: LoginStep,
    code: str,
    *,
    package_name: str,
) -> None:
    edits = sort_visual(find_edit_texts(nodes, package=package_name))
    # Handle split 6-box OTP inputs as well as single 6-digit EditText
    if len(edits) == len(code) and len(code) >= 4:
        for box, digit in zip(edits, code):
            device.set_field_text(box, digit, clear_first=False)
    else:
        target = _resolve_chain(f"otp_input_{step.step}", step.selector_chain, nodes, package_name=package_name)
        if target is None and edits:
            target = edits[0]
        if target is None:
            raise RuntimeError("Could not locate OTP input field on verification screen.")
        device.set_field_text(target, code, clear_first=True)

    time.sleep(0.5)
    after_nodes = device.dump_nodes()
    submit = _resolve_chain(
        f"otp_submit_{step.step}",
        step.submit_selector_chain,
        after_nodes,
        package_name=package_name,
    )
    if submit is not None:
        device.tap_node(submit, pause=1.5)
    else:
        device.press_enter(pause=1.5)


class LoginPlayer:
    """Executes a compiled `LoginRecipe` safely under DeviceLock."""

    def __init__(
        self,
        device: AndroidDevice,
        recipe: LoginRecipe,
        *,
        user_config: RockyUserConfig | None = None,
        secret_store: SecretStore | None = None,
        otp_provider: OtpProvider | None = None,
        on_progress: Callable[[str], None] | None = None,
    ) -> None:
        self.device = device
        self.recipe = recipe
        self.user_config = user_config or RockyUserConfig.load()
        self.secret_store = secret_store or SecretStore()
        self.otp_provider = otp_provider
        self.on_progress = on_progress

    def _emit(self, msg: str) -> None:
        if self.on_progress is not None:
            self.on_progress(msg)

    def _build_otp_provider(self, step: LoginStep, runtime: ResolvedAppRuntime) -> OtpProvider | None:
        if self.otp_provider is not None:
            return self.otp_provider
        if step.otp_kind == "manual":
            return None

        ch = runtime.otp_channel
        helper_pkg = (
            step.otp_helper_package
            or self.recipe.otp_helper_package
            or (ch.helper_package if ch and ch.type == "tablet_app" else None)
        )
        if helper_pkg and (step.otp_kind == "tablet_app" or (ch is not None and ch.type == "tablet_app") or ch is None):
            hints = [h for h in (step.otp_sender_hint, self.recipe.app_label) if h]
            return OnTabletOtpProvider(
                self.device,
                helper_package=helper_pkg,
                target_package=self.recipe.package_name,
                keyword_hints=hints,
                on_progress=self.on_progress,
            )

        if ch is None or ch.type == "manual":
            return None
        if ch.type == "gmail_oauth":
            query = f'from:{step.otp_sender_hint} "code"' if step.otp_sender_hint else '"verification code" OR "login code"'
            return GmailOtpProvider(
                sender_query=query,
                token_path=ch.token_path or "~/.google-mcp/tokens/bradree13.json",
                to_email=ch.email or runtime.email,
            )
        if ch.type == "android_notification":
            hints = (step.otp_sender_hint,) if step.otp_sender_hint else ()
            return AndroidNotificationOtpProvider(self.device, keyword_hints=hints)
        if ch.type == "totp" and ch.secret_ref:
            seed = self.secret_store.resolve(ch.secret_ref)
            if seed:
                return TotpOtpProvider(seed)
        if ch.type in {"rocky_bridge_sms", "google_voice_mcp"}:
            senders = (step.otp_sender_hint,) if step.otp_sender_hint else ()
            return GoogleVoiceOtpProvider(
                allowed_senders=senders,
                stdio_command=ch.mcp_command,
                stdio_args=ch.mcp_args,
                stdio_env=ch.mcp_env,
                device_serial=self.device.serial,
            )
        return None

    async def replay(
        self,
        *,
        auto_fetch_otp: bool = True,
        acquire_lock: bool = True,
        step_timeout: float = 15.0,
    ) -> LoginResult:
        """Execute login_recipe.yaml step by step until authenticated_shell is reached."""
        if acquire_lock:
            lock = DeviceLock(self.device.resolved_serial())
            with lock.acquire(owner=f"login:{self.recipe.slug}", timeout=60.0):
                return await self._replay_unlocked(
                    auto_fetch_otp=auto_fetch_otp,
                    step_timeout=step_timeout,
                )
        return await self._replay_unlocked(
            auto_fetch_otp=auto_fetch_otp,
            step_timeout=step_timeout,
        )

    async def _replay_unlocked(
        self,
        *,
        auto_fetch_otp: bool,
        step_timeout: float,
    ) -> LoginResult:
        pkg = self.recipe.package_name
        self.device.wake_screen()
        if self.device.is_locked():
            return LoginResult(
                status="device_locked",
                message="Connected Android tablet is locked.",
                detected_screen="device_locked",
                recovery_hint="Unlock the tablet screen and retry login.",
            )

        otp_kind_pref = "none"
        for st in self.recipe.steps:
            if st.action == "otp_verify" and st.otp_kind in {"email", "sms"}:
                otp_kind_pref = st.otp_kind
                break

        runtime = resolve_app_runtime(
            app_slug=self.recipe.slug,
            package_name=pkg,
            preferred_otp_kind=otp_kind_pref,  # type: ignore[arg-type]
            user_config=self.user_config,
            secret_store=self.secret_store,
        )

        # Launch app or deep link if not already foregrounded
        cur_pkg, _ = self.device.current_app()
        if cur_pkg != pkg:
            if self.recipe.entry_intent_url:
                self.device.open_url(self.recipe.entry_intent_url, pkg, wait=2.2)
            else:
                self.device.launch_app(pkg, stop_first=False, wait=1.8)

        self.device.dismiss_autofill_dialog()
        nodes = self.device.dump_nodes()
        if _matches_any(self.recipe.authenticated_shell, nodes, package_name=pkg):
            return LoginResult(
                status="already_logged_in",
                message=f"Already signed into {self.recipe.app_label}.",
                detected_screen="authenticated_shell",
                user=runtime.display_name or runtime.username,
                signed_in_user=runtime.display_name or runtime.username,
                otp_source="not_required",
            )

        otp_source_used: str | None = None
        if hasattr(self.device, "tablet_epoch_seconds"):
            login_started_at = datetime.fromtimestamp(self.device.tablet_epoch_seconds()).astimezone()
        else:
            login_started_at = datetime.now().astimezone()
        otp_requested_at = login_started_at

        for step in self.recipe.steps:
            self.device.dismiss_autofill_dialog()
            nodes = self.device.dump_nodes()

            if _matches_any(self.recipe.authenticated_shell, nodes, package_name=pkg):
                return LoginResult(
                    status="logged_in",
                    message=f"Signed into {self.recipe.app_label}.",
                    detected_screen="authenticated_shell",
                    user=runtime.display_name or runtime.username,
                    signed_in_user=runtime.display_name or runtime.username,
                    otp_source=otp_source_used or "not_required",
                )

            hitl = _has_hitl_gate(nodes, package_name=pkg)
            if hitl is not None:
                return LoginResult(
                    status="manual_action_required",
                    message=f"Encountered human verification gate ({hitl!r}); pausing cleanly.",
                    detected_screen="hitl_gate",
                    recovery_hint="Complete the CAPTCHA or biometric prompt directly on the tablet, then retry.",
                )

            # Skip steps whose precondition screen isn't currently active (supports returning sessions)
            if step.when_screen_has and not _matches_any(step.when_screen_has, nodes, package_name=pkg):
                continue

            self._emit(f"[Step {step.step}] {step.action} ({step.note or step.otp_kind})")
            if step.action == "open_url" and step.url:
                self.device.open_url(step.url, pkg, wait=2.2)

            elif step.action == "tap":
                target = _resolve_chain(f"step_{step.step}_tap", step.selector_chain, nodes, package_name=pkg)
                if target is None:
                    return LoginResult(
                        status="error",
                        message=f"Login step {step.step} could not find tap target.",
                        detected_screen="unknown",
                        recovery_hint=f"Run `rocky watch-login --slug {self.recipe.slug}` to refresh login_recipe.yaml.",
                    )
                self.device.tap_node(target, pause=1.4)

            elif step.action == "profile_select":
                target = _resolve_chain(f"step_{step.step}_profile", step.selector_chain, nodes, package_name=pkg)
                if target is None and runtime.display_name:
                    target = find_by_label(nodes, (runtime.display_name,), clickable_only=True, package=pkg)
                if target is None:
                    return LoginResult(
                        status="error",
                        message=f"Could not find profile '{runtime.display_name}' on profile picker.",
                        detected_screen="profile_picker",
                        recovery_hint="Verify identity display_name in ~/.config/rocky/config.yaml.",
                    )
                if hasattr(self.device, "tablet_epoch_seconds"):
                    now_tablet = datetime.fromtimestamp(self.device.tablet_epoch_seconds()).astimezone()
                else:
                    now_tablet = datetime.now().astimezone()
                otp_requested_at = max(login_started_at, now_tablet)
                self.device.tap_node(target, pause=1.5)

            elif step.action == "fill_and_submit":
                for idx, field_spec in enumerate(step.fields):
                    val = _resolve_field_value(field_spec, runtime)
                    if not val:
                        return LoginResult(
                            status="error",
                            message=f"Missing credential value for slot '{field_spec.slot}' on step {step.step}.",
                            detected_screen="login_form",
                            recovery_hint="Configure identity/password in ~/.config/rocky/config.yaml & Rocky vault.",
                        )
                    f_node = _resolve_chain(
                        f"step_{step.step}_field_{idx}",
                        field_spec.selector_chain,
                        nodes,
                        package_name=pkg,
                    )
                    if f_node is None:
                        return LoginResult(
                            status="error",
                            message=f"Could not locate input box for '{field_spec.slot}' on step {step.step}.",
                            detected_screen="login_form",
                            recovery_hint=f"Re-record login via `rocky watch-login --slug {self.recipe.slug}`.",
                        )
                    self.device.set_field_text(f_node, val, clear_first=True)
                    nodes = self.device.dump_nodes()

                otp_requested_at = datetime.now()
                submit = _resolve_chain(
                    f"step_{step.step}_submit",
                    step.submit_selector_chain,
                    nodes,
                    package_name=pkg,
                )
                if submit is not None:
                    self.device.tap_node(submit, pause=1.8)
                else:
                    self.device.press_enter(pause=1.8)

            elif step.action == "otp_verify":
                provider = self._build_otp_provider(step, runtime) if auto_fetch_otp else None
                if provider is None:
                    return LoginResult(
                        status="awaiting_verification_code",
                        message=f"{self.recipe.app_label} is waiting for a verification code.",
                        detected_screen="otp_entry",
                        user=runtime.display_name or runtime.username,
                        recovery_hint="Call submit_verification_code(code) to complete login.",
                    )
                self._emit(f"  Waiting for {step.otp_kind} verification code (timeout {runtime.otp_timeout_seconds}s)...")
                try:
                    otp = await provider.wait_for_code(
                        requested_at=otp_requested_at,
                        timeout_seconds=runtime.otp_timeout_seconds,
                    )
                except OtpFetchError as exc:
                    return LoginResult(
                        status="awaiting_verification_code",
                        message=f"Automatic OTP retrieval failed ({exc}).",
                        detected_screen="otp_entry",
                        user=runtime.display_name or runtime.username,
                        recovery_hint="Call submit_verification_code(code) manually.",
                    )
                # Ensure foreground returned to target app after same-device OTP fetch
                cur_after, _ = self.device.current_app()
                if cur_after != pkg:
                    self.device.launch_app(pkg, stop_first=False, wait=1.5)
                otp_nodes = self.device.dump_nodes()
                _enter_otp_code(self.device, otp_nodes, step, otp.code, package_name=pkg)
                otp_source_used = otp.source

            elif step.action == "wait_hitl":
                return LoginResult(
                    status="manual_action_required",
                    message=step.note or "Manual sign-in confirmation required on the tablet.",
                    detected_screen="hitl_gate",
                    recovery_hint="Complete sign-in on the tablet and retry.",
                )

            # Brief settle wait between steps
            deadline = time.monotonic() + min(step_timeout, 5.0)
            while time.monotonic() < deadline:
                cur_nodes = self.device.dump_nodes()
                if _matches_any(self.recipe.authenticated_shell, cur_nodes, package_name=pkg):
                    return LoginResult(
                        status="logged_in",
                        message=f"Signed into {self.recipe.app_label}.",
                        detected_screen="authenticated_shell",
                        user=runtime.display_name or runtime.username,
                        signed_in_user=runtime.display_name or runtime.username,
                        otp_source=otp_source_used or "not_required",
                    )
                time.sleep(0.4)

        final_nodes = self.device.dump_nodes()
        if _matches_any(self.recipe.authenticated_shell, final_nodes, package_name=pkg):
            return LoginResult(
                status="logged_in",
                message=f"Signed into {self.recipe.app_label}.",
                detected_screen="authenticated_shell",
                user=runtime.display_name or runtime.username,
                signed_in_user=runtime.display_name or runtime.username,
                otp_source=otp_source_used or "not_required",
            )

        return LoginResult(
            status="error",
            message=f"Finished login recipe steps for {self.recipe.app_label}, but authenticated shell was not detected.",
            detected_screen="unknown",
            recovery_hint=f"Inspect screen or re-record login with `rocky watch-login --slug {self.recipe.slug}`.",
        )
