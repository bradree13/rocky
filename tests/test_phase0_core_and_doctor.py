"""Phase 0 tests: ADB Doctor (incl. macOS Local Network detection), ViewportMetrics, DeviceLock, Vault & PHI."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from rocky_builder.redactor import LocalPhiRedactor
from rocky_core import adb_doctor
from rocky_core.device import UiNode
from rocky_core.lock import DeviceLock
from rocky_core.pool import ConnectedDeviceInfo
from rocky_core.profiles import (
    AppBindingConfig,
    DeviceConfig,
    IdentityConfig,
    OtpChannelConfig,
    RockyUserConfig,
    resolve_app_runtime,
)
from rocky_core.secrets import LocalEncryptedVault, SecretStore
from rocky_core.time_utils import is_timestamp_fresh
from rocky_core.viewport import ViewportMetrics, filter_non_system_nodes


def test_adb_doctor_diagnoses_macos_local_network_block(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adb_doctor, "find_adb_binary", lambda: "/Users/brad/.local/bin/adb")
    monkeypatch.setattr(adb_doctor, "list_connected_devices", list)
    monkeypatch.setattr(adb_doctor, "probe_tcp_port", lambda host, port: True)
    monkeypatch.setattr(adb_doctor.platform, "system", lambda: "Darwin")

    def _fake_adb(_adb: str, args: list[str], **_kw) -> tuple[int, str]:
        if args == ["version"]:
            return 0, "Android Debug Bridge version 1.0.41"
        if args[0] == "connect":
            return 0, "failed to connect to '192.168.1.251:5555': No route to host"
        return 0, ""

    monkeypatch.setattr(adb_doctor, "_run_adb", _fake_adb)
    rep = adb_doctor.run_adb_doctor(target="192.168.1.251:5555")
    assert not rep.ok
    assert rep.code == "MACOS_LOCAL_NETWORK_DAEMON_BLOCK"
    assert any("kill-server" in s for s in rep.fix_steps)


def test_adb_doctor_diagnoses_unreachable_wifi_and_unauthorized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adb_doctor, "find_adb_binary", lambda: "/usr/bin/adb")
    monkeypatch.setattr(adb_doctor, "_run_adb", lambda _a, _args, **_k: (0, "adb 1.0.41"))
    monkeypatch.setattr(adb_doctor, "list_connected_devices", list)
    monkeypatch.setattr(adb_doctor, "probe_tcp_port", lambda host, port: False)

    rep_off = adb_doctor.run_adb_doctor(target="192.168.1.251:5555")
    assert rep_off.code == "WIFI_PORT_CLOSED_OR_UNREACHABLE"

    monkeypatch.setattr(
        adb_doctor,
        "list_connected_devices",
        lambda: [ConnectedDeviceInfo(serial="USB123", state="unauthorized")],
    )
    rep_unauth = adb_doctor.run_adb_doctor()
    assert rep_unauth.code == "DEVICE_UNAUTHORIZED"


def test_core_taskbar_viewport_12h24h_lock_vault_and_phi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Taskbar + dynamic ViewportMetrics
    nodes = [
        UiNode("com.android.launcher3", "android.widget.TextView", "", "Dock", "", "", True, True, False, True, False, False, False, (0, 1210, 100, 1280)),
        UiNode("com.example.app", "android.view.ViewGroup", "com.example.app:id/toolbar", "", "", "", False, False, False, True, False, False, False, (0, 36, 800, 104)),
        UiNode("com.example.app", "android.widget.TextView", "", "Orders", "", "", True, True, False, True, False, False, False, (20, 150, 780, 250)),
    ]
    assert [n.text for n in filter_non_system_nodes(nodes) if n.text] == ["Orders"]
    vp = ViewportMetrics.from_nodes(nodes, package_name="com.example.app")
    assert vp.screen_width == 800 and vp.top_y == 104

    # 12h & 24h freshness
    req = datetime(2026, 12, 20, 14, 15, 0)
    assert is_timestamp_fresh("14:15", req)
    assert is_timestamp_fresh("2:15 PM", req)
    assert not is_timestamp_fresh("12:00", req)

    # Re-entrant DeviceLock
    lock = DeviceLock("BTAB_1", lock_dir=tmp_path)
    with lock.acquire(owner="outer") as l1, lock.acquire(owner="inner") as l2:
        assert l2.reentrant and l2.lease_id == l1.lease_id

    # Encrypted vault + profile resolution
    vault = LocalEncryptedVault(vault_path=tmp_path / "secrets.enc", key_path=tmp_path / ".key")
    store = SecretStore(vault=vault)
    store.store("vault:demo/brad", "MySecretPass!")
    assert b"MySecretPass!" not in (tmp_path / "secrets.enc").read_bytes()

    cfg = RockyUserConfig(
        otp_channels={"gmail_brad": OtpChannelConfig(type="gmail_oauth", email="bradree13@gmail.com")},
        identities={"brad": IdentityConfig(display_name="Brad", email="bradree13@gmail.com", default_email_otp="gmail_brad")},
        devices={"b_tab": DeviceConfig(serial="192.168.1.251:5555", role="default")},
        apps={"demo": AppBindingConfig(identity="brad", password_ref="vault:demo/brad")},
    )
    monkeypatch.delenv("ANDROID_SERIAL", raising=False)
    rt = resolve_app_runtime(
        app_slug="demo",
        package_name="com.example.app",
        preferred_otp_kind="email",
        user_config=cfg,
        secret_store=store,
    )
    assert rt.password == "MySecretPass!"
    assert rt.otp_channel_name == "gmail_brad"
    assert rt.device_serial == "192.168.1.251:5555"

    # PHI redactor
    red = LocalPhiRedactor(known_names=["Brad Ree"])
    assert "Brad Ree" not in red.redact_text("Brad Ree bradree13@gmail.com")
