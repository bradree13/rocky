"""Pluggable OTP providers for Rocky Bridge (100% On-Tablet default + optional API overrides)."""

from .base import OtpCode, OtpFetchError, OtpProvider, extract_otp_code
from .gmail import GmailOtpProvider
from .google_voice import GoogleVoiceOtpProvider
from .notification import AndroidNotificationOtpProvider
from .tablet_app import KNOWN_HELPER_APP_LABELS, OnTabletOtpProvider, friendly_helper_name, parse_notification_records
from .totp import TotpOtpProvider

__all__ = [
    "AndroidNotificationOtpProvider",
    "GmailOtpProvider",
    "GoogleVoiceOtpProvider",
    "KNOWN_HELPER_APP_LABELS",
    "OnTabletOtpProvider",
    "OtpCode",
    "OtpFetchError",
    "OtpProvider",
    "TotpOtpProvider",
    "extract_otp_code",
    "friendly_helper_name",
    "parse_notification_records",
]
