"""Stage 2: Guided 2-keypress Identity, Auth & Deep-Link Interview + Live Trace Recorder."""

from __future__ import annotations

import time
from typing import Literal

import questionary
from pydantic import BaseModel, Field
from rocky_core.device import AndroidDevice
from rocky_core.profiles import RockyUserConfig
from rocky_core.secrets import SecretStore
from rocky_core.selectors import Locator
from rocky_core.viewport import app_nodes, sort_visual

from .explorer.redactor import LocalPhiRedactor
from .profiler import AppProfile, classify_initial_screen

AuthArchetype = Literal[
    "pre_authenticated",
    "email_password",
    "email_password_otp",
    "passwordless_otp",
    "subapp_or_deeplink_profile_otp",
    "sso_or_manual_hitl",
]
OtpKind = Literal["none", "email", "sms", "totp"]


class AuthTraceStep(BaseModel):
    """Redacted snapshot of one transition during login / deep-link verification."""

    step_index: int
    screen_kind: str
    action_description: str
    redacted_xml: str


class AuthCaptureSpec(BaseModel):
    """Compiled Stage 2 authentication & entry blueprint (zero raw secrets)."""

    identity_name: str | None = None
    auth_archetype: AuthArchetype = "pre_authenticated"
    otp_kind: OtpKind = "none"
    otp_channel_name: str | None = None
    otp_sender_hint: str | None = None
    entry_intent_url: str | None = None
    password_secret_ref: str | None = None
    authenticated_shell_selectors: list[Locator] = Field(default_factory=list)
    trace_steps: list[AuthTraceStep] = Field(default_factory=list)


def extract_shell_fingerprint_locators(
    device: AndroidDevice,
    *,
    package_name: str,
    max_locators: int = 5,
) -> list[Locator]:
    """Derive stable resource-id / content-desc locators identifying the authenticated shell."""
    nodes = app_nodes(device.dump_nodes(), package_name)
    locators: list[Locator] = []
    seen_ids: set[str] = set()

    for n in sort_visual(nodes):
        sid = n.short_id
        if sid and sid not in seen_ids and any(
            kw in sid.lower()
            for kw in ("tab", "nav", "bottom", "toolbar", "home", "menu", "search", "profile")
        ):
            seen_ids.add(sid)
            locators.append(Locator(resource_id=sid))
            if len(locators) >= max_locators:
                return locators

    for n in sort_visual(nodes):
        if n.clickable and n.label and len(n.label) <= 28:
            lbl = n.label
            if not any(loc.text == lbl or loc.content_desc == lbl for loc in locators):
                if n.content_desc:
                    locators.append(Locator(content_desc=n.content_desc, clickable_only=True))
                elif n.text:
                    locators.append(Locator(text=n.text, clickable_only=True))
                if len(locators) >= max_locators:
                    break
    return locators


