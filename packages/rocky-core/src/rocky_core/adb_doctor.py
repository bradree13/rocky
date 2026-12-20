"""Stage 0: ADB connectivity doctor (USB, Wi-Fi ADB, and macOS Local Network daemon diagnostics)."""

from __future__ import annotations

import platform
import socket
import subprocess
from typing import Literal

from pydantic import BaseModel, Field

from .device import AndroidDevice
from .pool import ConnectedDeviceInfo, find_adb_binary, list_connected_devices
from .viewport import is_system_node

DiagnosisCode = Literal[
    "READY",
    "ADB_BINARY_MISSING",
    "NO_DEVICES",
    "DEVICE_UNAUTHORIZED",
    "DEVICE_LOCKED",
    "MACOS_LOCAL_NETWORK_DAEMON_BLOCK",
    "WIFI_PORT_CLOSED_OR_UNREACHABLE",
    "WIFI_CONNECT_FAILED",
]


class AdbDoctorReport(BaseModel):
    """Structured Stage 0 preflight check result."""

    ok: bool
    code: DiagnosisCode
    adb_path: str
    connected_devices: list[str] = Field(default_factory=list)
    selected_serial: str | None = None
    model: str | None = None
    android_version: str | None = None
    resolution: str | None = None
    clock_format: str | None = None
    screen_on: bool | None = None
    locked: bool | None = None
    foreground_package: str | None = None
    taskbar_packages: list[str] = Field(default_factory=list)
    message: str
    fix_steps: list[str] = Field(default_factory=list)


