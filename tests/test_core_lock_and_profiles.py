"""Unit tests for DeviceLock re-entrancy, SecretStore encrypted vault, profiles, and OTP providers."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest
from rocky_core.lock import LEASE_TOKEN_ENV, DeviceLock
from rocky_core.otp.google_voice import GoogleVoiceOtpProvider
from rocky_core.otp.notification import AndroidNotificationOtpProvider
from rocky_core.otp.totp import generate_totp
from rocky_core.profiles import (
    AppBindingConfig,
    DeviceConfig,
    IdentityConfig,
    OtpChannelConfig,
    RockyUserConfig,
    resolve_app_runtime,
)
from rocky_core.secrets import LocalEncryptedVault, SecretStore


def test_device_lock_in_process_and_cross_process_reentrancy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = DeviceLock("TEST_SERIAL_1", lock_dir=tmp_path)

    with lock.acquire(owner="amazon-pharmacy") as outer:
        assert not outer.reentrant
        assert lock.current_owner() == "amazon-pharmacy"

        # 1. In-process re-entrancy succeeds immediately
        with lock.acquire(owner="google-voice") as inner:
            assert inner.reentrant
            assert inner.lease_id == outer.lease_id

        # 2. Cross-process token validation matches active lease
        assert lock._matches_reentrant_token(outer.lease_id)
        assert not lock._matches_reentrant_token("wrong-token")

        monkeypatch.setenv(LEASE_TOKEN_ENV, outer.lease_id)
        assert os.environ[LEASE_TOKEN_ENV] == outer.lease_id

    # After release, owner is cleared
    assert lock.current_owner() is None


def test_encrypted_vault_roundtrip_and_profile_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vault = LocalEncryptedVault(
        vault_path=tmp_path / "secrets.enc",
        key_path=tmp_path / ".vault.key",
    )
    store = SecretStore(vault=vault)
    store.store("vault:dignity-health/brad", "s3cr3t-pass!")
    assert store.resolve("vault:dignity-health/brad") == "s3cr3t-pass!"

    # Ensure plaintext secret does NOT appear in encrypted file on disk
    raw_bytes = (tmp_path / "secrets.enc").read_bytes()
    assert b"s3cr3t-pass!" not in raw_bytes

    cfg = RockyUserConfig(
        otp_channels={
            "gmail_brad": OtpChannelConfig(
                type="gmail_oauth",
                email="bradree13@gmail.com",
                token_path="~/.google-mcp/tokens/bradree13.json",
            ),
            "sms_gv": OtpChannelConfig(type="rocky_bridge_sms", bridge="google-voice"),
        },
        identities={
            "brad": IdentityConfig(
                display_name="Brad",
                username="bradree13@gmail.com",
                email="bradree13@gmail.com",
                default_email_otp="gmail_brad",
                default_sms_otp="sms_gv",
            )
        },
        devices={"tablet_primary": DeviceConfig(serial="TAB123", role="default")},
        apps={
            "dignity-health": AppBindingConfig(
                identity="brad",
                password_ref="vault:dignity-health/brad",
                defaults={"doctor_name": "Joan Novacek"},
            ),
            "amazon-pharmacy": AppBindingConfig(identity="brad"),
        },
    )
    cfg_file = cfg.save(tmp_path / "config.yaml")
    loaded = RockyUserConfig.load(cfg_file)

    for var in ("ANDROID_SERIAL", "DIGNITY_ANDROID_SERIAL", "AMAZON_PHARMACY_ANDROID_SERIAL"):
        monkeypatch.delenv(var, raising=False)

    dignity_rt = resolve_app_runtime(
        app_slug="dignity-health",
        package_name="org.dignityhealth.healthelife.chw_ca.play",
        preferred_otp_kind="email",
        user_config=loaded,
        secret_store=store,
    )
    assert dignity_rt.username == "bradree13@gmail.com"
    assert dignity_rt.password == "s3cr3t-pass!"
    assert dignity_rt.otp_channel_name == "gmail_brad"
    assert dignity_rt.device_serial == "TAB123"
    assert dignity_rt.defaults["doctor_name"] == "Joan Novacek"

    amazon_rt = resolve_app_runtime(
        app_slug="amazon-pharmacy",
        package_name="com.amazon.mShop.android.shopping",
        preferred_otp_kind="sms",
        user_config=loaded,
        secret_store=store,
    )
    assert amazon_rt.display_name == "Brad"
    assert amazon_rt.otp_channel_name == "sms_gv"
    assert amazon_rt.device_serial == "TAB123"


def test_otp_providers_24h_gv_notification_and_totp() -> None:
    gv = GoogleVoiceOtpProvider(allowed_senders=("98626", "262966"))
    req = datetime(2026, 12, 19, 14, 10, 0)
    code = gv.pick_code_from_threads(
        [
            {"sender": "98626", "preview": "849201 is your Amazon Pharmacy code", "timestamp": "14:11"},
            {"sender": "98626", "preview": "111111 is your Amazon Pharmacy code", "timestamp": "12:00"},
        ],
        requested_at=req,
    )
    assert code is not None
    assert code.code == "849201"

    # RFC 6238 test vector check (secret "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ" at t=59 -> 287082)
    assert generate_totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", for_time=59) == "287082"

    class _FakeDev:
        def shell(self, _cmd: str) -> str:
            return "extras={android.text=String (Your security code is 654321)}"

    notif = AndroidNotificationOtpProvider(_FakeDev())  # type: ignore[arg-type]
    found = notif.fetch_once()
    assert found is not None and found.code == "654321"
