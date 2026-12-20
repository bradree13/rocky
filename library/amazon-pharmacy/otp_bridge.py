"""Amazon Pharmacy SMS OTP adapter backed by rocky-core GoogleVoiceOtpProvider (in-process)."""

from __future__ import annotations

import re

from rocky_core.device import AndroidDevice
from rocky_core.library_loader import discover_bridges, load_bridge_module
from rocky_core.otp import GoogleVoiceOtpProvider, OtpFetchError

from .config import AppConfig

KNOWN_AMAZON_OTP_SENDERS = ("98626", "262966")

AMAZON_OTP_PATTERNS = (
    re.compile(
        r"(?:profile\s+)?(?:security|verification|one[- ]time|otp)\s+code\s*(?:is|:)?\s*(\d{6})\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(\d{6})\s+is\s+your\s+amazon\b", re.IGNORECASE),
    re.compile(r"\b(\d{6})\b"),
)


def build_amazon_otp_provider(device: AndroidDevice, config: AppConfig) -> GoogleVoiceOtpProvider:
    """Create a GoogleVoiceOtpProvider that invokes library/google-voice directly under DeviceLock."""
    bridges = discover_bridges()
    gv_list_fn = None
    if "google-voice" in bridges:
        gv_mod = load_bridge_module(bridges["google-voice"])
        gv_device = AndroidDevice(
            package_name="com.google.android.apps.googlevoice",
            serial=device.serial,
            ui_timeout_seconds=config.ui_timeout_seconds,
        )
        gv_list_fn = lambda limit=10: gv_mod.list_threads_for_otp(gv_device, limit=limit)

    return GoogleVoiceOtpProvider(
        allowed_senders=KNOWN_AMAZON_OTP_SENDERS,
        keyword_hints=("amazon", "pharmacy", "security code"),
        patterns=AMAZON_OTP_PATTERNS,
        in_process_list_fn=gv_list_fn,
        device_serial=device.serial,
    )


__all__ = [
    "AMAZON_OTP_PATTERNS",
    "KNOWN_AMAZON_OTP_SENDERS",
    "OtpFetchError",
    "build_amazon_otp_provider",
]
