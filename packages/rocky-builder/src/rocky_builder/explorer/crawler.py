"""Stage 3: Bounded Priority-BFS Safe Read-Only Android App Explorer."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from rocky_core.device import AndroidDevice, UiNode
from rocky_core.lock import DeviceLock
from rocky_core.selectors import Locator
from rocky_core.viewport import ViewportMetrics, app_nodes, sort_visual
from rocky_patterns.matcher import match_patterns

from ..profiler import AppProfile
from .firewall import DestructiveActionFirewall
from .graph import (
    AppGraph,
    NavEdge,
    ScreenHasher,
    ScreenNode,
    WriteBoundary,
    detect_observed_entities,
    extract_fingerprint_locators,
    infer_screen_archetype,
)
from .redactor import LocalPhiRedactor

logger = logging.getLogger("rocky.explorer")


@dataclass(frozen=True)
class ExplorerConfig:
    max_screens: int = 25
    max_seconds: float = 180.0
    max_cards_per_screen: int = 2
    max_taps_total: int = 40
    tap_pause_seconds: float = 1.1
    confirm_taps: bool = False
    entry_intent_url: str | None = None


def _node_to_locator(node: UiNode) -> Locator:
    if node.short_id:
        return Locator(resource_id=node.short_id, clickable_only=True)
    if node.content_desc.strip():
        return Locator(content_desc=node.content_desc.strip(), clickable_only=True)
    return Locator(text=node.text.strip(), clickable_only=True)


def _is_nav_tab(node: UiNode, vp: ViewportMetrics) -> bool:
    sid = node.short_id.lower()
    return (
        "tab" in sid
        or "navigation_bar_item" in sid
        or "bottom_nav" in sid
        or node.bounds[1] >= vp.bottom_y - 140
    )


def _node_priority(node: UiNode, vp: ViewportMetrics, *, is_disclosure: bool) -> int:
    """Lower integer = higher priority:
    (0) in-screen safe disclosure toggles,
    (1) representative content cards on current screen,
    (2) other safe in-screen controls,
    (3) bottom/top nav tabs (switch tabs only after exhausting current screen!).
    """
    if is_disclosure:
        return 0
    if _is_nav_tab(node, vp):
        return 3
    if node.width >= vp.min_card_width:
        return 1
    return 2


class SafeAppExplorer:
    """Explores an authenticated Android app safely under DeviceLock + Two-Layer Firewall."""

    def __init__(
        self,
        device: AndroidDevice,
        profile: AppProfile,
        *,
        firewall: DestructiveActionFirewall | None = None,
        redactor: LocalPhiRedactor | None = None,
        hasher: ScreenHasher | None = None,
        config: ExplorerConfig | None = None,
        confirm_callback: Callable[[str], bool] | None = None,
    ) -> None:
        self.device = device
        self.profile = profile
        self.firewall = firewall or DestructiveActionFirewall()
        self.redactor = redactor or LocalPhiRedactor()
        self.hasher = hasher or ScreenHasher()
        self.config = config or ExplorerConfig()
        self.confirm_callback = confirm_callback

    def _capture_redacted_state(
        self,
        *,
        fixtures_dir: Path,
        screens: list[ScreenNode],
    ) -> tuple[ScreenNode, list[UiNode], bool]:
        """Dump XML, redact locally, deduplicate into ScreenNode, and save fixture if new."""
        self.device.dismiss_autofill_dialog()
        raw_xml = self.device.dump_xml()
        nodes = self.device.dump_nodes()
        pkg = self.profile.package_name

        if self.profile.requires_webview_nudge and not app_nodes(nodes, pkg):
            self.device.nudge_webview()
            raw_xml = self.device.dump_xml()
            nodes = self.device.dump_nodes()

        redacted_xml = self.redactor.redact_xml(raw_xml)
        redacted_nodes = self.redactor.redact_nodes(nodes)
        tokens = self.hasher.signature_tokens(redacted_nodes, package_name=pkg)
        existing = self.hasher.find_matching_screen(tokens, screens)

        if existing is not None:
            if len(existing.xml_fixtures) < 3:
                idx = len(existing.xml_fixtures) + 1
                rel = f"fixtures/{existing.screen_id}_{idx:02d}.xml"
                out_path = fixtures_dir.parent / rel
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(redacted_xml, encoding="utf-8")
                existing.xml_fixtures.append(rel)
            return existing, nodes, False

        base_id = self.hasher.infer_screen_id(
            redacted_nodes,
            package_name=pkg,
            fallback_index=len(screens) + 1,
        )
        used_ids = {s.screen_id for s in screens}
        screen_id = base_id
        suffix = 2
        while screen_id in used_ids:
            screen_id = f"{base_id}_{suffix}"
            suffix += 1

        rel = f"fixtures/{screen_id}_01.xml"
        out_path = fixtures_dir.parent / rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(redacted_xml, encoding="utf-8")

        chrome = [
            n.label
            for n in sort_visual(app_nodes(redacted_nodes, pkg))
            if n.label and len(n.label) <= 40
        ][:20]

        node_obj = ScreenNode(
            screen_id=screen_id,
            signature_tokens=tokens,
            fingerprint_selectors=extract_fingerprint_locators(redacted_nodes, package_name=pkg),
            archetype=infer_screen_archetype(redacted_nodes, package_name=pkg),
            xml_fixtures=[rel],
            observed_entities=detect_observed_entities(redacted_nodes, package_name=pkg),
            visible_chrome=chrome,
        )
        screens.append(node_obj)
        return node_obj, nodes, True

    def _recover_to_target_app(self) -> None:
        pkg, _ = self.device.current_app()
        if pkg == self.profile.package_name:
            return
        logger.warning("Foreground drifted to '%s'; returning to '%s'", pkg, self.profile.package_name)
        if self.config.entry_intent_url:
            self.device.open_url(self.config.entry_intent_url, self.profile.package_name, wait=2.0)
        else:
            self.device.launch_app(self.profile.package_name, stop_first=False, wait=1.8)

    def explore(self, *, out_dir: Path, acquire_lock: bool = True) -> AppGraph:
        """Run bounded read-only crawl and persist redacted XML fixtures + app_graph.json."""
        fixtures_dir = out_dir / "fixtures"
        fixtures_dir.mkdir(parents=True, exist_ok=True)

        if acquire_lock:
            lock = DeviceLock(self.profile.serial)
            with lock.acquire(owner="rocky-explorer", timeout=60.0, ttl=max(self.config.max_seconds + 60.0, 240.0)):
                return self._run_crawl(out_dir=out_dir, fixtures_dir=fixtures_dir)
        return self._run_crawl(out_dir=out_dir, fixtures_dir=fixtures_dir)

    def _run_crawl(self, *, out_dir: Path, fixtures_dir: Path) -> AppGraph:
        screens: list[ScreenNode] = []
        edges: list[NavEdge] = []
        visited_actions: set[tuple[str, str]] = set()
        taps_performed = 0
        deadline = time.monotonic() + self.config.max_seconds
        pkg = self.profile.package_name

        try:
            root_screen, current_nodes, _ = self._capture_redacted_state(
                fixtures_dir=fixtures_dir,
                screens=screens,
            )
            current_screen = root_screen
            root_anodes = app_nodes(current_nodes, pkg)
            root_vp = ViewportMetrics.from_nodes(root_anodes, package_name=pkg)
            for rn in root_anodes:
                if rn.selected and _is_nav_tab(rn, root_vp):
                    visited_actions.add(("__global_tab__", rn.short_id or self.redactor.redact_text(rn.label) or str(rn.bounds)))

            while len(screens) < self.config.max_screens and taps_performed < self.config.max_taps_total:
                if time.monotonic() >= deadline:
                    break

                anodes = app_nodes(current_nodes, pkg)
                vp = ViewportMetrics.from_nodes(anodes, package_name=pkg)
                clickables = [n for n in sort_visual(anodes) if n.clickable and n.enabled]

                candidates: list[tuple[int, UiNode, str]] = []
                cards_queued = 0
                for cand in clickables:
                    if cand.selected and _is_nav_tab(cand, vp):
                        continue
                    redacted_lbl = self.redactor.redact_text(cand.label)
                    is_tab = _is_nav_tab(cand, vp)
                    action_key = (
                        "__global_tab__" if is_tab else current_screen.screen_id,
                        cand.short_id or redacted_lbl or str(cand.bounds),
                    )
                    if action_key in visited_actions:
                        continue

                    decision = self.firewall.evaluate(cand, current_nodes, target_package=pkg)
                    if not decision.allowed:
                        if decision.category == "WRITE_BOUNDARY":
                            wb = WriteBoundary(
                                label=redacted_lbl or cand.short_id or cand.short_class,
                                resource_id=cand.short_id,
                                reason=decision.reason,
                                bounds=cand.bounds,
                            )
                            if not any(
                                existing_wb.label == wb.label and existing_wb.resource_id == wb.resource_id
                                for existing_wb in current_screen.write_boundaries
                            ):
                                current_screen.write_boundaries.append(wb)
                        visited_actions.add(action_key)
                        continue

                    is_disc = decision.category == "SAFE_DISCLOSURE_TOGGLE"
                    prio = _node_priority(cand, vp, is_disclosure=is_disc)
                    if prio == 1:
                        if cards_queued >= self.config.max_cards_per_screen:
                            continue
                        cards_queued += 1
                    candidates.append((prio, cand, decision.category))

                if not candidates:
                    # Backtrack toward root if we're not already there
                    if current_screen.screen_id == root_screen.screen_id:
                        break
                    self.device.press_back(pause=0.8)
                    self._recover_to_target_app()
                    prev_id = current_screen.screen_id
                    current_screen, current_nodes, _ = self._capture_redacted_state(
                        fixtures_dir=fixtures_dir,
                        screens=screens,
                    )
                    if current_screen.screen_id == prev_id:
                        break
                    continue

                candidates.sort(key=lambda item: item[0])
                _, chosen, category = candidates[0]
                redacted_lbl = self.redactor.redact_text(chosen.label)
                action_key = ("__global_tab__" if _is_nav_tab(chosen, vp) else current_screen.screen_id, chosen.short_id or redacted_lbl or str(chosen.bounds))
                visited_actions.add(action_key)

                if self.config.confirm_taps and self.confirm_callback is not None:
                    if not self.confirm_callback(f"Tap {redacted_lbl or chosen.short_id!r} ({category})?"):
                        continue

                if category == "SAFE_DISCLOSURE_TOGGLE" and redacted_lbl not in current_screen.disclosure_toggles:
                    current_screen.disclosure_toggles.append(redacted_lbl)

                from_id = current_screen.screen_id
                self.device.tap_node(chosen, pause=self.config.tap_pause_seconds)
                taps_performed += 1
                self._recover_to_target_app()

                next_screen, current_nodes, _ = self._capture_redacted_state(
                    fixtures_dir=fixtures_dir,
                    screens=screens,
                )
                if next_screen.screen_id != from_id:
                    edges.append(
                        NavEdge(
                            from_screen=from_id,
                            to_screen=next_screen.screen_id,
                            action_type="disclosure_toggle" if category == "SAFE_DISCLOSURE_TOGGLE" else "tap",
                            action_label=redacted_lbl,
                            selector=_node_to_locator(chosen),
                            reversible_via_back=(not _is_nav_tab(chosen, vp)),
                        )
                    )
                    current_screen = next_screen
        except KeyboardInterrupt:
            logger.warning("Exploration interrupted by user; saving partial AppGraph.")

        all_rids = [
            loc.resource_id
            for s in screens
            for loc in s.fingerprint_selectors
            if loc.resource_id
        ]
        all_labels = [lbl for s in screens for lbl in s.visible_chrome]
        patterns = match_patterns(
            ui_stack=self.profile.ui_stack,
            package_name=pkg,
            resource_ids=all_rids,
            visible_labels=all_labels,
        )

        graph = AppGraph(
            package_name=pkg,
            app_label=self.profile.app_label,
            ui_stack=self.profile.ui_stack,
            screen_width=self.profile.screen_width,
            screen_height=self.profile.screen_height,
            clock_format=self.profile.clock_format,
            entry_intent_url=self.config.entry_intent_url,
            matched_patterns=patterns,
            screens=screens,
            edges=edges,
        )
        graph.save(out_dir / "app_graph.json")
        return graph
