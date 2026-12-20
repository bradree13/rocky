"""Google Voice navigation helpers built on rocky-core."""

from __future__ import annotations

import time
from collections.abc import Sequence

from rocky_core.device import AndroidDevice, UiNode
from rocky_core.navigation import (
    DeviceLockedError,
    SessionRequiredError,
    page_fingerprint as _core_page_fingerprint,
    scroll_down,
    scroll_up,
    wait_settled as _core_wait_settled,
)

from ..selectors import (
    GOOGLE_VOICE_PACKAGE,
    RID_NAV_SELECTED_LABEL,
    RID_NAV_UNSELECTED_LABEL,
    detect_screen,
    find_by_label,
    find_clickable_ancestor,
    is_authenticated_shell,
    is_in_google_voice,
)

__all__ = [
    "DeviceLockedError",
    "SessionRequiredError",
    "ensure_google_voice_shell",
    "navigate_to_messages",
    "navigate_to_tab",
    "navigate_to_voicemail",
    "page_fingerprint",
    "scroll_page_down",
    "scroll_page_up",
    "wait_settled",
]


def wait_settled(device: AndroidDevice, timeout: float = 10.0, poll: float = 0.5) -> list[UiNode]:
    return _core_wait_settled(device, package_name=GOOGLE_VOICE_PACKAGE, timeout=timeout, poll=poll)


def ensure_google_voice_shell(device: AndroidDevice, timeout: float = 18.0) -> list[UiNode]:
    device.wake_screen()
    if device.is_locked():
        raise DeviceLockedError("The Android device is locked. Please unlock it first.")

    nodes = device.dump_nodes()
    pkg, _ = device.current_app()
    screen = detect_screen(nodes, pkg)
    if is_authenticated_shell(nodes):
        return nodes
    if screen == "sign_in":
        raise SessionRequiredError("Google Voice is not signed in on the Android device.")

    if is_in_google_voice(nodes, pkg):
        for _ in range(5):
            device.press_back(pause=0.8)
            nodes = device.dump_nodes()
            pkg, _ = device.current_app()
            screen = detect_screen(nodes, pkg)
            if is_authenticated_shell(nodes):
                return nodes
            if screen == "sign_in":
                raise SessionRequiredError("Google Voice is not signed in on the Android device.")

    device.launch_app(GOOGLE_VOICE_PACKAGE, stop_first=False)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        nodes = device.dump_nodes()
        pkg, _ = device.current_app()
        screen = detect_screen(nodes, pkg)
        if is_authenticated_shell(nodes):
            return nodes
        if screen == "sign_in":
            raise SessionRequiredError("Google Voice is not signed in on the Android device.")
        if is_in_google_voice(nodes, pkg) and screen in {"message_thread", "new_message", "voicemail_detail"}:
            device.press_back(pause=0.8)
            continue
        time.sleep(0.7)

    raise SessionRequiredError(f"Could not reach Google Voice main screen (last screen: {screen}).")


def navigate_to_tab(device: AndroidDevice, tab_name: str, *, pause: float = 1.4) -> list[UiNode]:
    nodes = ensure_google_voice_shell(device)
    target = tab_name.strip().lower()
    label_node = next(
        (
            n
            for n in nodes
            if n.package == GOOGLE_VOICE_PACKAGE
            and n.short_id in {RID_NAV_SELECTED_LABEL, RID_NAV_UNSELECTED_LABEL}
            and n.text.strip().lower() == target
        ),
        None,
    )
    if label_node is None:
        label_node = find_by_label(nodes, (tab_name,), exact=True)
    if label_node is None:
        raise RuntimeError(f"Could not find Google Voice '{tab_name}' tab.")

    if label_node.short_id == RID_NAV_SELECTED_LABEL:
        return wait_settled(device, timeout=8.0)

    device.tap_node(find_clickable_ancestor(nodes, label_node), pause=pause)
    return wait_settled(device, timeout=10.0)


def navigate_to_messages(device: AndroidDevice) -> list[UiNode]:
    return navigate_to_tab(device, "Messages")


def navigate_to_voicemail(device: AndroidDevice) -> list[UiNode]:
    return navigate_to_tab(device, "Voicemail")


def scroll_page_down(device: AndroidDevice, scale: float = 0.65, pause: float = 0.85) -> None:
    scroll_down(device, fraction=scale, pause=pause)


def scroll_page_up(device: AndroidDevice, scale: float = 0.65, pause: float = 0.85) -> None:
    scroll_up(device, fraction=scale, pause=pause)


def page_fingerprint(nodes: Sequence[UiNode], **_kwargs: object) -> tuple[str, ...]:
    return _core_page_fingerprint(nodes, package_name=GOOGLE_VOICE_PACKAGE)
