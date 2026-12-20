"""Multi-tablet ADB DevicePool and package-aware auto-routing."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass

from .device import AndroidDevice, DeviceError

ADB_DEVICE_LINE_RE = re.compile(r"^([^\s]+)\s+(device|offline|unauthorized)\b(.*)$")


@dataclass(frozen=True)
class ConnectedDeviceInfo:
    serial: str
    state: str
    model: str = "unknown"
    product: str = "unknown"
    transport_id: str | None = None


def find_adb_binary() -> str:
    env_adb = os.environ.get("ADBUTILS_ADB_PATH")
    if env_adb and os.path.isfile(env_adb):
        return env_adb
    which_adb = shutil.which("adb")
    if which_adb:
        return which_adb
    local_adb = os.path.expanduser("~/.local/bin/adb")
    if os.path.isfile(local_adb):
        return local_adb
    return "adb"


def list_connected_devices() -> list[ConnectedDeviceInfo]:
    """Enumerate attached ADB devices via `adb devices -l`."""
    adb = find_adb_binary()
    try:
        proc = subprocess.run(
            [adb, "devices", "-l"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeviceError(f"Failed to execute `{adb} devices -l`: {exc}") from exc

    devices: list[ConnectedDeviceInfo] = []
    for raw_line in (proc.stdout or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices"):
            continue
        m = ADB_DEVICE_LINE_RE.match(line)
        if not m:
            continue
        serial, state, rest = m.group(1), m.group(2), m.group(3)
        kv = dict(re.findall(r"(\w+):([^\s]+)", rest))
        devices.append(
            ConnectedDeviceInfo(
                serial=serial,
                state=state,
                model=kv.get("model", "unknown"),
                product=kv.get("product", "unknown"),
                transport_id=kv.get("transport_id"),
            )
        )
    return devices


class DevicePool:
    """Resolves which connected Android tablet hosts a target package."""

    def __init__(self, *, cache_ttl_seconds: float = 60.0) -> None:
        self.cache_ttl_seconds = cache_ttl_seconds
        self._pkg_cache: dict[str, tuple[str, float]] = {}

    def _has_package(self, serial: str, package_name: str) -> bool:
        adb = find_adb_binary()
        try:
            proc = subprocess.run(
                [adb, "-s", serial, "shell", "pm", "path", package_name],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            return (proc.stdout or "").strip().startswith("package:")
        except (OSError, subprocess.SubprocessError):
            return False

    def resolve_serial(
        self,
        *,
        package_name: str,
        preferred_serial: str | None = None,
    ) -> str:
        """Select device serial: explicit -> env -> cached -> package-installed -> single device."""
        if preferred_serial:
            return preferred_serial
        env_serial = os.environ.get("ANDROID_SERIAL")
        if env_serial:
            return env_serial

        now = time.monotonic()
        cached = self._pkg_cache.get(package_name)
        if cached and (now - cached[1]) <= self.cache_ttl_seconds:
            return cached[0]

        ready = [d for d in list_connected_devices() if d.state == "device"]
        if not ready:
            raise DeviceError(
                "No authorized Android devices connected via ADB. "
                "Connect a tablet/phone and verify `adb devices`."
            )
        if len(ready) == 1:
            serial = ready[0].serial
            self._pkg_cache[package_name] = (serial, now)
            return serial

        for dev in ready:
            if self._has_package(dev.serial, package_name):
                self._pkg_cache[package_name] = (dev.serial, now)
                return dev.serial

        raise DeviceError(
            f"Multiple Android devices connected ({[d.serial for d in ready]}), "
            f"none with package '{package_name}' installed. Configure a device serial in "
            "~/.config/rocky/config.yaml."
        )

    def get_device(
        self,
        *,
        package_name: str,
        preferred_serial: str | None = None,
        ui_timeout_seconds: float = 20.0,
    ) -> AndroidDevice:
        serial = self.resolve_serial(
            package_name=package_name,
            preferred_serial=preferred_serial,
        )
        return AndroidDevice(
            package_name=package_name,
            serial=serial,
            ui_timeout_seconds=ui_timeout_seconds,
        )
