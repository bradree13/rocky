"""Thin runtime config adapter backed by rocky-core profiles (~/.config/rocky/config.yaml)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from rocky_core.otp.gmail import DEFAULT_GMAIL_TOKEN_PATH
from rocky_core.profiles import resolve_app_runtime

PACKAGE_NAME = "org.dignityhealth.healthelife.chw_ca.play"
COMMONSPIRIT_SENDER_QUERY = 'from:(commonspirit.org OR "CommonSpirit Health") "verification code"'
DEFAULT_DOCTOR_NAME = "Joan Novacek"
DEFAULT_DOCTOR_OFFICE = "FNP - Family Medical Center - Arnold, CA"


@dataclass(frozen=True)
class AppConfig:
    package_name: str = PACKAGE_NAME
    android_serial: str | None = None
    gmail_token_path: Path = DEFAULT_GMAIL_TOKEN_PATH
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    email: str | None = None
    default_doctor_name: str = DEFAULT_DOCTOR_NAME
    default_doctor_office: str = DEFAULT_DOCTOR_OFFICE
    otp_timeout_seconds: int = 120
    otp_poll_interval_seconds: float = 3.0
    ui_timeout_seconds: float = 20.0

    @classmethod
    def from_env(cls) -> AppConfig:
        rt = resolve_app_runtime(
            app_slug="dignity-health",
            package_name=PACKAGE_NAME,
            preferred_otp_kind="email",
            env_prefix="DIGNITY",
        )
        token_path = DEFAULT_GMAIL_TOKEN_PATH
        if rt.otp_channel and rt.otp_channel.token_path:
            token_path = Path(rt.otp_channel.token_path).expanduser()
        if os.environ.get("DIGNITY_GMAIL_TOKEN_PATH"):
            token_path = Path(os.environ["DIGNITY_GMAIL_TOKEN_PATH"]).expanduser()

        doctor_name = (
            os.environ.get("DIGNITY_DOCTOR_NAME")
            or str(rt.defaults.get("doctor_name") or "")
            or DEFAULT_DOCTOR_NAME
        )
        doctor_office = (
            os.environ.get("DIGNITY_DOCTOR_OFFICE")
            or str(rt.defaults.get("doctor_office") or "")
            or DEFAULT_DOCTOR_OFFICE
        )

        return cls(
            package_name=os.environ.get("DIGNITY_PACKAGE_NAME", PACKAGE_NAME),
            android_serial=rt.device_serial,
            gmail_token_path=token_path,
            username=rt.username,
            password=rt.password,
            email=rt.email or rt.username,
            default_doctor_name=doctor_name,
            default_doctor_office=doctor_office,
            otp_timeout_seconds=rt.otp_timeout_seconds,
            otp_poll_interval_seconds=float(os.environ.get("DIGNITY_OTP_POLL_INTERVAL", "3.0")),
            ui_timeout_seconds=rt.ui_timeout_seconds,
        )
