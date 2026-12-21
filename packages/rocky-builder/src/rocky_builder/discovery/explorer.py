"""Stage 2: Autonomous Bounded Read-Only App Discovery Crawler (`SafeAppExplorer`).

Walks through an authenticated Android app safely under the 3-bucket `DiscoveryFirewall`:
- Taps ONLY `tier1_read` elements (prioritizing bottom/top navigation tabs, then read-only
  disclosure links like "View all", then up to 1 representative detail card per screen).
- NEVER taps `tier1_stage` (e.g., Add to Cart, Save Draft) or `tier2_commit` (e.g., Place Order,
  Send Message, Checkout, Request Refill, Sign Out) — records them as clean boundaries instead.
- Locally redacts 100% of XML fixtures and screen text via `LocalPhiRedactor` before writing disk.
- Recovers cleanly if a tap escapes into an external app (browser/Play Store).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from pathlib import Path

from rocky_core.device import AndroidDevice, UiNode, parse_hierarchy
from rocky_core.driver import is_stable_resource_id
from rocky_core.viewport import ViewportMetrics, app_nodes, sort_visual

from ..redactor import LocalPhiRedactor
from .firewall import DiscoveryFirewall
from .models import (
    AppGraph,
    BoundaryAction,
    DiscoveredEdge,
    DiscoveredElement,
    DiscoveredScreen,
)

ProgressCallback = Callable[[str], None]

NAV_CHROME_HINTS = ("tab", "nav", "bottom", "menu", "home", "drawer", "bar")
DISCLOSURE_HINTS = ("view all", "see all", "show all", "view details", "see more", "show more", "more")
BACK_NAV_LABELS = frozenset({"navigate up", "back", "go back", "close", "dismiss", "cancel", "up"})


def _screen_signature(nodes: list[UiNode], package_name: str) -> list[str]:
    pool = app_nodes(nodes, package_name) if package_name else nodes
    ids: list[str] = []
    seen: set[str] = set()
    for n in sort_visual(pool):
        sid = n.short_id
        if is_stable_resource_id(sid) and sid not in seen:
            seen.add(sid)
            ids.append(f"id:{sid}")
            if len(ids) >= 12:
                return ids
    if not ids:
        for n in sort_visual(pool):
            lbl = (n.content_desc or n.text).strip()
            if lbl and len(lbl) <= 32 and not n.password:
                norm = re.sub(r"\d+", "#", lbl.lower())
                if norm not in seen:
                    seen.add(norm)
                    ids.append(f"t:{norm}")
                    if len(ids) >= 8:
                        break
    return ids


def _infer_screen_title(nodes: list[UiNode], package_name: str, fallback: str, redactor: LocalPhiRedactor) -> str:
    pool = sort_visual(app_nodes(nodes, package_name))
    if not pool:
        return fallback
    vp = ViewportMetrics.from_nodes(pool, package_name=package_name)
    # Prefer a short non-clickable heading near the top bar
    for n in pool:
        if n.bounds[1] <= int(vp.screen_height * 0.22):
            lbl = (n.text or n.content_desc).strip()
            if lbl and 2 <= len(lbl) <= 40 and not n.password and lbl.lower() not in BACK_NAV_LABELS:
                return redactor.redact_text(lbl)
    # Fallback: first visible label
    for n in pool:
        lbl = (n.text or n.content_desc).strip()
        if lbl and 2 <= len(lbl) <= 40 and not n.password:
            return redactor.redact_text(lbl)
    return fallback


class SafeAppExplorer:
    """Autonomous read-only BFS explorer guarded by `DiscoveryFirewall` and `LocalPhiRedactor`."""

    def __init__(
        self,
        device: AndroidDevice,
        *,
        package_name: str,
        mcp_name: str,
        app_label: str,
        out_dir: Path,
        redactor: LocalPhiRedactor | None = None,
        max_screens: int = 16,
        max_depth: int = 2,
        max_taps: int = 24,
        step_pause: float = 1.2,
        on_progress: ProgressCallback | None = None,
    ) -> None:
        self.device = device
        self.package_name = package_name
        self.mcp_name = mcp_name
        self.app_label = app_label
        self.out_dir = out_dir
        self.fixtures_dir = out_dir / "fixtures"
        self.redactor = redactor or LocalPhiRedactor()
        self.firewall = DiscoveryFirewall(target_package=package_name)
        self.max_screens = max_screens
        self.max_depth = max_depth
        self.max_taps = max_taps
        self.step_pause = step_pause
        self.on_progress = on_progress

    def _emit(self, msg: str) -> None:
        if self.on_progress is not None:
            self.on_progress(msg)

    def _capture_screen(
        self,
        *,
        screen_id: str,
        depth: int,
        nav_path: list[str],
    ) -> tuple[DiscoveredScreen, list[UiNode], list[tuple[UiNode, int]]]:
        """Dump live screen, locally redact XML, classify all elements, and rank safe read targets."""
        raw_xml = self.device.dump_xml()
        nodes = parse_hierarchy(raw_xml)
        pkg, activity = self.device.current_app()
        cur_pkg = pkg or self.package_name
        pool = app_nodes(nodes, cur_pkg)

        # Nudge lazy Chromium WebView trees if present and sparse
        has_webview = any("webview" in n.class_name.lower() for n in pool)
        if has_webview and len(pool) <= 6 and hasattr(self.device, "nudge_webview"):
            try:
                self.device.nudge_webview()
                raw_xml = self.device.dump_xml()
                nodes = parse_hierarchy(raw_xml)
                pool = app_nodes(nodes, cur_pkg)
            except Exception:
                pass

        redacted_xml = self.redactor.redact_xml(raw_xml)
        self.fixtures_dir.mkdir(parents=True, exist_ok=True)
        fixture_rel = f"fixtures/{screen_id}.xml"
        (self.out_dir / fixture_rel).write_text(redacted_xml, encoding="utf-8")

        sig = _screen_signature(nodes, cur_pkg)
        title = _infer_screen_title(nodes, cur_pkg, nav_path[-1] if nav_path else self.app_label, self.redactor)
        has_scrollable = any(
            any(tok in n.class_name.lower() for tok in ("recyclerview", "scrollview", "listview"))
            for n in pool
        )
        has_form_inputs, _ = self.firewall.screen_has_mutating_form(nodes)

        vp = ViewportMetrics.from_nodes(pool, package_name=cur_pkg)
        headings: list[str] = []
        elements: list[DiscoveredElement] = []
        staging_bounds: list[BoundaryAction] = []
        commit_bounds: list[BoundaryAction] = []
        safe_targets: list[tuple[UiNode, int]] = []  # (node, priority: lower is explored first)

        seen_el: set[tuple[str, str]] = set()
        card_drilldowns_queued = 0

        for n in sort_visual(pool):
            raw_lbl = (n.content_desc or n.text or n.hint).strip()
            red_lbl = "[PASSWORD]" if n.password else self.redactor.redact_text(raw_lbl)
            sid = n.short_id if is_stable_resource_id(n.short_id) else ""

            if not n.clickable and red_lbl and 3 <= len(red_lbl) <= 60 and red_lbl not in headings:
                headings.append(red_lbl)

            if not n.clickable and "edittext" not in n.class_name.lower():
                continue

            key = (sid, red_lbl[:40])
            if key in seen_el:
                continue
            seen_el.add(key)

            decision = self.firewall.classify(n, screen_nodes=nodes)
            elements.append(
                DiscoveredElement(
                    short_id=sid,
                    label=red_lbl[:80],
                    class_name=n.short_class,
                    clickable=n.clickable,
                    editable=("edittext" in n.class_name.lower()),
                    bounds=n.bounds,
                    bucket=decision.bucket,
                    firewall_reason=decision.reason,
                )
            )

            if decision.bucket == "tier1_stage":
                staging_bounds.append(
                    BoundaryAction(
                        screen_id=screen_id,
                        screen_title=title,
                        bucket="tier1_stage",
                        label=red_lbl or sid or n.short_class,
                        short_id=sid,
                        class_name=n.short_class,
                        nav_path=list(nav_path),
                        reason=decision.reason,
                    )
                )
            elif decision.bucket == "tier2_commit":
                commit_bounds.append(
                    BoundaryAction(
                        screen_id=screen_id,
                        screen_title=title,
                        bucket="tier2_commit",
                        label=red_lbl or sid or n.short_class,
                        short_id=sid,
                        class_name=n.short_class,
                        nav_path=list(nav_path),
                        reason=decision.reason,
                    )
                )
            elif decision.allowed_during_discovery and n.clickable and n.enabled:
                low_lbl = raw_lbl.lower()
                if low_lbl in BACK_NAV_LABELS:
                    continue
                low_id = sid.lower()
                # Priority 0: Bottom/top navigation tabs & drawer items
                is_nav = (
                    any(h in low_id for h in NAV_CHROME_HINTS)
                    or n.bounds[1] >= int(vp.screen_height * 0.85)
                )
                # Priority 1: Read-only disclosure chevrons ("View all", "See all", "View details")
                is_disclosure = any(h in low_lbl for h in DISCLOSURE_HINTS)
                if is_nav:
                    safe_targets.append((n, 0))
                elif is_disclosure:
                    safe_targets.append((n, 1))
                elif depth < self.max_depth and card_drilldowns_queued < 2:
                    # Priority 2: At most 2 representative content cards/buttons per screen
                    safe_targets.append((n, 2))
                    card_drilldowns_queued += 1

        safe_targets.sort(key=lambda pair: pair[1])
        screen = DiscoveredScreen(
            screen_id=screen_id,
            title=title,
            package_name=cur_pkg,
            activity=activity or "",
            depth=depth,
            nav_path=list(nav_path),
            signature=sig,
            fixture_file=fixture_rel,
            visible_headings=headings[:15],
            interactive_elements=elements[:45],
            staging_boundaries=staging_bounds,
            commit_boundaries=commit_bounds,
            has_scrollable_list=has_scrollable,
            has_webview=has_webview,
            has_form_inputs=has_form_inputs,
        )
        return screen, nodes, safe_targets

    def _return_to_package(self) -> bool:
        """If a tap escaped to an external app (browser/Play Store), relaunch target_package cleanly."""
        pkg, _ = self.device.current_app()
        if pkg and pkg != self.package_name:
            self._emit(f"  [Firewall Recovery] Escaped to external app '{pkg}' — returning to {self.package_name}...")
            self.device.launch_app(self.package_name, stop_first=False, wait=self.step_pause)
            return True
        return False

    def explore(self) -> AppGraph:
        """Run bounded safe read-only discovery and persist PHI-redacted `app_graph.json`."""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.device.wake_screen()
        cur_pkg, _ = self.device.current_app()
        if cur_pkg != self.package_name:
            self.device.launch_app(self.package_name, stop_first=False, wait=1.8)

        screens: list[DiscoveredScreen] = []
        edges: list[DiscoveredEdge] = []
        all_staging: list[BoundaryAction] = []
        all_commit: list[BoundaryAction] = []
        sig_to_screen_id: dict[tuple[str, ...], str] = {}
        tapped_per_screen: dict[str, set[str]] = {}
        taps_executed = 0
        escapes_recovered = 0

        # Capture root authenticated screen (screen_00)
        root_screen, _, root_targets = self._capture_screen(screen_id="screen_00", depth=0, nav_path=["Home"])
        screens.append(root_screen)
        sig_to_screen_id[tuple(root_screen.signature)] = root_screen.screen_id
        all_staging.extend(root_screen.staging_boundaries)
        all_commit.extend(root_screen.commit_boundaries)
        self._emit(
            f"[screen_00] {root_screen.title} — {len(root_targets)} safe nav target(s), "
            f"{len(root_screen.staging_boundaries)} staging, {len(root_screen.commit_boundaries)} commit boundary(s)"
        )

        # Iterative bounded exploration (tabs first, then safe depth-1/depth-2 drilldowns)
        def _explore_from(
            parent: DiscoveredScreen,
            targets: list[tuple[UiNode, int]],
            depth: int,
        ) -> None:
            nonlocal taps_executed, escapes_recovered
            if depth >= self.max_depth or len(screens) >= self.max_screens or taps_executed >= self.max_taps:
                return

            visited_keys = tapped_per_screen.setdefault(parent.screen_id, set())

            for target_node, prio in targets:
                if len(screens) >= self.max_screens or taps_executed >= self.max_taps:
                    break

                # Re-verify current screen matches parent (re-find target live by id/label)
                live_nodes = self.device.dump_nodes()
                live_sig = tuple(_screen_signature(live_nodes, self.package_name))
                if live_sig != tuple(parent.signature):
                    # Try pressing Back once to return to parent screen
                    self.device.press_back(pause=self.step_pause)
                    if self._return_to_package():
                        escapes_recovered += 1
                    live_nodes = self.device.dump_nodes()
                    live_sig = tuple(_screen_signature(live_nodes, self.package_name))
                    if live_sig != tuple(parent.signature) and prio > 0:
                        continue

                # Re-locate target cleanly on live screen and re-check firewall before tapping!
                live_pool = app_nodes(live_nodes, self.package_name)
                live_target = next(
                    (
                        n
                        for n in live_pool
                        if n.clickable
                        and n.enabled
                        and (
                            (target_node.short_id and n.short_id == target_node.short_id)
                            or (
                                (target_node.content_desc or target_node.text)
                                and (n.content_desc or n.text) == (target_node.content_desc or target_node.text)
                            )
                        )
                    ),
                    None,
                )
                if live_target is None:
                    continue

                tap_key = live_target.short_id or (live_target.content_desc or live_target.text).strip()
                if not tap_key or tap_key in visited_keys:
                    continue

                # Final zero-false-allow firewall check right before tapping!
                decision = self.firewall.classify(live_target, screen_nodes=live_nodes)
                if not decision.allowed_during_discovery:
                    continue

                visited_keys.add(tap_key)
                taps_executed += 1
                red_label = self.redactor.redact_text(live_target.content_desc or live_target.text or live_target.short_id)
                self._emit(f"  [Tap {taps_executed}/{self.max_taps}] {parent.screen_id} -> '{red_label}'")
                self.device.tap_node(live_target, pause=self.step_pause)

                # Recover immediately if we jumped out to another app
                if self._return_to_package():
                    escapes_recovered += 1
                    continue

                after_nodes = self.device.dump_nodes()
                after_sig = tuple(_screen_signature(after_nodes, self.package_name))

                if after_sig in sig_to_screen_id:
                    dest_id = sig_to_screen_id[after_sig]
                    if dest_id != parent.screen_id:
                        edges.append(
                            DiscoveredEdge(
                                from_screen=parent.screen_id,
                                to_screen=dest_id,
                                via_label=red_label,
                                via_id=live_target.short_id if is_stable_resource_id(live_target.short_id) else "",
                            )
                        )
                    continue

                # Brand-new screen discovered!
                new_id = f"screen_{len(screens):02d}"
                new_path = [*parent.nav_path, red_label]
                new_screen, _, child_targets = self._capture_screen(
                    screen_id=new_id,
                    depth=depth + 1,
                    nav_path=new_path,
                )
                screens.append(new_screen)
                sig_to_screen_id[after_sig] = new_id
                all_staging.extend(new_screen.staging_boundaries)
                all_commit.extend(new_screen.commit_boundaries)
                edges.append(
                    DiscoveredEdge(
                        from_screen=parent.screen_id,
                        to_screen=new_id,
                        via_label=red_label,
                        via_id=live_target.short_id if is_stable_resource_id(live_target.short_id) else "",
                    )
                )
                self._emit(
                    f"[{new_id}] {new_screen.title} (depth={depth + 1}) — "
                    f"{len(new_screen.staging_boundaries)} staging, {len(new_screen.commit_boundaries)} commit boundary(s)"
                )

                # Recurse one level deeper for safe disclosure / detail screens (not re-tapping root tabs)
                non_tab_children = [(n, p) for n, p in child_targets if p > 0]
                if non_tab_children and depth + 1 < self.max_depth:
                    _explore_from(new_screen, non_tab_children, depth + 1)

                # If this wasn't a top-level tab switch, navigate back to parent cleanly
                if prio > 0:
                    self.device.press_back(pause=self.step_pause)
                    if self._return_to_package():
                        escapes_recovered += 1

        _explore_from(root_screen, root_targets, depth=0)

        graph = AppGraph(
            package_name=self.package_name,
            mcp_name=self.mcp_name,
            app_label=self.app_label,
            screens=screens,
            edges=edges,
            staging_boundaries=all_staging,
            commit_boundaries=all_commit,
            taps_executed=taps_executed,
            blocked_staging_count=len(all_staging),
            blocked_commit_count=len(all_commit),
            external_escapes_recovered=escapes_recovered,
        )
        graph.save(self.out_dir / "app_graph.json")
        return graph
