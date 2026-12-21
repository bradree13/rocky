"""Hardened ADB / UIAutomator2 device wrapper (Android 16/17 + tablet + WebView safe)."""

from __future__ import annotations

import logging
import os
import re
import shlex
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import uiautomator2 as u2

from .models import DeviceStatus

logger = logging.getLogger("rocky.device")

BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
FOCUS_RE = re.compile(r"mCurrentFocus=Window\{[^\s]+\s+\w+\s+([a-zA-Z0-9_.]+)/([^\s}]+)\}")
FOCUSED_APP_RE = re.compile(
    r"mFocusedApp=ActivityRecord\{[^\s]+\s+\w+\s+([a-zA-Z0-9_.]+)/([^\s}]+)"
)
RESUMED_RE = re.compile(
    r"topResumedActivity=ActivityRecord\{[^\s]+\s+\w+\s+([a-zA-Z0-9_.]+)/([^\s}]+)"
)
WM_SIZE_RE = re.compile(r"(?:Override|Physical)\s+size:\s*(\d+)x(\d+)")


@dataclass(frozen=True)
class UiNode:
    """Flattened representation of an Android Accessibility / UIAutomator XML node."""

    package: str
    class_name: str
    resource_id: str
    text: str
    content_desc: str
    hint: str
    clickable: bool
    focusable: bool
    focused: bool
    enabled: bool
    selected: bool
    password: bool
    scrollable: bool
    bounds: tuple[int, int, int, int]

    @property
    def center(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bounds
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    @property
    def width(self) -> int:
        return max(0, self.bounds[2] - self.bounds[0])

    @property
    def height(self) -> int:
        return max(0, self.bounds[3] - self.bounds[1])

    @property
    def label(self) -> str:
        return (self.text or self.content_desc or self.hint).strip()

    @property
    def short_class(self) -> str:
        return self.class_name.rsplit(".", 1)[-1]

    @property
    def short_id(self) -> str:
        return self.resource_id.rsplit("/", 1)[-1] if self.resource_id else ""


class DeviceError(RuntimeError):
    """Raised when ADB or UIAutomator2 interaction fails."""


class AndroidDevice:
    """Thin, safe wrapper around uiautomator2 avoiding Android 16/17 d.info & app_current bugs."""

    def __init__(
        self,
        *,
        package_name: str,
        serial: str | None = None,
        ui_timeout_seconds: float = 20.0,
    ) -> None:
        self.package_name = package_name
        self.serial = serial or os.environ.get("ANDROID_SERIAL") or None
        self.ui_timeout_seconds = ui_timeout_seconds
        self._device: u2.Device | None = None
        self._screen_size: tuple[int, int] | None = None

    @property
    def d(self) -> u2.Device:
        if self._device is None:
            try:
                self._device = u2.connect(self.serial) if self.serial else u2.connect()
                self._device.implicitly_wait(self.ui_timeout_seconds)
            except Exception as exc:
                raise DeviceError(f"Failed to connect to Android device via ADB: {exc}") from exc
        return self._device

    def reset_connection(self) -> None:
        self._device = None
        self._screen_size = None

    def resolved_serial(self) -> str:
        if self.serial:
            return self.serial
        return str(self.d.serial)

    def shell(self, command: str) -> str:
        res = self.d.shell(command)
        return (res.output or "").strip()

    def get_prop(self, prop: str) -> str:
        return self.shell(f"getprop {prop}")

    def screen_size(self) -> tuple[int, int]:
        if self._screen_size is not None:
            return self._screen_size
        out = self.shell("wm size")
        matches = WM_SIZE_RE.findall(out)
        if matches:
            w, h = int(matches[-1][0]), int(matches[-1][1])
            self._screen_size = (w, h)
            return self._screen_size
        return (800, 1280)

    def tablet_epoch_seconds(self) -> float:
        """Return current Unix epoch seconds from the tablet's own clock (avoids host/tablet skew)."""
        try:
            out = self.shell("date +%s").strip()
            if out.isdigit():
                return float(int(out))
        except Exception:
            pass
        return time.time()

    def clock_format(self) -> str:
        out = self.shell("settings get system time_12_24").strip()
        if out == "24":
            return "24h"
        if out == "12":
            return "12h"
        return "unknown"

    def is_screen_on(self) -> bool:
        out = self.shell("dumpsys power | grep -E 'mWakefulness=|Display Power:'")
        if "mWakefulness=Awake" in out or "state=ON" in out:
            return True
        if "mWakefulness=Asleep" in out or "mWakefulness=Dozing" in out or "state=OFF" in out:
            return False
        out2 = self.shell("dumpsys input_method | grep mInteractive")
        return "mInteractive=true" in out2

    def is_locked(self) -> bool:
        out = self.shell(
            "dumpsys window | grep -E 'mDreamingLockscreen=|isStatusBarKeyguard=|mShowingLockscreen='"
        )
        if (
            "mDreamingLockscreen=true" in out
            or "isStatusBarKeyguard=true" in out
            or "mShowingLockscreen=true" in out
        ):
            return True
        out2 = self.shell("dumpsys trust | grep -E 'deviceLocked='")
        if "deviceLocked=1" in out2 or "deviceLocked=true" in out2:
            return True
        return False

    def wake_screen(self) -> None:
        if not self.is_screen_on():
            self.shell("input keyevent KEYCODE_WAKEUP")
            time.sleep(0.8)

    def current_app(self) -> tuple[str | None, str | None]:
        """Return (package, activity) using dumpsys first to avoid stale u2.app_current() on Android 16."""
        win_out = self.shell("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'")
        for pattern in (FOCUS_RE, FOCUSED_APP_RE):
            m = pattern.search(win_out)
            if m:
                return m.group(1), m.group(2)

        act_out = self.shell("dumpsys activity activities | grep -E 'topResumedActivity'")
        m = RESUMED_RE.search(act_out)
        if m:
            return m.group(1), m.group(2)

        info = self.d.app_current()
        return info.get("package"), info.get("activity")

    def is_app_installed(self, package_name: str | None = None) -> bool:
        pkg = package_name or self.package_name
        out = self.shell(f"pm path {shlex.quote(pkg)}")
        return out.startswith("package:")

    def launch_app(
        self,
        package_name: str | None = None,
        *,
        stop_first: bool = False,
        wait: float = 1.8,
    ) -> None:
        pkg = package_name or self.package_name
        if stop_first:
            self.d.app_stop(pkg)
            time.sleep(0.8)
        self.d.app_start(pkg)
        if wait > 0:
            time.sleep(wait)

    def open_url(
        self,
        url: str,
        package_name: str | None = None,
        *,
        wait: float = 2.8,
    ) -> None:
        """Open a URL directly inside the target Android app via ACTION_VIEW intent.

        Useful for jumping directly into sub-apps and bypassing tablet-unsupported splash banners.
        """
        pkg = package_name or self.package_name
        self.shell(
            f"am start -a android.intent.action.VIEW -d {shlex.quote(url)} {shlex.quote(pkg)}"
        )
        if wait > 0:
            time.sleep(wait)

    def dump_xml(self) -> str:
        return self.d.dump_hierarchy()

    def dump_nodes(self) -> list[UiNode]:
        return parse_hierarchy(self.dump_xml())

    def tap_node(self, node: UiNode, pause: float = 0.6) -> None:
        x, y = node.center
        self.d.click(x, y)
        if pause > 0:
            time.sleep(pause)

    def tap_xy(self, x: int, y: int, pause: float = 0.6) -> None:
        self.d.click(x, y)
        if pause > 0:
            time.sleep(pause)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: float = 0.35) -> None:
        self.d.swipe(x1, y1, x2, y2, duration=duration)
        time.sleep(0.4)

    def nudge_webview(self) -> None:
        """Tiny vertical swipe to wake Android Chromium WebView's lazy Accessibility tree."""
        w, h = self.screen_size()
        cx = w // 2
        cy = h // 2
        self.d.swipe(cx, cy, cx, cy + 30, duration=0.12)
        time.sleep(0.45)

    def dismiss_autofill_dialog(self) -> bool:
        """Dismiss Android/Chrome/Google Password Manager saved-password prompts if visible."""
        dismissed_any = False
        for _ in range(3):
            dismissed = False
            cancel = self.d(resourceId="android:id/autofill_dialog_no")
            if cancel.exists(timeout=0.35):
                cancel.click()
                time.sleep(0.4)
                dismissed = True
            else:
                close = self.d(resourceId="android:id/closeButton")
                gms_title = self.d(resourceId="com.google.android.gms:id/title")
                if close.exists(timeout=0.25) and gms_title.exists(timeout=0.25):
                    close.click()
                    time.sleep(0.4)
                    dismissed = True
            if not dismissed:
                chrome_sheet = self.d(resourceId="com.android.chrome:id/sheet_title")
                chrome_cancel = self.d(resourceId="com.android.chrome:id/cancel_button")
                if chrome_sheet.exists(timeout=0.25) and chrome_cancel.exists(timeout=0.25):
                    chrome_cancel.click()
                    time.sleep(0.4)
                    dismissed = True
            if not dismissed:
                break
            dismissed_any = True
        return dismissed_any

    def set_field_text(self, node: UiNode, value: str, *, clear_first: bool = True) -> None:
        """Focus a field via bounds and enter text safely (WebView + native + RN compatible)."""
        self.tap_node(node, pause=0.45)
        self.dismiss_autofill_dialog()

        has_real_text = bool(node.text and node.text != node.hint)

        if node.resource_id:
            for selector in (
                self.d(resourceId=node.resource_id, className=node.class_name),
                self.d(resourceId=node.resource_id),
            ):
                try:
                    if selector.exists(timeout=1.5):
                        if clear_first and has_real_text:
                            try:
                                selector.clear_text()
                            except Exception:
                                pass
                        selector.set_text(value)
                        time.sleep(0.3)
                        if node.password:
                            return
                        try:
                            entered = (selector.get_text() or "").strip()
                            if entered == value:
                                return
                        except Exception:
                            return
                except Exception:
                    pass

        # Safe fallback using adb shell input text (reliable across Chromium WebViews).
        if clear_first and has_real_text:
            self.tap_node(node, pause=0.25)
            del_count = max(len(node.text) + 4, 12)
            dels = " ".join(["KEYCODE_DEL"] * min(del_count, 40))
            self.shell(f"input keyevent KEYCODE_MOVE_END {dels}")
            time.sleep(0.2)
        encoded = value.replace(" ", "%s")
        self.shell(f"input text {shlex.quote(encoded)}")
        time.sleep(0.4)

    def press_back(self, pause: float = 0.6) -> None:
        self.d.press("back")
        if pause > 0:
            time.sleep(pause)

    def press_enter(self, pause: float = 0.5) -> None:
        self.shell("input keyevent KEYCODE_ENTER")
        if pause > 0:
            time.sleep(pause)

    def hide_keyboard(self) -> None:
        self.shell("input keyevent KEYCODE_ESCAPE")

    def get_status(
        self,
        *,
        detected_screen: str = "unknown",
        signed_in_user: str | None = None,
        active_lease_owner: str | None = None,
    ) -> DeviceStatus:
        pkg, act = self.current_app()
        w, h = self.screen_size()
        clock = self.clock_format()
        clock_val = clock if clock in {"12h", "24h"} else "unknown"
        return DeviceStatus(
            serial=self.resolved_serial(),
            model=self.get_prop("ro.product.model") or "unknown",
            android_version=self.get_prop("ro.build.version.release") or "unknown",
            screen_on=self.is_screen_on(),
            locked=self.is_locked(),
            screen_width=w,
            screen_height=h,
            clock_format=clock_val,  # type: ignore[arg-type]
            app_installed=self.is_app_installed(),
            current_package=pkg,
            current_activity=act,
            detected_screen=detected_screen,
            signed_in_user=signed_in_user,
            active_lease_owner=active_lease_owner,
        )


