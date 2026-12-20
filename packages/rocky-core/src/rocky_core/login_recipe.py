"""Declarative, replayable `login_recipe.yaml` compiled from a user's Show-Me-Once sign-in."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from .selectors import Locator

FieldSlot = Literal[
    "identity.username",
    "identity.email",
    "identity.phone",
    "identity.display_name",
    "secret.password",
    "literal",
]

LoginActionType = Literal[
    "tap",
    "fill_and_submit",
    "profile_select",
    "otp_verify",
    "open_url",
    "wait_hitl",
]

OtpKind = Literal["none", "tablet_app", "email", "sms", "totp", "manual"]


class FieldFillSpec(BaseModel):
    """Maps a recorded input box to a shared Rocky identity or encrypted secret slot."""

    slot: FieldSlot
    selector_chain: list[Locator] = Field(default_factory=list)
    literal_value: str | None = None
    is_password: bool = False


class LoginStep(BaseModel):
    """Single observed screen transition in a compiled login walkthrough."""

    step: int
    when_screen_has: list[Locator] = Field(default_factory=list)
    action: LoginActionType
    selector_chain: list[Locator] = Field(default_factory=list)
    fields: list[FieldFillSpec] = Field(default_factory=list)
    submit_selector_chain: list[Locator] = Field(default_factory=list)
    otp_kind: OtpKind = "none"
    otp_helper_package: str | None = None
    otp_sender_hint: str | None = None
    url: str | None = None
    note: str = ""


class LoginRecipe(BaseModel):
    """Complete, zero-secret login state machine synthesized from live observation."""

    schema_version: str = "2.0"
    slug: str
    app_label: str
    package_name: str
    entry_intent_url: str | None = None
    identity_name: str | None = None
    otp_channel_name: str | None = None
    otp_helper_package: str | None = None
    authenticated_shell: list[Locator] = Field(default_factory=list)
    steps: list[LoginStep] = Field(default_factory=list)
    reference_fixtures: list[str] = Field(default_factory=list)

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            yaml.safe_dump(
                self.model_dump(exclude_none=True),
                sort_keys=False,
                allow_unicode=False,
            ),
            encoding="utf-8",
        )
        return path

    @classmethod
    def load(cls, path: Path) -> LoginRecipe:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Invalid login_recipe.yaml at {path}")
        return cls.model_validate(raw)
