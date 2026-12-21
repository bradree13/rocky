"""Upfront plain-English general login patterns asked before monitoring the user."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import questionary
from rocky_core.login_recipe import FieldSlot

LoginPatternId = Literal[
    "password",
    "email_gmail",
    "phone_gvoice",
    "username_gvoice",
    "pre_authenticated",
    "custom",
]


@dataclass(frozen=True)
class LoginPatternSpec:
    pattern_id: LoginPatternId
    label: str
    summary: str
    primary_slot: FieldSlot | None = None
    uses_password: bool = False
    otp_helper_package: str | None = None
    requires_login_steps: bool = True


LOGIN_PATTERNS: dict[LoginPatternId, LoginPatternSpec] = {
    "password": LoginPatternSpec(
        pattern_id="password",
        label="1. Enter username and password",
        summary="User enters username/email and password (plus any extra steps observed).",
        primary_slot="identity.username",
        uses_password=True,
        otp_helper_package=None,
        requires_login_steps=True,
    ),
    "email_gmail": LoginPatternSpec(
        pattern_id="email_gmail",
        label="2. Enter email address and receive code from Gmail",
        summary="User enters email address ({{identity.email}}) and fetches OTP from on-tablet Gmail (com.google.android.gm).",
        primary_slot="identity.email",
        uses_password=False,
        otp_helper_package="com.google.android.gm",
        requires_login_steps=True,
    ),
    "phone_gvoice": LoginPatternSpec(
        pattern_id="phone_gvoice",
        label="3. Enter phone number and receive text message from Google Voice",
        summary="User enters phone number ({{identity.phone}}) and fetches SMS OTP from on-tablet Google Voice (com.google.android.apps.googlevoice).",
        primary_slot="identity.phone",
        uses_password=False,
        otp_helper_package="com.google.android.apps.googlevoice",
        requires_login_steps=True,
    ),
    "username_gvoice": LoginPatternSpec(
        pattern_id="username_gvoice",
        label="4. Enter username and receive text message from Google Voice",
        summary="User enters username ({{identity.username}}) and fetches SMS OTP from on-tablet Google Voice (com.google.android.apps.googlevoice).",
        primary_slot="identity.username",
        uses_password=False,
        otp_helper_package="com.google.android.apps.googlevoice",
        requires_login_steps=True,
    ),
    "pre_authenticated": LoginPatternSpec(
        pattern_id="pre_authenticated",
        label="5. User logs in manually — no automated login will be needed",
        summary="App stays signed in on the tablet; no automated login steps needed (only verify authenticated shell).",
        primary_slot=None,
        uses_password=False,
        otp_helper_package=None,
        requires_login_steps=False,
    ),
    "custom": LoginPatternSpec(
        pattern_id="custom",
        label="6. Other / custom sign-in (watch and learn everything)",
        summary="Custom sign-in flow; infer all inputs, toggles, and OTP sources from the live walkthrough.",
        primary_slot=None,
        uses_password=False,
        otp_helper_package=None,
        requires_login_steps=True,
    ),
}

PATTERN_ORDER: tuple[LoginPatternId, ...] = (
    "password",
    "email_gmail",
    "phone_gvoice",
    "username_gvoice",
    "pre_authenticated",
    "custom",
)


def get_login_pattern(pattern_id: str | None) -> LoginPatternSpec | None:
    if not pattern_id:
        return None
    norm = pattern_id.strip().lower().replace("-", "_")
    return LOGIN_PATTERNS.get(norm)  # type: ignore[arg-type]


def prompt_login_pattern(app_label: str) -> LoginPatternSpec:
    """Ask 1 quick plain-English question about the general login process before watching."""
    choices = [
        questionary.Choice(title=LOGIN_PATTERNS[pid].label, value=pid)
        for pid in PATTERN_ORDER
    ]
    picked = questionary.select(
        f"How do you generally log into {app_label}?",
        choices=choices,
    ).ask()
    if picked in LOGIN_PATTERNS:
        return LOGIN_PATTERNS[picked]
    return LOGIN_PATTERNS["custom"]
