"""Post-walkthrough minimal clarifier + LoginRecipe (`login_recipe.yaml`) compiler."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import questionary
from rocky_core.device import parse_hierarchy
from rocky_core.login_recipe import FieldFillSpec, LoginRecipe, LoginStep, OtpKind
from rocky_core.otp import friendly_helper_name
from rocky_core.profiles import AppBindingConfig, RockyUserConfig
from rocky_core.secrets import SecretStore
from rocky_core.selectors import Locator
from rocky_core.viewport import app_nodes, sort_visual

from .patterns import LoginPatternSpec
from .walkthrough import GENERIC_ANDROID_IDS, UUID_RE, WalkthroughSession


@dataclass(frozen=True)
class ClarifiedSlots:
    identity_name: str | None = None
    app_username: str | None = None
    app_email: str | None = None
    password_secret_ref: str | None = None
    otp_kind: OtpKind = "none"
    otp_channel_name: str | None = None
    otp_helper_package: str | None = None
    otp_sender_hint: str | None = None
    entry_intent_url: str | None = None


def prompt_observed_slots(
    session: WalkthroughSession,
    *,
    slug: str,
    user_config: RockyUserConfig | None = None,
    secret_store: SecretStore | None = None,
    non_interactive: bool = False,
    identity_name: str | None = None,
    otp_channel_name: str | None = None,
    otp_sender_hint: str | None = None,
    entry_intent_url: str | None = None,
    pattern: LoginPatternSpec | None = None,
) -> ClarifiedSlots:
    """Ask ONLY remaining follow-up questions not already answered by the upfront general login pattern."""
    cfg = user_config or RockyUserConfig.load()
    secrets = secret_store or SecretStore()
    slots = set(session.observed_slots)

    if pattern is not None:
        if pattern.primary_slot:
            slots.add(pattern.primary_slot)  # type: ignore[arg-type]
        if pattern.uses_password:
            slots.add("secret.password")
        if pattern.otp_helper_package:
            slots.add("otp_code")

    # Option 5 (pre-authenticated) or zero login steps & no login pattern -> app stays signed in!
    if (pattern is not None and not pattern.requires_login_steps) or (not session.actions and pattern is None):
        return ClarifiedSlots(
            identity_name=identity_name or (next(iter(cfg.identities)) if len(cfg.identities) == 1 else None),
            entry_intent_url=entry_intent_url,
        )

    chosen_identity = identity_name
    needs_identity = bool(
        slots & {"identity.username", "identity.email", "identity.phone", "identity.display_name", "secret.password", "otp_code"}
    )
    if needs_identity and chosen_identity is None:
        id_keys = list(cfg.identities.keys())
        if non_interactive or len(id_keys) == 1:
            chosen_identity = id_keys[0] if id_keys else None
        elif id_keys:
            choices = [
                f"{k} ({cfg.identities[k].display_name} / {cfg.identities[k].email or 'no email'})"
                for k in id_keys
            ] + ["(none)"]
            picked = questionary.select(
                "I saw you sign in — which shared Rocky profile should I bind to this app?",
                choices=choices,
            ).ask()
            if picked and not picked.startswith("(none"):
                chosen_identity = picked.split(" ", 1)[0]

    app_username: str | None = None
    app_email: str | None = None
    ask_username = (
        (pattern is not None and pattern.pattern_id in {"password", "username_gvoice"})
        or "secret.password" in slots
    )
    if ask_username and not non_interactive:
        apk_key = session.package_name or slug
        existing_app = cfg.apps.get(apk_key) or cfg.apps.get(slug)
        ident_obj = cfg.identities.get(chosen_identity) if chosen_identity else None
        default_user = (
            (existing_app.username if existing_app and existing_app.username else None)
            or (existing_app.email if existing_app and existing_app.email else None)
            or (ident_obj.username if ident_obj and ident_obj.username else None)
            or (ident_obj.email if ident_obj and ident_obj.email else None)
            or ""
        )
        entered_user = questionary.text(
            f"Enter username (or email) for {session.app_label}:",
            default=default_user,
        ).ask()
        if entered_user and entered_user.strip():
            app_username = entered_user.strip()
            if "@" in app_username:
                app_email = app_username

    password_ref: str | None = None
    if "secret.password" in slots:
        apk_key = session.package_name or slug
        existing_app_pw = cfg.apps.get(apk_key) or cfg.apps.get(slug)
        canonical_ref = f"vault:{apk_key}/{chosen_identity or 'default'}"
        if existing_app_pw and existing_app_pw.password_ref and secrets.resolve(existing_app_pw.password_ref):
            password_ref = existing_app_pw.password_ref
        else:
            password_ref = canonical_ref
        if not non_interactive:
            already_saved = bool(secrets.resolve(password_ref))
            pw_prompt = (
                f"Enter password for {session.app_label} to store encrypted at {password_ref} (blank to keep existing):"
                if already_saved
                else f"Enter password for {session.app_label} to store encrypted at {password_ref}:"
            )
            pw = questionary.password(pw_prompt).ask()
            if pw:
                password_ref = canonical_ref
                secrets.store(password_ref, pw)

    otp_kind: OtpKind = "none"
    chosen_otp_channel = otp_channel_name
    declared_helper = pattern.otp_helper_package if pattern else None
    # Prefer an actually observed helper app during walkthrough, falling back to upfront declared helper
    chosen_helper_pkg = session.observed_otp_helper_package or declared_helper
    chosen_sender = otp_sender_hint
    if "otp_code" in slots or chosen_helper_pkg:
        identity = cfg.identities.get(chosen_identity) if chosen_identity else None
        # If the user already declared Gmail/Google Voice upfront and didn't override via otp_channel_name,
        # skip the redundant "Where did that code arrive?" menu and only ask optional sender hint.
        if declared_helper and not chosen_otp_channel and not non_interactive:
            otp_kind = "tablet_app"
            hint = questionary.text(
                f"Using on-tablet {friendly_helper_name(chosen_helper_pkg or declared_helper)}. "
                "Optional sender keyword or shortcode hint (blank to auto-match):",
                default="",
            ).ask()
            chosen_sender = (hint or "").strip() or None
        elif non_interactive:
            if chosen_helper_pkg and not chosen_otp_channel:
                otp_kind = "tablet_app"
            elif chosen_otp_channel and chosen_otp_channel in cfg.otp_channels:
                ch_cfg = cfg.otp_channels[chosen_otp_channel]
                if ch_cfg.type == "tablet_app":
                    otp_kind = "tablet_app"
                    chosen_helper_pkg = chosen_helper_pkg or ch_cfg.helper_package
                elif ch_cfg.type == "gmail_oauth":
                    otp_kind = "email"
                elif ch_cfg.type in {"rocky_bridge_sms", "google_voice_mcp", "android_notification"}:
                    otp_kind = "sms"
                elif ch_cfg.type == "totp":
                    otp_kind = "totp"
                else:
                    otp_kind = "manual"
            elif identity and identity.default_email_otp and identity.default_email_otp in cfg.otp_channels:
                chosen_otp_channel = identity.default_email_otp
                ch_cfg = cfg.otp_channels[chosen_otp_channel]
                otp_kind = "tablet_app" if ch_cfg.type == "tablet_app" else "email"
                if ch_cfg.type == "tablet_app":
                    chosen_helper_pkg = ch_cfg.helper_package
            else:
                otp_kind = "manual"
        else:
            choices: list[str] = []
            if chosen_helper_pkg:
                choices.append(
                    f"tablet_app — {friendly_helper_name(chosen_helper_pkg)} (auto-detected: notification shade first, open app if needed)"
                )
            for k, ch_cfg in cfg.otp_channels.items():
                desc = f"{ch_cfg.type}: {ch_cfg.helper_package}" if ch_cfg.helper_package else ch_cfg.type
                choices.append(f"{k} ({desc})")
            choices.append("manual — Ask me for the verification code each time")

            prompt_q = (
                f"I saw you get the verification code from {friendly_helper_name(chosen_helper_pkg)}! How should Rocky fetch it?"
                if chosen_helper_pkg
                else "I saw a verification code screen! Where did that code arrive?"
            )
            picked_ch = questionary.select(prompt_q, choices=choices).ask()
            if picked_ch and picked_ch.startswith("tablet_app"):
                otp_kind = "tablet_app"
                chosen_otp_channel = None
            elif picked_ch and not picked_ch.startswith("manual"):
                chosen_otp_channel = picked_ch.split(" ", 1)[0]
                ch_cfg = cfg.otp_channels[chosen_otp_channel]
                if ch_cfg.type == "tablet_app":
                    otp_kind = "tablet_app"
                    chosen_helper_pkg = ch_cfg.helper_package
                elif ch_cfg.type == "gmail_oauth":
                    otp_kind = "email"
                elif ch_cfg.type in {"rocky_bridge_sms", "google_voice_mcp", "android_notification"}:
                    otp_kind = "sms"
                elif ch_cfg.type == "totp":
                    otp_kind = "totp"
                else:
                    otp_kind = "manual"
            else:
                otp_kind = "manual"
                chosen_helper_pkg = None

            if otp_kind != "manual":
                hint = questionary.text(
                    "Optional sender keyword or shortcode hint (e.g. Form Health, commonspirit, 98626 — blank to auto-match):",
                    default="",
                ).ask()
                chosen_sender = (hint or "").strip() or None

    return ClarifiedSlots(
        identity_name=chosen_identity,
        app_username=app_username,
        app_email=app_email,
        password_secret_ref=password_ref,
        otp_kind=otp_kind,
        otp_channel_name=chosen_otp_channel,
        otp_helper_package=chosen_helper_pkg,
        otp_sender_hint=chosen_sender,
        entry_intent_url=entry_intent_url,
    )


def _extract_final_shell_locators(session: WalkthroughSession, *, limit: int = 4) -> list[Locator]:
    if not session.frames:
        return []
    final = session.frames[-1]
    nodes = sort_visual(app_nodes(parse_hierarchy(final.redacted_xml), session.package_name))
    locs: list[Locator] = []
    seen: set[str] = set()
    # Prefer stable bottom-tab IDs first, skipping generic framework IDs and dynamic UUIDs
    for kw_group in (("tab", "nav", "bottom"), ("home", "menu", "toolbar")):
        for n in nodes:
            sid = n.short_id
            if (
                sid
                and sid.lower() not in GENERIC_ANDROID_IDS
                and not UUID_RE.search(sid)
                and sid not in seen
                and any(k in sid.lower() for k in kw_group)
            ):
                seen.add(sid)
                locs.append(Locator(resource_id=sid))
                if len(locs) >= limit:
                    return locs
    for n in nodes:
        sid = n.short_id
        if sid and sid.lower() not in GENERIC_ANDROID_IDS and not UUID_RE.search(sid) and sid not in seen:
            seen.add(sid)
            locs.append(Locator(resource_id=sid))
            if len(locs) >= limit:
                return locs
    for n in nodes:
        if n.clickable and n.text.strip() and 2 <= len(n.text.strip()) <= 28 and n.text.strip() not in seen:
            seen.add(n.text.strip())
            locs.append(Locator(text=n.text.strip(), clickable_only=True))
            if len(locs) >= limit:
                break
    return locs


def compile_login_recipe(
    session: WalkthroughSession,
    *,
    slug: str,
    clarified: ClarifiedSlots,
    out_dir: Path | None = None,
    bind_config_path: Path | None = None,
) -> LoginRecipe:
    """Group consecutive fill_field + submit tap actions into clean replayable LoginSteps."""
    steps: list[LoginStep] = []
    pending_fields: list[FieldFillSpec] = []
    pending_when: list[Locator] = []

    def _flush_pending_fields(submit_chain: list[Locator] | None = None, note: str = "") -> None:
        nonlocal pending_fields, pending_when
        if not pending_fields:
            return
        steps.append(
            LoginStep(
                step=len(steps) + 1,
                when_screen_has=pending_when,
                action="fill_and_submit",
                fields=pending_fields,
                submit_selector_chain=submit_chain or [],
                note=note or "Fill credentials and submit",
            )
        )
        pending_fields = []
        pending_when = []

    for act in session.actions:
        if act.kind == "fill_field":
            if not pending_when:
                pending_when = list(act.screen_fingerprint)
            slot = act.slot_guess if act.slot_guess != "unknown" else "identity.username"
            if slot == "otp_code":
                continue
            # Coalesce repeated keystroke polls on the same input field
            already = any(
                f.slot == slot and (
                    (f.selector_chain and act.target_selector_chain and f.selector_chain[0].resource_id == act.target_selector_chain[0].resource_id)
                )
                for f in pending_fields
            )
            if not already:
                pending_fields.append(
                    FieldFillSpec(
                        slot=slot,  # type: ignore[arg-type]
                        selector_chain=list(act.target_selector_chain),
                        is_password=(slot == "secret.password"),
                    )
                )
        elif act.kind == "tap":
            if pending_fields:
                _flush_pending_fields(submit_chain=list(act.target_selector_chain), note=act.note)
            elif steps and steps[-1].action == "otp_verify" and not steps[-1].submit_selector_chain:
                steps[-1] = steps[-1].model_copy(
                    update={"submit_selector_chain": list(act.target_selector_chain)}
                )
            else:
                steps.append(
                    LoginStep(
                        step=len(steps) + 1,
                        when_screen_has=list(act.screen_fingerprint),
                        action="tap",
                        selector_chain=list(act.target_selector_chain),
                        note=act.note,
                    )
                )
        elif act.kind == "profile_select":
            _flush_pending_fields()
            steps.append(
                LoginStep(
                    step=len(steps) + 1,
                    when_screen_has=list(act.screen_fingerprint),
                    action="profile_select",
                    selector_chain=list(act.target_selector_chain),
                    note=act.note,
                )
            )
        elif act.kind == "otp_entry":
            _flush_pending_fields()
            # Coalesce repeated keystroke/paste polls on the same OTP screen
            if steps and steps[-1].action == "otp_verify":
                continue
            steps.append(
                LoginStep(
                    step=len(steps) + 1,
                    when_screen_has=list(act.screen_fingerprint),
                    action="otp_verify",
                    selector_chain=list(act.target_selector_chain),
                    otp_kind=clarified.otp_kind,
                    otp_helper_package=clarified.otp_helper_package,
                    otp_sender_hint=clarified.otp_sender_hint,
                    note=act.note,
                )
            )

    _flush_pending_fields()

    ref_fixtures: list[str] = []
    if out_dir is not None:
        fixtures_dir = out_dir / "fixtures"
        fixtures_dir.mkdir(parents=True, exist_ok=True)
        for frame in session.frames:
            fname = f"login_frame_{frame.index:02d}.xml"
            (fixtures_dir / fname).write_text(frame.redacted_xml, encoding="utf-8")
            ref_fixtures.append(f"fixtures/{fname}")

    recipe = LoginRecipe(
        slug=slug,
        app_label=session.app_label,
        package_name=session.package_name,
        entry_intent_url=clarified.entry_intent_url,
        identity_name=clarified.identity_name,
        otp_channel_name=clarified.otp_channel_name,
        otp_helper_package=clarified.otp_helper_package,
        authenticated_shell=_extract_final_shell_locators(session),
        steps=steps,
        reference_fixtures=ref_fixtures,
    )

    if out_dir is not None:
        recipe.save(out_dir / "login_recipe.yaml")

    if bind_config_path is not None:
        cfg = RockyUserConfig.load(bind_config_path)
        apk_key = session.package_name or slug
        binding = cfg.apps.get(apk_key) or cfg.apps.get(slug) or AppBindingConfig()
        binding.mcp_name = slug
        binding.package_name = session.package_name or None
        if clarified.identity_name:
            binding.identity = clarified.identity_name
        if clarified.app_username:
            binding.username = clarified.app_username
        if clarified.app_email:
            binding.email = clarified.app_email
        if clarified.password_secret_ref:
            binding.password_ref = clarified.password_secret_ref
        if clarified.otp_channel_name:
            binding.otp_channel = clarified.otp_channel_name
        cfg.apps[apk_key] = binding
        cfg.save(bind_config_path)

    return recipe
