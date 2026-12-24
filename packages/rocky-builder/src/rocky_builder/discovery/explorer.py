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
from rocky_core.navigation import is_loading_screen
from rocky_core.selectors import effective_node_label
from rocky_core.viewport import ViewportMetrics, app_nodes, sort_visual

from ..redactor import LocalPhiRedactor
from .firewall import DiscoveryFirewall
from .models import (
    AppGraph,
    BoundaryAction,
    DiscoveredEdge,
    DiscoveredElement,
    DiscoveredScreen,
    DiscoveryGuidance,
)

ProgressCallback = Callable[[str], None]

NAV_CHROME_HINTS = ("tab", "nav", "bottom", "menu", "home", "drawer", "bar")
DISCLOSURE_HINTS = ("view all", "see all", "show all", "view details", "see more", "show more", "more")
BACK_NAV_LABELS = frozenset({"navigate up", "back", "go back", "close", "dismiss", "cancel", "up"})
_VOLATILE_BADGE_SUFFIX_RE = re.compile(
    r"(?:\s*\(\s*\d+\s*(?:unread|new|items?)\s*\)|\s*,\s*(?:new\s+notification|\d+\s+items?)).*$",
    re.IGNORECASE,
)
_CART_COUNT_DESC_RE = re.compile(r"^cart\s+contains\s+\d+\s+items?\b.*$", re.IGNORECASE)


