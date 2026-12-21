"""Secret-safe atomic Android tablet driver invoked by Antigravity (`rocky driver ...`).

Every successful mutating action records its verified `SelectorChain` and pre-action
screen fingerprint (`when_screen_has`) into a JSONL trace file so Rocky can lock a
zero-token deterministic `login.lock.json` immediately after Antigravity succeeds.
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
import time
from pathlib import Path
from typing import Any

from .device import AndroidDevice, UiNode
from .login_recipe import FieldSlot
from .otp.base import OtpFetchError
from .otp.tablet_app import OnTabletOtpProvider
from .playbook import DriverTraceEvent, append_driver_trace, load_driver_trace
from .profiles import RockyUserConfig
from .secrets import SecretStore
from .selectors import Locator, SelectorChain
from .viewport import app_nodes

GENERIC_ANDROID_IDS = frozenset(
    {
        "action_bar_root",
        "content",
        "decor_content_parent",
        "navigationbarbackground",
        "statusbarbackground",
        "autofill_save",
        "floating_popup_container",
        "custompanel",
        "parentpanel",
        "contentpanel",
        "toppanel",
        "buttonpanel",
    }
)

UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)


def is_stable_resource_id(short_id: str) -> bool:
    if not short_id:
        return False
    low = short_id.lower()
    if low in GENERIC_ANDROID_IDS:
        return False
    if UUID_RE.search(short_id):
        return False
    return True


def screen_fingerprint(nodes: list[UiNode], package_name: str, *, limit: int = 4) -> list[Locator]:
    """Extract stable `when_screen_has` locators from the current foreground screen."""
    pool = app_nodes(nodes, package_name) if package_name else nodes
    seen: set[str] = set()
    out: list[Locator] = []
    for n in pool:
        sid = n.short_id
        if is_stable_resource_id(sid) and sid not in seen:
            seen.add(sid)
            out.append(Locator(resource_id=sid))
            if len(out) >= limit:
                return out
    for n in pool:
        lbl = n.content_desc or n.text
        if lbl and len(lbl) <= 40 and not n.password and lbl not in seen:
            seen.add(lbl)
            out.append(Locator(text=lbl))
            if len(out) >= limit:
                return out
    return out


def node_to_selector_chain(node: UiNode, *, clickable_only: bool = True) -> list[Locator]:
    """Build a resilient ranked SelectorChain for a live tapped/filled UiNode."""
    chain: list[Locator] = []
    is_edit = "edittext" in node.class_name.lower()
    if is_stable_resource_id(node.short_id):
        chain.append(Locator(resource_id=node.short_id, clickable_only=clickable_only))
    if node.content_desc and len(node.content_desc) <= 60:
        chain.append(Locator(content_desc=node.content_desc, clickable_only=clickable_only))
    if not is_edit and not node.password and node.text and len(node.text) <= 60:
        chain.append(Locator(text=node.text, clickable_only=clickable_only))
    if is_edit:
        chain.append(Locator(class_name="EditText", clickable_only=False))
    return chain


class RockyTabletDriver:
    """Atomic, trace-recording tablet driver for Antigravity live execution."""

    def __init__(
        self,
        *,
        serial: str,
        package_name: str = "",
        trace_log: Path | None = None,
        config_path: Path | None = None,
    ) -> None:
        self.serial = serial
        self.package_name = package_name
        self.trace_log = trace_log
        self.config_path = config_path
        self.dev = AndroidDevice(package_name=package_name, serial=serial)

    def _current_pkg(self) -> str:
        pkg, _ = self.dev.current_app()
        return pkg or self.package_name

    def _resolve_node(
        self,
        nodes: list[UiNode],
        *,
        package_name: str,
        resource_id: str | None = None,
        content_desc: str | None = None,
        text: str | None = None,
        class_name: str | None = None,
        clickable_only: bool = False,
    ) -> UiNode | None:
        locators: list[Locator] = []
        if resource_id:
            locators.append(Locator(resource_id=resource_id, clickable_only=clickable_only))
            if clickable_only:
                locators.append(Locator(resource_id=resource_id, clickable_only=False))
        if content_desc:
            locators.append(Locator(content_desc=content_desc, clickable_only=clickable_only))
            if clickable_only:
                locators.append(Locator(content_desc=content_desc, clickable_only=False))
        if text:
            locators.append(Locator(text=text, clickable_only=clickable_only))
            if clickable_only:
                locators.append(Locator(text=text, clickable_only=False))
        if class_name:
            locators.append(Locator(class_name=class_name, clickable_only=False))
        if not locators:
            return None
        chain = SelectorChain(name="driver_resolve", candidates=locators)
        found = chain.resolve(nodes, package=package_name or None)
        if found is not None:
            return found
        # Fallback across all nodes (handles dialogs / WebViews with alternate package attr)
        return chain.resolve(nodes, package=None)

    def inspect(self, *, max_elements: int = 45) -> dict[str, Any]:
        """Dump a compact, clean summary of the current screen on the tablet."""
        self.dev.wake_screen()
        pkg, activity = self.dev.current_app()
        nodes = self.dev.dump_nodes()
        pool = app_nodes(nodes, pkg) if pkg else nodes
        if not pool:
            pool = nodes

        elements: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str, tuple[int, int, int, int]]] = set()
        for n in pool:
            sid = n.short_id if is_stable_resource_id(n.short_id) else ""
            is_edit = "edittext" in n.class_name.lower()
            desc = n.content_desc.strip()
            txt = "[PASSWORD]" if n.password else n.text.strip()
            if not (sid or desc or txt or n.clickable or is_edit):
                continue
            key = (sid, desc, txt[:40], n.bounds)
            if key in seen:
                continue
            seen.add(key)
            entry: dict[str, Any] = {
                "class": n.short_class,
                "clickable": n.clickable,
                "bounds": list(n.bounds),
                "center": list(n.center),
            }
            if sid:
                entry["id"] = sid
            if desc:
                entry["desc"] = desc[:80]
            if txt:
                entry["text"] = txt[:80]
            if is_edit:
                entry["editable"] = True
            if n.password:
                entry["password"] = True
            elements.append(entry)
            if len(elements) >= max_elements:
                break

        return {
            "ok": True,
            "package": pkg or "",
            "activity": activity or "",
            "element_count": len(elements),
            "elements": elements,
        }

    def launch(self, *, package_name: str, url: str | None = None, wait: float = 2.0) -> dict[str, Any]:
        """Launch an app or open an ACTION_VIEW deep link."""
        self.dev.wake_screen()
        self.dev.dismiss_autofill_dialog()
        if url:
            self.dev.open_url(url, package_name, wait=wait)
        else:
            self.dev.launch_app(package_name, wait=wait)
        pkg, activity = self.dev.current_app()
        append_driver_trace(
            self.trace_log,
            DriverTraceEvent(
                action="launch",
                package_name=package_name,
                url=url,
                note=f"Launched {url or package_name}",
            ),
        )
        return {"ok": True, "package": pkg or package_name, "activity": activity or "", "screen": self.inspect(max_elements=35)}

    def tap(
        self,
        *,
        resource_id: str | None = None,
        content_desc: str | None = None,
        text: str | None = None,
        xy: tuple[int, int] | None = None,
        pause: float = 1.2,
    ) -> dict[str, Any]:
        """Tap a UI element (preferring semantic selectors) and record its SelectorChain."""
        self.dev.wake_screen()
        pkg = self._current_pkg()
        nodes = self.dev.dump_nodes()
        fp = screen_fingerprint(nodes, pkg)

        if xy is not None:
            self.dev.tap_xy(xy[0], xy[1], pause=pause)
            append_driver_trace(
                self.trace_log,
                DriverTraceEvent(
                    action="tap",
                    package_name=pkg,
                    when_screen_has=fp,
                    selector_chain=[],
                    note=f"Tapped coordinates ({xy[0]},{xy[1]})",
                ),
            )
            return {"ok": True, "tapped": f"xy({xy[0]},{xy[1]})", "screen": self.inspect(max_elements=35)}

        node = self._resolve_node(
            nodes,
            package_name=pkg,
            resource_id=resource_id,
            content_desc=content_desc,
            text=text,
            clickable_only=True,
        )
        if node is None:
            return {
                "ok": False,
                "error": (
                    f"Element not found on {pkg} "
                    f"(id={resource_id!r}, desc={content_desc!r}, text={text!r}). "
                    "Run `rocky driver inspect` to see current elements."
                ),
            }

        chain = node_to_selector_chain(node, clickable_only=True)
        self.dev.tap_node(node, pause=pause)
        append_driver_trace(
            self.trace_log,
            DriverTraceEvent(
                action="tap",
                package_name=pkg,
                when_screen_has=fp,
                selector_chain=chain,
                note=f"Tapped '{node.label or node.short_id}'",
            ),
        )
        return {
            "ok": True,
            "tapped": {
                "id": node.short_id,
                "desc": node.content_desc,
                "text": node.text[:60],
                "center": list(node.center),
            },
            "screen": self.inspect(max_elements=35),
        }

    def _resolve_slot_value(
        self,
        *,
        slot: FieldSlot,
        slug: str,
        identity_name: str | None = None,
        package_name: str | None = None,
    ) -> tuple[str | None, str]:
        cfg = RockyUserConfig.load(self.config_path) if self.config_path else RockyUserConfig.load()
        pkg_key = package_name or self.package_name or ""
        binding = (
            (cfg.apps.get(pkg_key) if pkg_key else None)
            or cfg.apps.get(slug)
            or next(
                (b for b in cfg.apps.values() if b.mcp_name == slug or (pkg_key and b.package_name == pkg_key)),
                None,
            )
        )

        if slot == "secret.password":
            ident_for_pw = identity_name or (binding.identity if binding and binding.identity else None) or "default"
            candidates = []
            if binding and binding.password_ref:
                candidates.append(binding.password_ref)
            if pkg_key:
                candidates.append(f"vault:{pkg_key}/{ident_for_pw}")
            candidates.append(f"vault:{slug}/{ident_for_pw}")
            store = SecretStore()
            for ref in candidates:
                val = store.resolve(ref)
                if val:
                    return val, ""
            return None, f"Password for '{pkg_key or slug}' (tried {candidates}) not found in Rocky SecretStore."

        ident_key = identity_name or (binding.identity if binding and binding.identity else None)
        if not ident_key and cfg.identities:
            ident_key = next(iter(cfg.identities.keys()))

        ident = cfg.identities.get(ident_key) if ident_key else None
        if ident is None:
            return None, f"Identity '{ident_key or 'default'}' not found in ~/.config/rocky/config.yaml."

        mapping = {
            "identity.email": (binding.email if binding and binding.email else None) or ident.email,
            "identity.phone": ident.phone,
            "identity.username": (binding.username if binding and binding.username else None) or ident.username or ident.email,
            "identity.display_name": (binding.display_name if binding and binding.display_name else None) or ident.display_name or ident.full_name,
        }
        val = mapping.get(slot)
        if not val:
            return None, f"Slot '{slot}' is empty on identity '{ident_key}'."
        return val, ""

    def fill_slot(
        self,
        *,
        slot: FieldSlot,
        slug: str,
        identity_name: str | None = None,
        package_name: str | None = None,
        resource_id: str | None = None,
        content_desc: str | None = None,
        text: str | None = None,
        pause: float = 0.6,
    ) -> dict[str, Any]:
        """Type a secret or identity slot locally WITHOUT exposing its value to stdout/LLM."""
        value, err = self._resolve_slot_value(slot=slot, slug=slug, identity_name=identity_name, package_name=package_name)
        if err or value is None:
            return {"ok": False, "error": err}

        self.dev.wake_screen()
        self.dev.dismiss_autofill_dialog()
        pkg = self._current_pkg()
        nodes = self.dev.dump_nodes()
        fp = screen_fingerprint(nodes, pkg)

        node = self._resolve_node(
            nodes,
            package_name=pkg,
            resource_id=resource_id,
            content_desc=content_desc,
            text=text,
            class_name="EditText" if not (resource_id or content_desc or text) else None,
            clickable_only=False,
        )
        if node is None:
            return {
                "ok": False,
                "error": (
                    f"Input field not found on {pkg} "
                    f"(id={resource_id!r}, desc={content_desc!r}, text={text!r})."
                ),
            }

        chain = node_to_selector_chain(node, clickable_only=False)
        self.dev.set_field_text(node, value)
        self.dev.hide_keyboard()
        time.sleep(pause)

        append_driver_trace(
            self.trace_log,
            DriverTraceEvent(
                action="fill_slot",
                package_name=pkg,
                when_screen_has=fp,
                selector_chain=chain,
                slot=slot,
                is_password=(slot == "secret.password" or node.password),
                note=f"Filled slot '{slot}' into '{node.short_id or node.content_desc or 'EditText'}'",
            ),
        )
        return {
            "ok": True,
            "filled_slot": slot,
            "target": {"id": node.short_id, "desc": node.content_desc},
            "screen": self.inspect(max_elements=35),
        }

    def fill_form(
        self,
        *,
        slug: str,
        package_name: str | None = None,
        identity_name: str | None = None,
        user_slot: FieldSlot | None = None,
        user_id: str | None = None,
        user_desc: str | None = None,
        user_text: str | None = None,
        fill_password: bool = False,
        password_id: str | None = None,
        password_desc: str | None = None,
        submit_id: str | None = None,
        submit_desc: str | None = None,
        submit_text: str | None = None,
        wait_after: float = 2.5,
    ) -> dict[str, Any]:
        """Fill username/email + password + tap submit in ONE fast ADB round-trip and return updated screen."""
        self.dev.wake_screen()
        self.dev.dismiss_autofill_dialog()
        pkg = self._current_pkg()
        nodes = self.dev.dump_nodes()
        fp = screen_fingerprint(nodes, pkg)
        actions_done: list[str] = []

        # 1. Optional username / email / phone field
        if user_slot:
            val, err = self._resolve_slot_value(
                slot=user_slot,
                slug=slug,
                identity_name=identity_name,
                package_name=package_name,
            )
            if err or val is None:
                return {"ok": False, "error": err}
            u_node = self._resolve_node(
                nodes,
                package_name=pkg,
                resource_id=user_id,
                content_desc=user_desc,
                text=user_text,
                class_name="EditText" if not (user_id or user_desc or user_text) else None,
                clickable_only=False,
            )
            if u_node is None:
                # Fallback: pick first non-password EditText on screen
                edits = [n for n in app_nodes(nodes, pkg) if "edittext" in n.class_name.lower() and not n.password]
                u_node = edits[0] if edits else None
            if u_node is None:
                return {"ok": False, "error": f"User input field not found on {pkg} (id={user_id!r}, desc={user_desc!r})."}
            u_chain = node_to_selector_chain(u_node, clickable_only=False)
            self.dev.set_field_text(u_node, val)
            append_driver_trace(
                self.trace_log,
                DriverTraceEvent(
                    action="fill_slot",
                    package_name=pkg,
                    when_screen_has=fp,
                    selector_chain=u_chain,
                    slot=user_slot,
                    is_password=False,
                    note=f"Filled slot '{user_slot}'",
                ),
            )
            actions_done.append(f"filled:{user_slot}")
            self.dev.dismiss_autofill_dialog()

        # 2. Optional password field
        if fill_password or password_id or password_desc:
            pw_val, err = self._resolve_slot_value(
                slot="secret.password",
                slug=slug,
                identity_name=identity_name,
                package_name=package_name,
            )
            if err or pw_val is None:
                return {"ok": False, "error": err}
            nodes = self.dev.dump_nodes()
            p_node = self._resolve_node(
                nodes,
                package_name=pkg,
                resource_id=password_id,
                content_desc=password_desc,
                clickable_only=False,
            )
            if p_node is None:
                # Fallback: pick password-flagged EditText or 2nd EditText on screen
                anodes = app_nodes(nodes, pkg) or nodes
                pw_edits = [n for n in anodes if "edittext" in n.class_name.lower() and n.password]
                if not pw_edits:
                    all_edits = [n for n in anodes if "edittext" in n.class_name.lower()]
                    pw_edits = all_edits[1:2] if len(all_edits) >= 2 else all_edits
                p_node = pw_edits[0] if pw_edits else None
            if p_node is None:
                return {"ok": False, "error": f"Password field not found on {pkg} (id={password_id!r}, desc={password_desc!r})."}
            p_chain = node_to_selector_chain(p_node, clickable_only=False)
            self.dev.set_field_text(p_node, pw_val)
            append_driver_trace(
                self.trace_log,
                DriverTraceEvent(
                    action="fill_slot",
                    package_name=pkg,
                    when_screen_has=fp,
                    selector_chain=p_chain,
                    slot="secret.password",
                    is_password=True,
                    note="Filled slot 'secret.password'",
                ),
            )
            actions_done.append("filled:secret.password")

        self.dev.hide_keyboard()
        time.sleep(0.35)

        # 3. Optional submit button tap
        if submit_id or submit_desc or submit_text:
            nodes = self.dev.dump_nodes()
            s_node = self._resolve_node(
                nodes,
                package_name=pkg,
                resource_id=submit_id,
                content_desc=submit_desc,
                text=submit_text,
                clickable_only=True,
            )
            if s_node is None:
                return {
                    "ok": False,
                    "actions_done": actions_done,
                    "error": f"Submit button not found on {pkg} (id={submit_id!r}, desc={submit_desc!r}, text={submit_text!r}).",
                    "screen": self.inspect(max_elements=35),
                }
            s_chain = node_to_selector_chain(s_node, clickable_only=True)
            self.dev.tap_node(s_node, pause=wait_after)
            append_driver_trace(
                self.trace_log,
                DriverTraceEvent(
                    action="tap",
                    package_name=pkg,
                    when_screen_has=fp,
                    selector_chain=s_chain,
                    note=f"Tapped '{s_node.label or s_node.short_id}'",
                ),
            )
            actions_done.append(f"tapped:{s_node.short_id or s_node.label}")

        return {
            "ok": True,
            "actions_done": actions_done,
            "screen": self.inspect(max_elements=35),
        }

    def fetch_otp(
        self,
        *,
        helper_package: str,
        target_package: str | None = None,
        sender_hint: str = "",
        resource_id: str | None = None,
        content_desc: str | None = None,
        submit_id: str | None = None,
        submit_desc: str | None = None,
        submit_text: str | None = None,
        timeout_s: float = 90.0,
        since_epoch: float | None = None,
    ) -> dict[str, Any]:
        """Fetch an OTP 100% on-tablet (Notification Shade -> Helper App) and enter/submit it."""
        self.dev.wake_screen()
        pkg = target_package or self._current_pkg()
        nodes = self.dev.dump_nodes()
        fp = screen_fingerprint(nodes, pkg)

        otp_node = self._resolve_node(
            nodes,
            package_name=pkg,
            resource_id=resource_id,
            content_desc=content_desc,
            class_name="EditText" if not (resource_id or content_desc) else None,
            clickable_only=False,
        )
        if otp_node is None:
            return {
                "ok": False,
                "error": f"OTP input field not found on {pkg} (id={resource_id!r}, desc={content_desc!r}).",
            }
        otp_chain = node_to_selector_chain(otp_node, clickable_only=False)

        submit_chain: list[Locator] = []
        if submit_id or submit_desc or submit_text:
            s_node = self._resolve_node(
                nodes,
                package_name=pkg,
                resource_id=submit_id,
                content_desc=submit_desc,
                text=submit_text,
                clickable_only=True,
            )
            if s_node is not None:
                submit_chain = node_to_selector_chain(s_node, clickable_only=True)

        # Strict post-login-start timestamp: use explicit --since-epoch (login start on tablet clock),
        # else the earliest event in this login run's trace_log, else current tablet time (ZERO lookback).
        if since_epoch is not None:
            req_ts = float(since_epoch)
        else:
            req_ts = None
            if self.trace_log and self.trace_log.exists():
                try:
                    evts = load_driver_trace(self.trace_log)
                    if evts:
                        req_ts = datetime.fromisoformat(evts[0].ts).timestamp()
                except Exception:
                    req_ts = None
            if req_ts is None:
                req_ts = self.dev.tablet_epoch_seconds() if hasattr(self.dev, "tablet_epoch_seconds") else time.time()
        requested_at = datetime.fromtimestamp(req_ts).astimezone()
        provider = OnTabletOtpProvider(
            self.dev,
            helper_package=helper_package,
            target_package=pkg,
            keyword_hints=(sender_hint,) if sender_hint else (),
        )
        try:
            otp_code = provider.wait_for_code_sync(
                requested_at=requested_at,
                timeout_seconds=int(timeout_s),
            )
        except OtpFetchError as exc:
            return {
                "ok": False,
                "error": str(exc) or f"Timed out waiting for OTP via {helper_package}",
            }

        # Re-resolve OTP input after returning from helper app
        nodes_after = self.dev.dump_nodes()
        live_otp_node = self._resolve_node(
            nodes_after,
            package_name=pkg,
            resource_id=resource_id or (otp_node.short_id or None),
            content_desc=content_desc or (otp_node.content_desc or None),
            class_name="EditText",
            clickable_only=False,
        )
        if live_otp_node is None:
            return {"ok": False, "error": f"Returned to {pkg} but could not re-locate OTP input field."}

        self.dev.set_field_text(live_otp_node, otp_code.code)
        self.dev.hide_keyboard()
        time.sleep(0.5)

        submitted = False
        if submit_id or submit_desc or submit_text:
            nodes_sub = self.dev.dump_nodes()
            live_submit = self._resolve_node(
                nodes_sub,
                package_name=pkg,
                resource_id=submit_id,
                content_desc=submit_desc,
                text=submit_text,
                clickable_only=True,
            )
            if live_submit is not None:
                if not submit_chain:
                    submit_chain = node_to_selector_chain(live_submit, clickable_only=True)
                self.dev.tap_node(live_submit, pause=2.5)
                submitted = True

        append_driver_trace(
            self.trace_log,
            DriverTraceEvent(
                action="otp_verify",
                package_name=pkg,
                when_screen_has=fp,
                selector_chain=otp_chain,
                submit_selector_chain=submit_chain,
                otp_kind="tablet_app",
                otp_helper_package=helper_package,
                otp_sender_hint=sender_hint or None,
                note=f"Fetched OTP via {otp_code.source} and entered into field",
            ),
        )
        return {
            "ok": True,
            "source": otp_code.source,
            "code_length": len(otp_code.code),
            "submitted": submitted,
        }

    def verify_logged_in(
        self,
        *,
        package_name: str | None = None,
        expected_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Confirm target app is logged in and record stable `authenticated_shell` selectors."""
        pkg = package_name or self._current_pkg()
        cur_pkg, _ = self.dev.current_app()
        if package_name and cur_pkg != package_name:
            return {
                "ok": False,
                "error": f"Expected foreground app '{package_name}', but saw '{cur_pkg}'.",
            }
        nodes = self.dev.dump_nodes()
        pool = app_nodes(nodes, pkg) if pkg else nodes

        matched: list[Locator] = []
        if expected_ids:
            for eid in expected_ids:
                found = SelectorChain(
                    name=f"shell_{eid}",
                    candidates=[Locator(resource_id=eid), Locator(content_desc=eid), Locator(text=eid)],
                ).resolve(nodes, package=pkg)
                if found is not None:
                    if is_stable_resource_id(found.short_id):
                        matched.append(Locator(resource_id=found.short_id))
                    elif found.content_desc:
                        matched.append(Locator(content_desc=found.content_desc))
                    elif found.text:
                        matched.append(Locator(text=found.text))
            if not matched:
                return {
                    "ok": False,
                    "error": f"None of expected logged-in indicators {expected_ids} were found on {pkg}.",
                }
        else:
            # Prefer bottom nav / tab IDs, then stable clickable IDs
            seen: set[str] = set()
            for n in pool:
                sid = n.short_id
                if is_stable_resource_id(sid) and any(
                    tok in sid.lower() for tok in ("tab", "nav", "home", "menu", "bottom")
                ):
                    if sid not in seen:
                        seen.add(sid)
                        matched.append(Locator(resource_id=sid))
            if not matched:
                matched = screen_fingerprint(nodes, pkg, limit=4)

        append_driver_trace(
            self.trace_log,
            DriverTraceEvent(
                action="verified_shell",
                package_name=pkg,
                authenticated_shell=matched[:6],
                note="Verified authenticated shell",
            ),
        )
        return {
            "ok": True,
            "package": pkg,
            "authenticated_shell": [m.model_dump(exclude_none=True) for m in matched[:6]],
        }

    def back(self, pause: float = 0.8) -> dict[str, Any]:
        self.dev.press_back(pause=pause)
        append_driver_trace(self.trace_log, DriverTraceEvent(action="back", note="Pressed back"))
        return {"ok": True, "screen": self.inspect(max_elements=35)}

    def wait(self, seconds: float = 2.0) -> dict[str, Any]:
        time.sleep(seconds)
        append_driver_trace(self.trace_log, DriverTraceEvent(action="wait", note=f"Waited {seconds}s"))
        return {"ok": True, "waited_s": seconds, "screen": self.inspect(max_elements=35)}
