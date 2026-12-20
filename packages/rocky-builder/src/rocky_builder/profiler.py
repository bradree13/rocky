"""Stage 1: Multi-device & Android app UI stack profiler."""

from __future__ import annotations

import re
import shlex
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from rocky_core.device import AndroidDevice, UiNode
from rocky_core.library_loader import discover_bridges
from rocky_core.selectors import find_edit_texts
from rocky_core.viewport import app_nodes, is_system_node

UiStackKind = Literal[
    "native_android",
    "jetpack_compose",
    "react_native",
    "webview_hybrid",
    "flutter",
    "opaque_canvas",
]
InitialScreenKind = Literal[
    "authenticated_shell",
    "login_form",
    "welcome_gate",
    "tablet_banner",
    "unknown",
]

VERSION_NAME_RE = re.compile(r"versionName=([^\s]+)")
VERSION_CODE_RE = re.compile(r"versionCode=(\d+)")
DASH_TESTID_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)+$")


class AppProfile(BaseModel):
    """Structured Stage 1 telemetry for a connected device and foreground Android app."""

    serial: str
    model: str
    android_version: str
    screen_width: int
    screen_height: int
    clock_format: Literal["12h", "24h", "unknown"] = "unknown"
    screen_on: bool = True
    locked: bool = False
    taskbar_packages: list[str] = Field(default_factory=list)
    package_name: str
    activity: str | None = None
    app_label: str
    version_name: str | None = None
    version_code: str | None = None
    ui_stack: UiStackKind = "native_android"
    requires_webview_nudge: bool = False
    accessibility_density: float = 0.0
    tablet_unsupported_banner: bool = False
    initial_screen_kind: InitialScreenKind = "unknown"
    existing_library_match: str | None = None
    warnings: list[str] = Field(default_factory=list)


def classify_ui_stack(
    nodes: Sequence[UiNode],
    *,
    package_name: str,
) -> tuple[UiStackKind, float]:
    """Classify UI rendering stack and Accessibility Density Score (0.0 - 1.0)."""
    anodes = app_nodes(nodes, package_name)
    if not anodes:
        return "opaque_canvas", 0.0

    meaningful = [
        n
        for n in anodes
        if n.label or n.clickable or "EditText" in n.class_name or bool(n.short_id)
    ]
    density = round(min(1.0, len(meaningful) / max(len(anodes), 1)), 3)

    if len(meaningful) < 4:
        return "opaque_canvas", density

    classes = [n.class_name for n in anodes]
    short_ids = [n.short_id for n in anodes if n.short_id]

    if any("flutter" in c.lower() for c in classes):
        return "flutter", density

    has_webview = any(n.short_class == "WebView" or "webkit.WebView" in n.class_name for n in anodes)
    webview_ratio = sum(1 for n in anodes if n.short_class == "WebView") / max(len(anodes), 1)
    if has_webview and (webview_ratio >= 0.02 or any("chromium" in c.lower() for c in classes)):
        return "webview_hybrid", density

    dash_id_count = sum(1 for sid in short_ids if DASH_TESTID_RE.match(sid))
    if any("facebook.react" in c.lower() for c in classes) or (
        len(short_ids) >= 3 and dash_id_count / max(len(short_ids), 1) >= 0.5
    ):
        return "react_native", density

    # Jetpack Compose typically renders many android.view.View nodes with zero resource-ids
    # and rich content-desc / TextView children.
    view_ratio = sum(1 for n in anodes if n.class_name == "android.view.View") / max(len(anodes), 1)
    id_ratio = len(short_ids) / max(len(anodes), 1)
    if view_ratio >= 0.35 and id_ratio < 0.25:
        return "jetpack_compose", density

    return "native_android", density


def detect_tablet_unsupported_banner(nodes: Sequence[UiNode], *, package_name: str) -> bool:
    """Detect blocking tablet form-factor banners (e.g. Amazon Pharmacy tablet gate)."""
    for n in app_nodes(nodes, package_name):
        low = n.label.lower()
        if "tablet" in low and any(
            phrase in low
            for phrase in ("not yet supported", "not supported", "unavailable on tablet", "use a phone")
        ):
            return True
    return False