def probe_tcp_port(host: str, port: int, *, timeout: float = 1.5) -> bool:
    """Test raw TCP reachability to distinguish tablet offline vs. macOS adb daemon block."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _parse_host_port(target: str) -> tuple[str, int] | None:
    if ":" not in target:
        return None
    host, port_str = target.rsplit(":", 1)
    try:
        return host.strip(), int(port_str.strip())
    except ValueError:
        return None


def _run_adb(adb: str, args: list[str], *, timeout: float = 10.0) -> tuple[int, str]:
    proc = subprocess.run(
        [adb, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    return proc.returncode, combined


def run_adb_doctor(
    *,
    target: str | None = None,
    auto_fix: bool = False,
) -> AdbDoctorReport:
    """Run Stage 0 ADB preflight checks and diagnose USB / Wi-Fi / macOS Local Network issues."""
    adb = find_adb_binary()
    rc, ver_out = _run_adb(adb, ["version"])
    if rc != 0:
        return AdbDoctorReport(
            ok=False,
            code="ADB_BINARY_MISSING",
            adb_path=adb,
            message=f"Could not run `adb version` using {adb!r}: {ver_out}",
            fix_steps=[
                "Install Android platform-tools (`brew install android-platform-tools`) "
                "or set ADBUTILS_ADB_PATH."
            ],
        )

    devices: list[ConnectedDeviceInfo] = list_connected_devices()
    ready = [d for d in devices if d.state == "device"]

    # If a Wi-Fi host:port target was specified and isn't already attached, attempt connect & diagnose
    if target and not any(d.serial == target and d.state == "device" for d in devices):
        hp = _parse_host_port(target)
        if hp is not None:
            host, port = hp
            tcp_ok = probe_tcp_port(host, port)
            if not tcp_ok:
                return AdbDoctorReport(
                    ok=False,
                    code="WIFI_PORT_CLOSED_OR_UNREACHABLE",
                    adb_path=adb,
                    connected_devices=[d.serial for d in ready],
                    message=f"TCP {host}:{port} is not reachable.",
                    fix_steps=[
                        f"Verify the tablet is awake on Wi-Fi and its IP is still {host}.",
                        "If the tablet rebooted, connect USB briefly and run: `adb tcpip 5555`.",
                    ],
                )

            _, conn_out = _run_adb(adb, ["connect", target])
            if "connected to" not in conn_out.lower():
                if auto_fix:
                    _run_adb(adb, ["kill-server"])
                    _, conn_out = _run_adb(adb, ["connect", target])

                if "connected to" not in conn_out.lower():
                    if "no route to host" in conn_out.lower() and platform.system() == "Darwin":
                        return AdbDoctorReport(
                            ok=False,
                            code="MACOS_LOCAL_NETWORK_DAEMON_BLOCK",
                            adb_path=adb,
                            connected_devices=[d.serial for d in ready],
                            message=(
                                f"TCP {host}:{port} IS open, but the running `adb` daemon received "
                                "`No route to host` (macOS Local Network privacy block)."
                            ),
                            fix_steps=[
                                f"Run `{adb} kill-server && {adb} connect {target}` in your interactive Terminal.",
                                "Check System Settings -> Privacy & Security -> Local Network and enable your terminal app.",
                            ],
                        )
                    return AdbDoctorReport(
                        ok=False,
                        code="WIFI_CONNECT_FAILED",
                        adb_path=adb,
                        connected_devices=[d.serial for d in ready],
                        message=f"`adb connect {target}` failed: {conn_out}",
                        fix_steps=[
                            "Accept the 'Allow USB debugging' prompt on the tablet screen if visible.",
                            f"Retry `{adb} connect {target}` or plug in via USB.",
                        ],
                    )
            devices = list_connected_devices()
            ready = [d for d in devices if d.state == "device"]

    unauth = [d for d in devices if d.state == "unauthorized"]
    if not ready and unauth:
        return AdbDoctorReport(
            ok=False,
            code="DEVICE_UNAUTHORIZED",
            adb_path=adb,
            message=f"Device {unauth[0].serial} is unauthorized.",
            fix_steps=[
                "Unlock the Android tablet and tap 'Always allow from this computer' on the USB debugging dialog."
            ],
        )

    if not ready:
        return AdbDoctorReport(
            ok=False,
            code="NO_DEVICES",
            adb_path=adb,
            message="No authorized Android devices found via ADB.",
            fix_steps=[
                "Connect a tablet/phone over USB with USB Debugging enabled, OR run `rocky doctor --target <ip>:5555`."
            ],
        )

    serial = target if (target and any(d.serial == target for d in ready)) else ready[0].serial
    dev = AndroidDevice(package_name="", serial=serial)
    model = dev.get_prop("ro.product.model") or "unknown"
    ver = dev.get_prop("ro.build.version.release") or "unknown"
    w, h = dev.screen_size()
    clock = dev.clock_format()
    screen_on = dev.is_screen_on()
    locked = dev.is_locked()
    pkg, _ = dev.current_app()

    taskbar_pkgs: list[str] = []
    if not locked:
        try:
            nodes = dev.dump_nodes()
            taskbar_pkgs = sorted(
                {n.package for n in nodes if is_system_node(n) and n.package != "com.android.systemui"}
            )
        except Exception:
            pass

    if locked:
        return AdbDoctorReport(
            ok=False,
            code="DEVICE_LOCKED",
            adb_path=adb,
            connected_devices=[d.serial for d in ready],
            selected_serial=serial,
            model=model,
            android_version=ver,
            resolution=f"{w}x{h}",
            clock_format=clock,
            screen_on=screen_on,
            locked=True,
            foreground_package=pkg,
            message=f"Device {model} ({serial}) is connected but locked.",
            fix_steps=["Unlock the tablet screen before running `rocky watch-login`."],
        )

    return AdbDoctorReport(
        ok=True,
        code="READY",
        adb_path=adb,
        connected_devices=[d.serial for d in ready],
        selected_serial=serial,
        model=model,
        android_version=ver,
        resolution=f"{w}x{h}",
        clock_format=clock,
        screen_on=screen_on,
        locked=False,
        foreground_package=pkg,
        taskbar_packages=taskbar_pkgs,
        message=f"Connected and ready: {model} (Android {ver}, {w}x{h}, {clock}).",
    )