def run_auth_interview(
    profile: AppProfile,
    *,
    slug: str,
    user_config: RockyUserConfig | None = None,
    secret_store: SecretStore | None = None,
    non_interactive: bool = False,
    identity_name: str | None = None,
    auth_archetype: AuthArchetype | None = None,
    entry_intent_url: str | None = None,
    otp_channel_name: str | None = None,
    otp_sender_hint: str | None = None,
) -> AuthCaptureSpec:
    """Conduct the 2-4 question Stage 2 interview reusing ~/.config/rocky/config.yaml."""
    cfg = user_config or RockyUserConfig.load()
    secrets = secret_store or SecretStore()

    # 1. Identity selection (1 keypress if configured in ~/.config/rocky/config.yaml)
    chosen_identity = identity_name
    if chosen_identity is None:
        id_keys = list(cfg.identities.keys())
        if non_interactive:
            chosen_identity = id_keys[0] if id_keys else None
        elif id_keys:
            choices = [
                f"{k} ({cfg.identities[k].display_name} / {cfg.identities[k].email or 'no email'})"
                for k in id_keys
            ] + ["(none / configure later)"]
            picked = questionary.select("Which Rocky identity should this bridge use?", choices=choices).ask()
            if picked and not picked.startswith("(none"):
                chosen_identity = picked.split(" ", 1)[0]

    # 2. Auth archetype selection
    default_arch: AuthArchetype = "pre_authenticated"
    if profile.tablet_unsupported_banner:
        default_arch = "subapp_or_deeplink_profile_otp"
    elif profile.initial_screen_kind == "login_form":
        default_arch = "email_password_otp"
    elif profile.initial_screen_kind == "welcome_gate":
        default_arch = "email_password"

    chosen_arch: AuthArchetype = auth_archetype or default_arch
    if not non_interactive and auth_archetype is None:
        arch_choice = questionary.select(
            "How do you enter and authenticate into this app?",
            choices=[
                "pre_authenticated — Already signed in via OS/device account (e.g. Google Voice)",
                "email_password — Email/username + password (no OTP)",
                "email_password_otp — Email/username + password + 2FA OTP code",
                "passwordless_otp — Email or phone one-time login code (no password)",
                "subapp_or_deeplink_profile_otp — Deep link / sub-app + profile picker + OTP",
                "sso_or_manual_hitl — SSO, biometric, or manual human login fallback",
            ],
            default=next(
                c
                for c in (
                    "pre_authenticated — Already signed in via OS/device account (e.g. Google Voice)",
                    "email_password — Email/username + password (no OTP)",
                    "email_password_otp — Email/username + password + 2FA OTP code",
                    "passwordless_otp — Email or phone one-time login code (no password)",
                    "subapp_or_deeplink_profile_otp — Deep link / sub-app + profile picker + OTP",
                    "sso_or_manual_hitl — SSO, biometric, or manual human login fallback",
                )
                if c.startswith(default_arch)
            ),
        ).ask()
        if arch_choice:
            chosen_arch = arch_choice.split(" ", 1)[0]  # type: ignore[assignment]

    # 3. Optional deep-link URL (especially valuable when tablet-unsupported banner is detected)
    chosen_url = entry_intent_url
    if not non_interactive and chosen_url is None and (
        profile.tablet_unsupported_banner or chosen_arch == "subapp_or_deeplink_profile_otp"
    ):
        url_ans = questionary.text(
            "Optional deep-link URL to open directly inside this app (blank if none):",
            default="",
        ).ask()
        chosen_url = (url_ans or "").strip() or None

    # 4. Password storage (stored encrypted in vault — NEVER written to spec)
    password_ref: str | None = None
    needs_password = chosen_arch in {"email_password", "email_password_otp"}
    if needs_password:
        ref_key = f"vault:{slug}/{chosen_identity or 'default'}"
        password_ref = ref_key
        if not non_interactive and not secrets.resolve(ref_key):
            pw = questionary.password(
                f"Enter account password to store encrypted at {ref_key} (blank to skip):"
            ).ask()
            if pw:
                secrets.store(ref_key, pw)

    # 5. OTP channel binding (auto-inherits identity's default email/SMS OTP channel!)
    otp_kind: OtpKind = "none"
    chosen_otp_channel = otp_channel_name
    chosen_sender_hint = otp_sender_hint
    if chosen_arch in {"email_password_otp", "passwordless_otp", "subapp_or_deeplink_profile_otp"}:
        identity = cfg.identities.get(chosen_identity) if chosen_identity else None
        if chosen_arch == "subapp_or_deeplink_profile_otp":
            otp_kind = "sms"
            default_ch = identity.default_sms_otp if identity else None
        else:
            otp_kind = "email"
            default_ch = identity.default_email_otp if identity else None

        if chosen_otp_channel is None:
            if non_interactive:
                chosen_otp_channel = default_ch
            else:
                ch_keys = list(cfg.otp_channels.keys())
                choices = ch_keys + ["manual (submit_verification_code tool fallback)"]
                picked_ch = questionary.select(
                    "Where do 2FA / one-time login codes arrive?",
                    choices=choices,
                    default=default_ch if default_ch in ch_keys else choices[0],
                ).ask()
                if picked_ch and not picked_ch.startswith("manual"):
                    chosen_otp_channel = picked_ch
                    ch_type = cfg.otp_channels[picked_ch].type
                    if ch_type == "gmail_oauth":
                        otp_kind = "email"
                    elif ch_type in {"rocky_bridge_sms", "google_voice_mcp", "android_notification"}:
                        otp_kind = "sms"
                    elif ch_type == "totp":
                        otp_kind = "totp"

        if not non_interactive and chosen_sender_hint is None and chosen_otp_channel:
            hint_ans = questionary.text(
                "Optional OTP sender domain or SMS shortcode hint (e.g. commonspirit.org or 98626):",
                default="",
            ).ask()
            chosen_sender_hint = (hint_ans or "").strip() or None

    return AuthCaptureSpec(
        identity_name=chosen_identity,
        auth_archetype=chosen_arch,
        otp_kind=otp_kind,
        otp_channel_name=chosen_otp_channel,
        otp_sender_hint=chosen_sender_hint,
        entry_intent_url=chosen_url,
        password_secret_ref=password_ref,
    )


def capture_auth_trace(
    device: AndroidDevice,
    auth_spec: AuthCaptureSpec,
    *,
    redactor: LocalPhiRedactor,
    wait_for_hitl_seconds: float = 0.0,
) -> AuthCaptureSpec:
    """Verify entry deep link (if set), wait for authenticated shell if HITL enabled, and record trace."""
    steps: list[AuthTraceStep] = []

    if auth_spec.entry_intent_url:
        device.open_url(auth_spec.entry_intent_url, device.package_name, wait=2.5)
        raw_xml = device.dump_xml()
        nodes = device.dump_nodes()
        kind = classify_initial_screen(nodes, package_name=device.package_name)
        steps.append(
            AuthTraceStep(
                step_index=len(steps),
                screen_kind=kind,
                action_description=f"open_url({auth_spec.entry_intent_url})",
                redacted_xml=redactor.redact_xml(raw_xml),
            )
        )

    # Optional HITL wait loop (for CAPTCHA / biometric / manual login completion on the tablet)
    deadline = time.monotonic() + wait_for_hitl_seconds
    while True:
        raw_xml = device.dump_xml()
        nodes = device.dump_nodes()
        kind = classify_initial_screen(nodes, package_name=device.package_name)
        if kind == "authenticated_shell" or time.monotonic() >= deadline:
            steps.append(
                AuthTraceStep(
                    step_index=len(steps),
                    screen_kind=kind,
                    action_description="captured_post_auth_shell",
                    redacted_xml=redactor.redact_xml(raw_xml),
                )
            )
            break
        time.sleep(1.5)

    shell_locators = extract_shell_fingerprint_locators(device, package_name=device.package_name)
    return auth_spec.model_copy(
        update={
            "authenticated_shell_selectors": shell_locators,
            "trace_steps": steps,
        }
    )