def _clean_nav_label(label: str, short_id: str = "") -> str:
    """Strip volatile runtime counts/badges (e.g. 'Cart contains 0 items', '(16 unread)') from nav_path labels."""
    clean = " ".join((label or "").split()).strip()
    if not clean:
        return short_id
    if _CART_COUNT_DESC_RE.match(clean):
        return "Cart"
    stripped = _VOLATILE_BADGE_SUFFIX_RE.sub("", clean).strip(" ,:-")
    return stripped or clean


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
        guidance: DiscoveryGuidance | None = None,
        max_screens: int = 16,
        max_depth: int = 2,
        max_taps: int = 24,
        step_pause: float = 1.2,
        settle_timeout: float = 4.0,
        on_progress: ProgressCallback | None = None,
    ) -> None:
        self.device = device
        self.package_name = package_name
        self.mcp_name = mcp_name
        self.app_label = app_label
        self.out_dir = out_dir
        self.fixtures_dir = out_dir / "fixtures"
        self.redactor = redactor or LocalPhiRedactor()
        self.guidance = guidance
        self._goal_keywords = guidance.keywords() if guidance else set()
        self.firewall = DiscoveryFirewall(target_package=package_name)
        self.max_screens = max_screens
        self.max_depth = max_depth
        self.max_taps = max_taps
        self.step_pause = step_pause
        self.settle_timeout = settle_timeout
        self.on_progress = on_progress

    def _dump_settled_xml(self) -> tuple[str, list[UiNode]]:
        """Dump hierarchy, polling briefly if the screen is still rendering a loading shimmer."""
        raw_xml = self.device.dump_xml()
        nodes = parse_hierarchy(raw_xml)
        if self.settle_timeout <= 0 or not is_loading_screen(nodes, self.package_name):
            return raw_xml, nodes
        deadline = time.monotonic() + self.settle_timeout
        while time.monotonic() < deadline:
            time.sleep(0.5)
            raw_xml = self.device.dump_xml()
            nodes = parse_hierarchy(raw_xml)
            if not is_loading_screen(nodes, self.package_name):
                break
        return raw_xml, nodes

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
        raw_xml, nodes = self._dump_settled_xml()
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
            own_lbl = (n.content_desc or n.text or n.hint).strip()
            # Resolve descendant TextView labels for unlabeled Jetpack Compose clickable containers
            # (e.g. bottom nav tabs, search bars, Add to Cart buttons).
            raw_lbl = own_lbl if own_lbl else (
                effective_node_label(n, pool) if (n.clickable or "edittext" in n.class_name.lower()) else ""
            )
            red_lbl = "[PASSWORD]" if n.password else self.redactor.redact_text(raw_lbl)
            sid = n.short_id if is_stable_resource_id(n.short_id) else ""

            if not n.clickable and own_lbl and 3 <= len(red_lbl) <= 60 and red_lbl not in headings:
                headings.append(red_lbl)

            if not n.clickable and "edittext" not in n.class_name.lower():
                continue

            # Avoid collapsing distinct unlabeled icon buttons/tabs into a single ("", "") entry
            key = (sid, red_lbl[:40]) if (sid or red_lbl) else (f"pos:{n.bounds[0]}:{n.bounds[1]}", "")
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
                hay = f"{low_lbl} {low_id}"
                # Priority 0: Direct match to user's upfront desired features!
                is_goal_hit = bool(self._goal_keywords and any(kw in hay for kw in self._goal_keywords))
                # Priority 1: Bottom/top navigation tabs & drawer items
                is_nav = (
                    any(h in low_id for h in NAV_CHROME_HINTS)
                    or n.bounds[1] >= int(vp.screen_height * 0.85)
                )
                # Priority 2: Read-only disclosure chevrons ("View all", "See all", "View details")
                is_disclosure = any(h in low_lbl for h in DISCLOSURE_HINTS)
                if is_goal_hit:
                    safe_targets.append((n, 0))
                elif is_nav:
                    safe_targets.append((n, 1))
                elif is_disclosure:
                    safe_targets.append((n, 2))
                elif depth < self.max_depth and card_drilldowns_queued < 2:
                    # Priority 3: At most 2 representative content cards/buttons per screen
                    safe_targets.append((n, 3))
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
                target_own_lbl = (target_node.content_desc or target_node.text).strip()
                target_eff_lbl = target_own_lbl or effective_node_label(target_node, live_pool)
                live_target = next(
                    (
                        n
                        for n in live_pool
                        if n.clickable
                        and n.enabled
                        and (
                            (target_node.short_id and n.short_id == target_node.short_id)
                            or (
                                target_own_lbl
                                and (n.content_desc or n.text).strip() == target_own_lbl
                            )
                            or (
                                not target_own_lbl
                                and target_eff_lbl
                                and effective_node_label(n, live_pool) == target_eff_lbl
                            )
                        )
                    ),
                    None,
                )
                if live_target is None:
                    continue

                live_eff_lbl = (live_target.content_desc or live_target.text).strip() or effective_node_label(
                    live_target, live_pool
                )
                tap_key = live_target.short_id or live_eff_lbl
                if not tap_key or tap_key in visited_keys:
                    continue

                # Final zero-false-allow firewall check right before tapping!
                decision = self.firewall.classify(live_target, screen_nodes=live_nodes)
                if not decision.allowed_during_discovery:
                    continue

                visited_keys.add(tap_key)
                taps_executed += 1
                red_label = _clean_nav_label(
                    self.redactor.redact_text(live_eff_lbl or live_target.short_id),
                    short_id=live_target.short_id,
                )
                self._emit(f"  [Tap {taps_executed}/{self.max_taps}] {parent.screen_id} -> '{red_label}'")
                self.device.tap_node(live_target, pause=self.step_pause)

                # Recover immediately if we jumped out to another app
                if self._return_to_package():
                    escapes_recovered += 1
                    continue

                _, after_nodes = self._dump_settled_xml()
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
                non_tab_children = [(n, p) for n, p in child_targets if p != 1]
                if non_tab_children and depth + 1 < self.max_depth:
                    _explore_from(new_screen, non_tab_children, depth + 1)

                # If this wasn't a top-level tab switch, navigate back to parent cleanly
                if prio != 1:
                    self.device.press_back(pause=self.step_pause)
                    if self._return_to_package():
                        escapes_recovered += 1

        _explore_from(root_screen, root_targets, depth=0)

        if self.guidance is not None:
            self.guidance.save(self.out_dir / "guidance.md")

        graph = AppGraph(
            package_name=self.package_name,
            mcp_name=self.mcp_name,
            app_label=self.app_label,
            user_guidance=self.guidance,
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

    def _scroll_down_screen(self, nodes: list[UiNode]) -> bool:
        """Scroll down once on the current screen to reveal below-the-fold sections."""
        if not hasattr(self.device, "swipe"):
            return False
        try:
            pool = app_nodes(nodes, self.package_name)
            vp = ViewportMetrics.from_nodes(pool, package_name=self.package_name)
            w, h = max(vp.screen_width, 800), max(vp.screen_height, 1280)
            if hasattr(self.device, "screen_size"):
                try:
                    dw, dh = self.device.screen_size()
                    if dw > 0 and dh > 0:
                        w, h = dw, dh
                except Exception:
                    pass
            cx = w // 2
            y1 = int(h * 0.76)
            y2 = int(h * 0.28)
            self.device.swipe(cx, y1, cx, y2, duration=0.35)
            time.sleep(self.step_pause)
            return True
        except Exception:
            return False

    def rescan_for_features(
        self,
        missing_hints: list[str],
        *,
        existing_graph: AppGraph | None = None,
        max_extra_taps: int = 16,
    ) -> AppGraph:
        """Targeted safe read-only rescan focused on user-reported missing features.

        Prioritizes keyword-matching elements, drawer/More/Account/Menu sections, and
        below-the-fold scrolling while still enforcing the 3-bucket DiscoveryFirewall.
        """
        self.out_dir.mkdir(parents=True, exist_ok=True)
        graph = existing_graph or AppGraph(
            package_name=self.package_name,
            mcp_name=self.mcp_name,
            app_label=self.app_label,
        )
        cleaned_hints = [h.strip() for h in missing_hints if h and h.strip()]
        keywords = {
            tok
            for hint in cleaned_hints
            for tok in re.findall(r"[a-z0-9]{3,}", hint.lower())
            if tok not in {"the", "and", "for", "with", "app", "screen", "feature", "button"}
        }
        menu_hints = ("more", "menu", "drawer", "account", "profile", "settings", "all", "browse", "explore", "services", "care", "shop")

        self._emit(
            f"Starting targeted safe rescan for missing features: {', '.join(cleaned_hints) or '(broad deeper scan)'}..."
        )
        self.device.wake_screen()
        cur_pkg, _ = self.device.current_app()
        if cur_pkg != self.package_name:
            self.device.launch_app(self.package_name, stop_first=False, wait=1.5)

        sig_to_id = {tuple(s.signature): s.screen_id for s in graph.screens}
        existing_staging = {(b.screen_id, b.label, b.short_id) for b in graph.staging_boundaries}
        existing_commit = {(b.screen_id, b.label, b.short_id) for b in graph.commit_boundaries}
        tapped_global: set[str] = set()
        taps_used = 0

        def _merge_boundaries(scr: DiscoveredScreen) -> None:
            for b in scr.staging_boundaries:
                k = (b.screen_id, b.label, b.short_id)
                if k not in existing_staging:
                    existing_staging.add(k)
                    graph.staging_boundaries.append(b)
                    graph.blocked_staging_count += 1
            for b in scr.commit_boundaries:
                k = (b.screen_id, b.label, b.short_id)
                if k not in existing_commit:
                    existing_commit.add(k)
                    graph.commit_boundaries.append(b)
                    graph.blocked_commit_count += 1

        def _score_node(n: UiNode) -> int | None:
            raw_lbl = (n.content_desc or n.text or n.hint or "").strip()
            low_lbl = raw_lbl.lower()
            low_id = n.short_id.lower()
            if low_lbl in BACK_NAV_LABELS:
                return None
            hay = f"{low_lbl} {low_id}"
            # Priority 0: direct keyword hit on user's missing feature hint!
            if keywords and any(kw in hay for kw in keywords):
                return 0
            # Priority 1: More / Menu / Drawer / Account / Care / Services containers
            if any(mh in hay for mh in menu_hints):
                return 1
            # Priority 2: any other safe clickable navigation/disclosure item
            if any(h in low_id for h in NAV_CHROME_HINTS) or any(h in low_lbl for h in DISCLOSURE_HINTS):
                return 2
            return 3

        def _scan_current(depth: int, nav_path: list[str]) -> None:
            nonlocal taps_used
            if taps_used >= max_extra_taps or depth > self.max_depth + 1:
                return

            nodes = self.device.dump_nodes()
            cur_sig = tuple(_screen_signature(nodes, self.package_name))
            if cur_sig not in sig_to_id:
                new_id = f"screen_{len(graph.screens):02d}"
                scr, nodes, _ = self._capture_screen(screen_id=new_id, depth=depth, nav_path=nav_path)
                graph.screens.append(scr)
                sig_to_id[cur_sig] = new_id
                _merge_boundaries(scr)
                self._emit(f"  [Rescan found {new_id}] {scr.title}")
            else:
                new_id = sig_to_id[cur_sig]

            # Build prioritized safe candidates (strictly guarded by DiscoveryFirewall!)
            def _collect_candidates(live_nodes: list[UiNode]) -> list[tuple[UiNode, int]]:
                cands: list[tuple[UiNode, int]] = []
                for n in sort_visual(app_nodes(live_nodes, self.package_name)):
                    if not n.clickable or not n.enabled:
                        continue
                    dec = self.firewall.classify(n, screen_nodes=live_nodes)
                    if not dec.allowed_during_discovery:
                        continue
                    prio = _score_node(n)
                    if prio is not None and prio <= 2:
                        cands.append((n, prio))
                cands.sort(key=lambda pair: pair[1])
                return cands

            candidates = _collect_candidates(nodes)

            # Also try scrolling down once to uncover below-the-fold sections matching hints!
            if self._scroll_down_screen(nodes):
                scrolled_nodes = self.device.dump_nodes()
                scrolled_sig = tuple(_screen_signature(scrolled_nodes, self.package_name))
                if scrolled_sig != cur_sig and scrolled_sig not in sig_to_id:
                    scroll_id = f"screen_{len(graph.screens):02d}"
                    s_scr, _, _ = self._capture_screen(
                        screen_id=scroll_id,
                        depth=depth,
                        nav_path=[*nav_path, "(scrolled)"],
                    )
                    graph.screens.append(s_scr)
                    sig_to_id[scrolled_sig] = scroll_id
                    _merge_boundaries(s_scr)
                    self._emit(f"  [Rescan scrolled {scroll_id}] {s_scr.title}")
                # Merge newly revealed high-priority candidates
                for n, prio in _collect_candidates(scrolled_nodes):
                    if prio <= 1:
                        candidates.insert(0, (n, prio))

            for cand_node, prio in candidates:
                if taps_used >= max_extra_taps:
                    break
                tap_key = f"{new_id}:{cand_node.short_id or (cand_node.content_desc or cand_node.text).strip()}"
                if tap_key in tapped_global:
                    continue

                # Re-verify target exists live & passes firewall right before tapping
                live_nodes = self.device.dump_nodes()
                live_pool = app_nodes(live_nodes, self.package_name)
                live_target = next(
                    (
                        n
                        for n in live_pool
                        if n.clickable
                        and n.enabled
                        and (
                            (cand_node.short_id and n.short_id == cand_node.short_id)
                            or (
                                (cand_node.content_desc or cand_node.text)
                                and (n.content_desc or n.text) == (cand_node.content_desc or cand_node.text)
                            )
                        )
                    ),
                    None,
                )
                if live_target is None:
                    continue
                if not self.firewall.classify(live_target, screen_nodes=live_nodes).allowed_during_discovery:
                    continue

                tapped_global.add(tap_key)
                taps_used += 1
                graph.taps_executed += 1
                red_lbl = self.redactor.redact_text(live_target.content_desc or live_target.text or live_target.short_id)
                self._emit(f"  [Rescan Tap {taps_used}/{max_extra_taps}] -> '{red_lbl}'")
                self.device.tap_node(live_target, pause=self.step_pause)

                if self._return_to_package():
                    graph.external_escapes_recovered += 1
                    continue

                after_nodes = self.device.dump_nodes()
                after_sig = tuple(_screen_signature(after_nodes, self.package_name))
                if after_sig not in sig_to_id:
                    dest_id = f"screen_{len(graph.screens):02d}"
                    dest_path = [*nav_path, red_lbl]
                    dest_scr, _, _ = self._capture_screen(screen_id=dest_id, depth=depth + 1, nav_path=dest_path)
                    graph.screens.append(dest_scr)
                    sig_to_id[after_sig] = dest_id
                    _merge_boundaries(dest_scr)
                    graph.edges.append(
                        DiscoveredEdge(
                            from_screen=new_id,
                            to_screen=dest_id,
                            via_label=red_lbl,
                            via_id=live_target.short_id if is_stable_resource_id(live_target.short_id) else "",
                        )
                    )
                    self._emit(f"  [Rescan discovered {dest_id}] {dest_scr.title}")
                    # Recurse one level inside newly opened menus/sections (e.g. More -> Billing History)
                    if depth < self.max_depth + 1 and prio <= 1:
                        _scan_current(depth + 1, dest_path)

                self.device.press_back(pause=self.step_pause)
                if self._return_to_package():
                    graph.external_escapes_recovered += 1

        _scan_current(depth=0, nav_path=["Rescan"])

        for h in cleaned_hints:
            if h not in graph.rescan_hints:
                graph.rescan_hints.append(h)
        graph.save(self.out_dir / "app_graph.json")
        return graph

    def capture_user_shown_screen(
        self,
        hint: str,
        *,
        existing_graph: AppGraph,
    ) -> AppGraph:
        """Capture a screen the user navigated to manually on the tablet for a missing feature."""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        new_id = f"screen_{len(existing_graph.screens):02d}"
        scr, _, _ = self._capture_screen(
            screen_id=new_id,
            depth=1,
            nav_path=["User Shown", hint.strip() or new_id],
        )
        existing_graph.screens.append(scr)
        for b in scr.staging_boundaries:
            existing_graph.staging_boundaries.append(b)
            existing_graph.blocked_staging_count += 1
        for b in scr.commit_boundaries:
            existing_graph.commit_boundaries.append(b)
            existing_graph.blocked_commit_count += 1
        if hint.strip() and hint.strip() not in existing_graph.rescan_hints:
            existing_graph.rescan_hints.append(hint.strip())
        existing_graph.save(self.out_dir / "app_graph.json")
        return existing_graph