def parse_hierarchy(xml_text: str) -> list[UiNode]:
    """Parse UIAutomator2 XML dump into a flat list of UiNode instances."""
    if not xml_text or not xml_text.strip():
        return []
    root = ET.fromstring(xml_text)
    nodes: list[UiNode] = []
    for elem in root.iter("node"):
        m = BOUNDS_RE.match(elem.attrib.get("bounds", ""))
        bounds = (
            (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))
            if m
            else (0, 0, 0, 0)
        )
        nodes.append(
            UiNode(
                package=elem.attrib.get("package", ""),
                class_name=elem.attrib.get("class", ""),
                resource_id=elem.attrib.get("resource-id", ""),
                text=elem.attrib.get("text", ""),
                content_desc=elem.attrib.get("content-desc", ""),
                hint=elem.attrib.get("hint", ""),
                clickable=elem.attrib.get("clickable", "false") == "true",
                focusable=elem.attrib.get("focusable", "false") == "true",
                focused=elem.attrib.get("focused", "false") == "true",
                enabled=elem.attrib.get("enabled", "true") == "true",
                selected=elem.attrib.get("selected", "false") == "true",
                password=elem.attrib.get("password", "false") == "true",
                scrollable=elem.attrib.get("scrollable", "false") == "true",
                bounds=bounds,
            )
        )
    return nodes
