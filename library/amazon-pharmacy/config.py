"""Thin runtime config adapter backed by rocky-core profiles (~/.config/rocky/config.yaml)."""

from __future__ import annotations

import os
from dataclasses import dataclass

from rocky_core.profiles import ResolvedAppRuntime, resolve_app_runtime

PACKAGE_NAME = "com.amazon.mShop.android.shopping"
DEFAULT_PHARMACY_URL = "https://pharmacy.amazon.com/dashboard"


@dataclass(frozen=True)
class AppConfig:
    user: str = "Brad"
    package_name: str = PACKAGE_NAME
    pharmacy_url: str = DEFAULT_PHARMACY_URL
    android_serial: str | None = None
    otp_timeout_seconds: int = 90
    otp_poll_interval_seconds: float = 4.0
    otp_initial_wait_seconds: float = 5.0
    ui_timeout_seconds: float = 20.0
    runtime: ResolvedAppRuntime | None = None

    @classmethod
    def load(cls) -> AppConfig:
        rt = resolve_app_runtime(
            app_slug="amazon-pharmacy",
            package_name=PACKAGE_NAME,
            preferred_otp_kind="sms",
            env_prefix="AMAZON_PHARMACY",
        )
        return cls(
            user=rt.display_name or os.environ.get("AMAZON_PHARMACY_USER") or "Brad",
            package_name=os.environ.get("AMAZON_PHARMACY_PACKAGE_NAME", PACKAGE_NAME),
            pharmacy_url=os.environ.get("AMAZON_PHARMACY_URL", DEFAULT_PHARMACY_URL),
            android_serial=rt.device_serial,
            otp_timeout_seconds=rt.otp_timeout_seconds,
            ui_timeout_seconds=rt.ui_timeout_seconds,
            runtime=rt,
        )