def classify_initial_screen(nodes: Sequence[UiNode], *, package_name: str) -> InitialScreenKind:
    """Heuristically classify whether the current screen is signed-in, login, welcome, or gated."""
    if detect_tablet_unsupported_banner(nodes, package_name=package_name):
        return "tablet_banner"

    anodes = app_nodes(nodes, package_name)
    labels_low = [n.label.lower() for n in anodes if n.label]
    edits = find_edit_texts(anodes, package=package_name)
    has_password = any(e.password or "password" in f"{e.resource_id} {e.hint} {e.text}".lower() for e in edits)
    has_email_input = any(
        any(k in f"{e.resource_id} {e.hint} {e.content_desc}".lower() for k in ("email", "username", "phone"))
        for e in edits
    )
    if has_password or (
        has_email_input
        and any(p in lbl for lbl in labels_low for p in ("sign in", "log in", "send code", "continue"))
    ):
        return "login_form"

    # Bottom navigation / authenticated tab shell detection
    selected_tabs = [
        n
        for n in anodes
        if (n.selected or "tab" in n.short_id.lower() or "navigation_bar_item" in n.short_id.lower())
        and n.bounds[1] > 0
    ]
    if len(selected_tabs) >= 2 and not any(
        lbl in {"sign in", "log in", "create account", "get started"} for lbl in labels_low[:8]
    ):
        return "authenticated_shell"

    if any(
        lbl in {"sign in", "log in", "sign in to your account", "get started", "use another account"}
        for lbl in labels_low
    ):
        return "welcome_gate"

    return "unknown"


def _infer_app_label(package_name: str, dumpsys_pkg: str) -> str:
    m = re.search(r"application-label(?:-[a-zA-Z_-]+)?:'([^']+)'", dumpsys_pkg)
    if m:
        return m.group(1).strip()
    tail = package_name.rsplit(".", 1)[-1]
    return tail.replace("_", " ").replace("-", " ").title() or package_name


def profile_foreground_app(
    device: AndroidDevice,
    *,
    repo_root: Path | None = None,
) -> AppProfile:
    """Run Stage 1 profiling on the connected Android device's foreground application."""
    w, h = device.screen_size()
    clock = device.clock_format()
    clock_val = clock if clock in {"12h", "24h"} else "unknown"
    screen_on = device.is_screen_on()
    locked = device.is_locked()
    pkg, activity = device.current_app()
    package_name = pkg or device.package_name or "unknown"

    nodes = device.dump_nodes()
    taskbar_pkgs = sorted({n.package for n in nodes if is_system_node(n) and n.package != "com.android.systemui"})

    ui_stack, density = classify_ui_stack(nodes, package_name=package_name)
    requires_nudge = False
    if ui_stack == "webview_hybrid" and density < 0.25:
        device.nudge_webview()
        nudged_nodes = device.dump_nodes()
        nudged_stack, nudged_density = classify_ui_stack(nudged_nodes, package_name=package_name)
        if nudged_density > density:
            requires_nudge = True
            nodes = nudged_nodes
            ui_stack, density = nudged_stack, nudged_density

    dumpsys_pkg = device.shell(f"dumpsys package {shlex.quote(package_name)}") if package_name != "unknown" else ""
    v_name_m = VERSION_NAME_RE.search(dumpsys_pkg)
    v_code_m = VERSION_CODE_RE.search(dumpsys_pkg)

    tablet_banner = detect_tablet_unsupported_banner(nodes, package_name=package_name)
    initial_screen = classify_initial_screen(nodes, package_name=package_name)

    existing_match: str | None = None
    for slug, bridge in discover_bridges(repo_root=repo_root).items():
        if bridge.spec.package_name == package_name:
            existing_match = slug
            break

    warnings: list[str] = []
    if locked:
        warnings.append("Device screen is currently locked; unlock before exploring.")
    if ui_stack == "opaque_canvas":
        warnings.append(
            "Low Accessibility density detected (Canvas/FLAG_SECURE/game UI). "
            "UIAutomator2 automation may be limited."
        )
    if tablet_banner:
        warnings.append(
            "Tablet-unsupported banner detected. Consider supplying an ACTION_VIEW deep-link URL."
        )
    if taskbar_pkgs:
        warnings.append(
            f"Android 16 launcher taskbar detected ({', '.join(taskbar_pkgs)}); "
            "rocky-core app_nodes() filtering will exclude taskbar nodes automatically."
        )

    return AppProfile(
        serial=device.resolved_serial(),
        model=device.get_prop("ro.product.model") or "unknown",
        android_version=device.get_prop("ro.build.version.release") or "unknown",
        screen_width=w,
        screen_height=h,
        clock_format=clock_val,  # type: ignore[arg-type]
        screen_on=screen_on,
        locked=locked,
        taskbar_packages=taskbar_pkgs,
        package_name=package_name,
        activity=activity,
        app_label=_infer_app_label(package_name, dumpsys_pkg),
        version_name=v_name_m.group(1) if v_name_m else None,
        version_code=v_code_m.group(1) if v_code_m else None,
        ui_stack=ui_stack,
        requires_webview_nudge=requires_nudge,
        accessibility_density=density,
        tablet_unsupported_banner=tablet_banner,
        initial_screen_kind=initial_screen,
        existing_library_match=existing_match,
        warnings=warnings,
    )
