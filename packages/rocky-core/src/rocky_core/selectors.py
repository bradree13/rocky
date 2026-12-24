"""Resilient UI selector primitives, ranked SelectorChain, and drift telemetry."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence

from pydantic import BaseModel, Field

from .device import UiNode
from .viewport import app_nodes

logger = logging.getLogger("rocky.selectors")


def normalize_text(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def effective_node_label(
    node: UiNode,
    pool: Sequence[UiNode],
    *,
    max_parts: int = 3,
    max_len: int = 80,
) -> str:
    """Return a node's own label, or for unlabeled Compose containers, its enclosed child TextView labels."""
    own = (node.content_desc or node.text or node.hint).strip()
    if own:
        return own[:max_len]
    if node.width <= 0 or node.height <= 0:
        return ""
    x1, y1, x2, y2 = node.bounds
    parts: list[str] = []
    seen: set[str] = set()
    for child in pool:
        if child is node or child.password:
            continue
        cx, cy = child.center
        if not (x1 <= cx <= x2 and y1 <= cy <= y2):
            continue
        # Only pull labels from smaller enclosed children, not larger wrappers
        if child.width > node.width + 4 or child.height > node.height + 4:
            continue
        lbl = (child.text or child.content_desc or child.hint).strip()
        if not lbl or lbl in seen:
            continue
        seen.add(lbl)
        parts.append(lbl)
        if len(parts) >= max_parts:
            break
    return " ".join(parts)[:max_len]


def find_by_resource_id(
    nodes: Sequence[UiNode],
    candidates: Sequence[str],
    *,
    clickable_only: bool = False,
    package: str | None = None,
) -> UiNode | None:
    """Match a node by exact or short resource-id (case-insensitive)."""
    wanted = [c.lower() for c in candidates]
    pool = app_nodes(nodes, package) if package else nodes
    for cand in wanted:
        for node in pool:
            if clickable_only and not node.clickable:
                continue
            rid = node.resource_id.lower()
            if not rid:
                continue
            if rid == cand or node.short_id.lower() == cand:
                return node
    return None


def find_by_short_id(
    nodes: Sequence[UiNode],
    short_id: str,
    *,
    clickable_only: bool = False,
    package: str | None = None,
) -> UiNode | None:
    return find_by_resource_id(
        nodes,
        (short_id,),
        clickable_only=clickable_only,
        package=package,
    )


def find_all_by_short_id(
    nodes: Sequence[UiNode],
    short_id: str,
    *,
    package: str | None = None,
) -> list[UiNode]:
    target = short_id.lower()
    pool = app_nodes(nodes, package) if package else nodes
    return [n for n in pool if n.short_id.lower() == target]


def find_by_resource_id_prefix(
    nodes: Sequence[UiNode],
    prefixes: Sequence[str],
    *,
    clickable_only: bool = False,
    package: str | None = None,
) -> list[UiNode]:
    wanted = tuple(p.lower() for p in prefixes)
    pool = app_nodes(nodes, package) if package else nodes
    matches: list[UiNode] = []
    for node in pool:
        if clickable_only and not node.clickable:
            continue
        sid = node.short_id.lower()
        if sid and sid.startswith(wanted):
            matches.append(node)
    return matches


def find_by_label(
    nodes: Sequence[UiNode],
    labels: Sequence[str],
    *,
    clickable_only: bool = False,
    exact: bool = False,
    package: str | None = None,
) -> UiNode | None:
    """Match node by text, content-desc, or hint."""
    wanted = [normalize_text(lbl) for lbl in labels if lbl]
    pool = app_nodes(nodes, package) if package else nodes
    for target in wanted:
        for node in pool:
            if clickable_only and not node.clickable:
                continue
            cand_texts = [
                normalize_text(node.text),
                normalize_text(node.content_desc),
                normalize_text(node.hint),
            ]
            for ct in cand_texts:
                if not ct:
                    continue
                if exact and ct == target:
                    return node
                if not exact and (ct == target or target in ct):
                    return node
    return None


def find_edit_texts(
    nodes: Sequence[UiNode],
    *,
    package: str | None = None,
) -> list[UiNode]:
    pool = app_nodes(nodes, package) if package else nodes
    return [n for n in pool if "EditText" in n.class_name or n.short_class == "EditText"]


def find_clickable_ancestor(
    nodes: Sequence[UiNode],
    target: UiNode,
    *,
    max_height: int = 260,
    package: str | None = None,
) -> UiNode:
    """Find the tightest clickable container whose bounds enclose target."""
    if target.clickable:
        return target
    tx1, ty1, tx2, ty2 = target.bounds
    pool = app_nodes(nodes, package) if package else nodes
    best: UiNode | None = None
    best_area = 10**12
    for n in pool:
        if not n.clickable:
            continue
        x1, y1, x2, y2 = n.bounds
        if x1 <= tx1 and y1 <= ty1 and x2 >= tx2 and y2 >= ty2:
            h = y2 - y1
            if h > max_height:
                continue
            area = max(1, (x2 - x1) * h)
            if area < best_area:
                best = n
                best_area = area
    return best or target


def extract_visible_items(
    nodes: Sequence[UiNode],
    *,
    package: str | None = None,
    limit: int = 60,
    max_label_len: int = 120,
) -> list[str]:
    """Return deduplicated visible labels excluding Android system/launcher chrome."""
    seen: set[str] = set()
    items: list[str] = []
    for node in app_nodes(nodes, package):
        label = " ".join(node.label.split())
        if not label or len(label) > max_label_len:
            continue
        if label not in seen:
            seen.add(label)
            items.append(label)
            if len(items) >= limit:
                break
    return items


class Locator(BaseModel):
    """Single strategy for locating an Android UI node."""

    resource_id: str | None = None
    resource_id_prefix: str | None = None
    content_desc: str | None = None
    text: str | None = None
    text_regex: str | None = None
    class_name: str | None = None
    clickable_only: bool = False
    selected: bool | None = None
    clickable_ancestor: bool = False
    exact: bool = False
    exclude_substrings: list[str] = Field(default_factory=list)

    def match(self, nodes: Sequence[UiNode], *, package: str | None = None) -> UiNode | None:
        pool = app_nodes(nodes, package) if package else nodes
        rx = re.compile(self.text_regex, re.IGNORECASE) if self.text_regex else None
        excluded = [normalize_text(ex) for ex in self.exclude_substrings if ex]
        for node in pool:
            if self.clickable_only and not node.clickable:
                continue
            if self.selected is not None and node.selected != self.selected:
                continue
            if self.class_name and self.class_name not in node.class_name:
                continue
            if self.resource_id:
                if (
                    node.resource_id.lower() != self.resource_id.lower()
                    and node.short_id.lower() != self.resource_id.lower()
                ):
                    continue
            if self.resource_id_prefix:
                if not node.short_id.lower().startswith(self.resource_id_prefix.lower()):
                    continue
            if excluded:
                combined_norm = normalize_text(f"{node.text} {node.content_desc} {node.hint}")
                if any(ex in combined_norm for ex in excluded):
                    continue
            if self.content_desc:
                want = normalize_text(self.content_desc)
                got = normalize_text(node.content_desc)
                if self.exact:
                    if got != want:
                        continue
                elif want not in got:
                    continue
            if self.text:
                want = normalize_text(self.text)
                got = normalize_text(node.text)
                if self.exact:
                    if got != want:
                        continue
                elif want not in got:
                    continue
            if rx is not None:
                if not rx.search(node.label):
                    continue
            return (
                find_clickable_ancestor(pool, node, package=package)
                if self.clickable_ancestor
                else node
            )
        return None


class SelectorChain(BaseModel):
    """Ordered fallback chain of locators with drift telemetry."""

    name: str
    candidates: list[Locator] = Field(default_factory=list)

    def resolve(self, nodes: Sequence[UiNode], *, package: str | None = None) -> UiNode | None:
        for idx, locator in enumerate(self.candidates):
            found = locator.match(nodes, package=package)
            if found is not None:
                if idx > 0:
                    logger.warning(
                        "SELECTOR_DRIFT_WARNING: selector '%s' fell back to candidate #%d (%s)",
                        self.name,
                        idx,
                        locator.model_dump(exclude_none=True),
                    )
                return found
        return None
