"""Stage 4 (Build Phase A): Grounded Tier 1 Safe MCP Bridge Generator from `mcp_spec.md`.

Reads the human-editable `mcp_spec.md` + `login.md` + `discovery/app_graph.json` + redacted
XML fixtures and scaffolds a clean, thin (`< 850 LOC`) Rocky Bridge MCP package inside
`library/<mcp_name>/`:
  - `spec.md`, `login.md`, `login.lock.json` (if present)
  - `selectors.py` (grounded ONLY in observed screen IDs & labels)
  - `flows/tier1_safe.py` (Tier 1 Read + Tier 1 Reversible Staging workflows + structured parsers)
  - `bridge.py` (thin `RockyMcpApp` wrapper + `login()` + server-side policy guard + stdio entrypoint)
  - `tests/fixtures/*.xml` (copied PHI-redacted golden XML fixtures)

Hard safety invariants enforced at codegen time:
- ZERO forbidden features (Section 3 of `mcp_spec.md`) are ever exposed as MCP tools.
- Every tool checks `~/.config/rocky/policies.yaml` server-side at runtime (keyed by APK package).
- Zero hardcoded pixel coordinates, zero stdout `print()`, flat MCP tool schemas only.
"""

from __future__ import annotations

import pprint
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from rocky_core.antigravity import find_agy_binary, run_agy_prompt
from rocky_core.library_loader import LibraryBridgeEntry, register_library_bridge

from ..discovery.models import AppGraph, ApprovedFeature, FeaturePlan

ProgressCallback = Callable[[str], None]


@dataclass
class BuildScaffoldResult:
    bridge_dir: Path
    mcp_name: str
    apk_package: str
    app_label: str
    tier1_tools: list[str]
    skipped_forbidden: list[str]
    fixtures_copied: int
    total_python_loc: int
    tier2_tools: list[str] = field(default_factory=list)
    phase: str = "phase_a_ready"
    refined_by_agent: bool = False


MUTATING_NAV_EXCLUDES = (
    "add to cart",
    "add to bag",
    "buy now",
    "checkout",
    "place order",
    "remove",
    "delete",
)


def _tool_archetype(feat: ApprovedFeature) -> str:
    """Infer a flat, idiomatic parameter archetype from a Tier 1 feature's name & bucket."""
    name = _safe_py_ident(feat.tool_name)
    if feat.bucket == "tier1_stage":
        if "add_to_cart" in name or ("add" in name and "cart" in name):
            return "cart_add"
        return "stage_generic"
    if name.startswith("search_") or name.endswith("_search") or "_search_" in name:
        return "search"
    if "product_detail" in name or name.endswith("_details") or name.endswith("_detail"):
        return "detail"
    return "read_generic"


def _compact_fixture_summary(xml_text: str, package_name: str, *, max_nodes: int = 90) -> str:
    """Summarize a redacted UIAutomator XML into a compact visual tree for LLM refinement."""
    from rocky_core.device import parse_hierarchy
    from rocky_core.viewport import app_nodes, sort_visual

    nodes = sort_visual(app_nodes(parse_hierarchy(xml_text), package_name))
    lines: list[str] = []
    for n in nodes:
        if not (n.label or n.short_id or n.clickable or "EditText" in n.class_name):
            continue
        parts = [f"{n.short_class}"]
        if n.short_id:
            parts.append(f"id={n.short_id}")
        if n.clickable:
            parts.append("clickable")
        if n.text:
            parts.append(f"text={n.text[:60]!r}")
        if n.content_desc:
            parts.append(f"desc={n.content_desc[:60]!r}")
        parts.append(f"bounds={n.bounds}")
        lines.append(" ".join(parts))
        if len(lines) >= max_nodes:
            break
    return "\n".join(lines)


def _safe_py_ident(name: str) -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", name.lower()).strip("_")
    if not s or s[0].isdigit():
        s = f"tool_{s}"
    return s


def _build_selectors_py(plan: FeaturePlan, graph: AppGraph | None) -> str:
    """Generate grounded `selectors.py` referencing ONLY real observed anchors & screens."""
    screen_map: dict[str, dict] = {}
    if graph is not None:
        for s in graph.screens:
            anchor_ids = [e.short_id for e in s.interactive_elements if e.short_id][:6]
            headings = s.visible_headings[:5]
            screen_map[s.screen_id] = {
                "title": s.title,
                "anchor_ids": anchor_ids,
                "headings": headings,
                "nav_path": s.nav_path,
            }

    feature_anchors: dict[str, dict] = {}
    for feat in (*plan.tier1_features, *plan.tier2_features):
        nav_steps = [step for step in feat.nav_path if step and step.lower() != "home"]
        feature_anchors[_safe_py_ident(feat.tool_name)] = {
            "nav_path": nav_steps,
            "anchor_ids": feat.anchor_ids[:8],
            "screen_ids": feat.screen_ids[:6],
            "boundary_label": feat.boundary_label,
            "bucket": feat.bucket,
        }

    return f'''"""Grounded UI selectors for {plan.app_label} (`{plan.package_name}`).

Auto-generated from `mcp_spec.md` and PHI-redacted discovery fixtures.
Zero hardcoded pixel coordinates; all lookups strip Android 16 launcher taskbars.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from rocky_core.device import UiNode
from rocky_core.selectors import Locator, SelectorChain
from rocky_core.viewport import app_nodes

PACKAGE_NAME = {plan.package_name!r}
MCP_NAME = {plan.mcp_name!r}
APP_LABEL = {plan.app_label!r}

SCREEN_DEFINITIONS: dict[str, dict] = {pprint.pformat(screen_map, width=100, sort_dicts=False)}

FEATURE_SELECTORS: dict[str, dict] = {pprint.pformat(feature_anchors, width=100, sort_dicts=False)}

FORBIDDEN_FEATURES: frozenset[str] = frozenset({sorted([f.feature_id for f in plan.forbidden_features])!r})


def make_nav_chain(step_label: str, anchor_ids: Sequence[str] = ()) -> SelectorChain:
    """Build a resilient SelectorChain preferring safe resource-ids, then exact labels, avoiding CTA collisions."""
    cands: list[Locator] = []
    low_step = step_label.strip().lower()
    mutating_ctas = ("add to cart", "add to bag", "buy now", "checkout", "place order", "remove", "delete")
    mutating_id_hints = ("add_to_cart", "add_cart", "add_to_bag", "buy_now", "checkout", "place_order", "remove", "delete")
    action_verbs = ("add", "buy", "checkout", "place", "remove", "delete", "save", "send", "submit", "book", "confirm")
    step_tokens = [tok for tok in re.findall(r"[a-z0-9]+", low_step) if len(tok) >= 3]
    step_verbs = [v for v in action_verbs if v in step_tokens]
    is_mutating_step = any(cta in low_step for cta in mutating_ctas) or bool(step_verbs)
    mutating_excludes = [ex for ex in mutating_ctas if ex not in low_step]
    for aid in anchor_ids:
        if not aid:
            continue
        aid_low = aid.lower()
        if not is_mutating_step and any(h in aid_low for h in mutating_id_hints):
            continue
        if is_mutating_step and step_verbs and not any(v in aid_low for v in step_verbs):
            continue
        if low_step in aid_low or any(tok in aid_low for tok in step_tokens):
            cands.append(Locator(resource_id=aid, clickable_only=True))
            cands.append(Locator(resource_id=aid, clickable_only=False))
    if step_label:
        # 1. Exact matches first (climbing to clickable ancestor for Compose TextViews inside clickable Views)
        cands.append(Locator(content_desc=step_label, clickable_only=True, exact=True))
        cands.append(Locator(text=step_label, clickable_only=True, exact=True))
        cands.append(Locator(content_desc=step_label, clickable_only=False, clickable_ancestor=True, exact=True))
        cands.append(Locator(text=step_label, clickable_only=False, clickable_ancestor=True, exact=True))
        # 2. Safe substring fallback that explicitly excludes mutating CTAs (e.g., never match 'Add to Cart' for 'Cart')
        cands.append(
            Locator(
                content_desc=step_label,
                clickable_only=True,
                exclude_substrings=mutating_excludes,
            )
        )
        cands.append(
            Locator(
                text=step_label,
                clickable_only=False,
                clickable_ancestor=True,
                exclude_substrings=mutating_excludes,
            )
        )
    return SelectorChain(name=f"nav_{{step_label[:24]}}", candidates=cands)


def detect_screen(nodes: Sequence[UiNode], package_name: str | None = None) -> str:
    """Classify the currently visible screen using grounded discovery anchors & headings."""
    pkg = package_name or PACKAGE_NAME
    if pkg and pkg != PACKAGE_NAME:
        return f"external:{{pkg}}"
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return "empty_or_loading"

    visible_ids = {{n.short_id for n in pool if n.short_id}}
    visible_text = " | ".join((n.label or "").lower() for n in pool if n.label)

    # Login screen quick check
    if any("login" in sid.lower() or "signin" in sid.lower() for sid in visible_ids):
        return "login"

    best_screen = "authenticated_shell"
    best_score = 0
    for sid, meta in SCREEN_DEFINITIONS.items():
        score = 0
        for aid in meta.get("anchor_ids", []):
            if aid in visible_ids:
                score += 3
        title_low = str(meta.get("title") or "").strip().lower()
        if title_low and len(title_low) >= 3 and title_low in visible_text:
            score += 2
        for h in meta.get("headings", []):
            h_low = str(h).strip().lower()
            if h_low and len(h_low) >= 4 and h_low in visible_text:
                score += 1
        if score > best_score:
            best_score = score
            best_screen = sid
    return best_screen
'''


def _build_tier1_flows_py(plan: FeaturePlan) -> str:
    """Generate clean, grounded `flows/tier1_safe.py` with reusable navigation, search, & structured extraction."""
    fn_blocks: list[str] = []
    for feat in plan.tier1_features:
        fn_name = _safe_py_ident(feat.tool_name)
        doc = (feat.description or feat.title).replace('"""', "'")
        archetype = _tool_archetype(feat)
        if archetype == "search":
            fn_blocks.append(
                f'''
def {fn_name}(
    device: AndroidDevice,
    *,
    query: str = "",
    limit: int = 15,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """{doc}"""
    clean_query = (query or "").strip()
    if not clean_query:
        return {{
            "ok": False,
            "feature": {fn_name!r},
            "bucket": "tier1_read",
            "error": "A non-empty search query is required.",
            "items": [],
        }}
    meta = FEATURE_SELECTORS.get({fn_name!r}, {{}})
    nodes, search_bar = _prepare_search_bar(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    if search_bar is None:
        return {{
            "ok": False,
            "feature": {fn_name!r},
            "bucket": "tier1_read",
            "query": clean_query,
            "error": "Could not locate a top search input on the current screen.",
            "detected_screen": detect_screen(nodes, PACKAGE_NAME),
            "items": [],
        }}
    nodes = _submit_search(device, search_bar, clean_query)
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {{
        "ok": True,
        "feature": {fn_name!r},
        "bucket": "tier1_read",
        "query": clean_query,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }}
'''
            )
        elif archetype == "detail":
            fn_blocks.append(
                f'''
def {fn_name}(
    device: AndroidDevice,
    *,
    query: str = "",
    index: int = 0,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """{doc}"""
    if index < 0:
        raise ValueError("index must be >= 0.")
    meta = FEATURE_SELECTORS.get({fn_name!r}, {{}})
    clean_query = (query or "").strip()
    if clean_query:
        nodes, search_bar = _prepare_search_bar(
            device,
            nav_path=meta.get("nav_path", []),
            anchor_ids=meta.get("anchor_ids", []),
        )
        if search_bar is not None:
            nodes = _submit_search(device, search_bar, clean_query)
    else:
        nodes = navigate_to_feature(
            device,
            nav_path=meta.get("nav_path", []),
            anchor_ids=meta.get("anchor_ids", []),
        )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {{
        "ok": True,
        "feature": {fn_name!r},
        "bucket": "tier1_read",
        "query": clean_query,
        "index": index,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }}
'''
            )
        elif archetype == "cart_add":
            fulfillment_hint = (
                "pickup"
                if "pickup" in fn_name
                else ("shipping" if "shipping" in fn_name else ("delivery" if "delivery" in fn_name else ""))
            )
            fn_blocks.append(
                f'''
def {fn_name}(
    device: AndroidDevice,
    *,
    item_number: str = "",
    query: str = "",
    quantity: int = 1,
    index: int = 0,
    limit: int = 20,
) -> dict[str, Any]:
    """{doc}"""
    if quantity < 1:
        raise ValueError("quantity must be >= 1.")
    if index < 0:
        raise ValueError("index must be >= 0.")
    meta = FEATURE_SELECTORS.get({fn_name!r}, {{}})
    search_term = (item_number or query).strip().lstrip("#")
    if search_term:
        nodes, search_bar = _prepare_search_bar(
            device,
            nav_path=meta.get("nav_path", []),
            anchor_ids=meta.get("anchor_ids", []),
        )
        if search_bar is not None:
            nodes = _submit_search(device, search_bar, search_term)
    else:
        nodes = navigate_to_feature(
            device,
            nav_path=meta.get("nav_path", []),
            anchor_ids=meta.get("anchor_ids", []),
        )
    fulfillment = {fulfillment_hint!r}
    if fulfillment:
        ff_btn = _find_fulfillment_toggle(nodes, fulfillment)
        if ff_btn is not None:
            device.tap_node(ff_btn, pause=0.8)
            nodes = wait_settled(device, package_name=PACKAGE_NAME, timeout=5.0)
    boundary = meta.get("boundary_label") or "Add to Cart"
    add_buttons = _find_add_to_cart_buttons(nodes, boundary_label=boundary)
    if not add_buttons:
        return {{
            "ok": False,
            "feature": {fn_name!r},
            "bucket": "tier1_stage",
            "staged": False,
            "error": f"Could not locate '{{boundary}}' CTA button on the current screen.",
            "item_number": item_number,
            "query": query,
            "quantity": quantity,
            "detected_screen": detect_screen(nodes, PACKAGE_NAME),
            "items": extract_visible_records(nodes, limit=limit),
        }}
    chosen_btn = add_buttons[min(index, len(add_buttons) - 1)]
    device.tap_node(chosen_btn, pause=1.4)
    nodes = wait_settled(device, package_name=PACKAGE_NAME, timeout=6.0)
    return {{
        "ok": True,
        "feature": {fn_name!r},
        "bucket": "tier1_stage",
        "staged": True,
        "fulfillment": fulfillment or None,
        "item_number": item_number,
        "query": query,
        "quantity": quantity,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "items": extract_visible_records(nodes, limit=limit),
    }}
'''
            )
        elif archetype == "stage_generic":
            fn_blocks.append(
                f'''
def {fn_name}(
    device: AndroidDevice,
    *,
    query: str = "",
    value: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    """{doc}"""
    meta = FEATURE_SELECTORS.get({fn_name!r}, {{}})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    boundary = meta.get("boundary_label") or ""
    staged = False
    if boundary:
        chain = make_nav_chain(boundary, meta.get("anchor_ids", []))
        btn = chain.resolve(nodes, package=PACKAGE_NAME)
        if btn is not None:
            device.tap_node(btn, pause=1.2)
            nodes = device.dump_nodes()
            staged = True
    return {{
        "ok": True,
        "feature": {fn_name!r},
        "bucket": "tier1_stage",
        "staged": staged,
        "query": query,
        "value": value,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "items": extract_visible_records(nodes, limit=limit),
    }}
'''
            )
        else:
            fn_blocks.append(
                f'''
def {fn_name}(
    device: AndroidDevice,
    *,
    limit: int = 25,
    max_scrolls: int = 2,
) -> dict[str, Any]:
    """{doc}"""
    meta = FEATURE_SELECTORS.get({fn_name!r}, {{}})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    items = collect_scrolled_records(device, initial_nodes=nodes, limit=limit, max_scrolls=max_scrolls)
    return {{
        "ok": True,
        "feature": {fn_name!r},
        "bucket": "tier1_read",
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "count": len(items),
        "items": items,
    }}
'''
            )

    return f'''"""Phase A — Tier 1 Safe Autonomous Flows for {plan.app_label} (`{plan.package_name}`).

Includes read-only status/data extractors (`tier1_read`) and reversible staging flows (`tier1_stage`).
Zero hardcoded pixel coordinates; all screen parsing filters out Android 16 launcher taskbars.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from rocky_core.device import AndroidDevice, UiNode
from rocky_core.navigation import scroll_down, wait_settled
from rocky_core.selectors import find_clickable_ancestor
from rocky_core.viewport import ViewportMetrics, app_nodes, sort_visual

from ..selectors import (
    FEATURE_SELECTORS,
    PACKAGE_NAME,
    detect_screen,
    make_nav_chain,
)

logger = logging.getLogger("rocky.bridge.{_safe_py_ident(plan.mcp_name)}")


def _find_top_search_bar(nodes: Sequence[UiNode]) -> UiNode | None:
    """Locate a top-of-screen search EditText or search placeholder without hardcoded pixel coordinates."""
    pool = app_nodes(nodes, PACKAGE_NAME)
    if not pool:
        return None
    vp = ViewportMetrics.from_nodes(pool, package_name=PACKAGE_NAME)
    top_band = int(vp.screen_height * 0.24)
    min_width = int(vp.screen_width * 0.40)
    edits = [
        n
        for n in pool
        if ("EditText" in n.class_name or n.short_class == "EditText")
        and n.bounds[1] <= top_band
        and n.width >= min_width
        and not n.password
    ]
    if edits:
        edits.sort(key=lambda n: (n.bounds[1], n.bounds[0]))
        return edits[0]
    for n in pool:
        if n.bounds[1] > top_band:
            continue
        low = (n.text or n.content_desc or n.hint).strip().lower()
        if low and any(k in low for k in ("search", "what can we help you find", "find")):
            return find_clickable_ancestor(pool, n, max_height=top_band, package=PACKAGE_NAME)
    return None


def _prepare_search_bar(
    device: AndroidDevice,
    *,
    nav_path: Sequence[str] = (),
    anchor_ids: Sequence[str] = (),
) -> tuple[list[UiNode], UiNode | None]:
    """Ensure app is foreground and find a top search bar directly before falling back to nav_path."""
    device.wake_screen()
    cur_pkg, _ = device.current_app()
    if cur_pkg != PACKAGE_NAME:
        device.launch_app(PACKAGE_NAME, stop_first=False, wait=1.8)
    nodes = device.dump_nodes()
    bar = _find_top_search_bar(nodes)
    if bar is not None:
        return nodes, bar
    nodes = navigate_to_feature(device, nav_path=nav_path, anchor_ids=anchor_ids)
    return nodes, _find_top_search_bar(nodes)


def _submit_search(device: AndroidDevice, search_bar: UiNode, query: str) -> list[UiNode]:
    """Focus search bar, enter query, press enter, and wait until loading shimmers clear."""
    device.tap_node(search_bar, pause=0.9)
    nodes = device.dump_nodes()
    active_input = _find_top_search_bar(nodes) or search_bar
    device.set_field_text(active_input, query, clear_first=True)
    device.press_enter(pause=1.2)
    return wait_settled(device, package_name=PACKAGE_NAME, timeout=8.0)


def _find_fulfillment_toggle(nodes: Sequence[UiNode], fulfillment: str) -> UiNode | None:
    """Locate a Pickup / Shipping / Delivery fulfillment selector if visible on the current screen."""
    target = (fulfillment or "").strip().lower()
    if not target:
        return None
    pool = sort_visual(app_nodes(nodes, PACKAGE_NAME))
    for n in pool:
        sid = (n.short_id or "").lower()
        if target in sid and ("fulfill" in sid or "tile" in sid or "tab" in sid) and n.clickable:
            return n
    for n in pool:
        txt = (n.text or "").strip().lower()
        desc = (n.content_desc or "").strip().lower()
        if txt == target or desc.startswith(f"{{target}},"):
            return find_clickable_ancestor(pool, n, package=PACKAGE_NAME)
    return None


def _find_add_to_cart_buttons(nodes: Sequence[UiNode], *, boundary_label: str = "Add to Cart") -> list[UiNode]:
    """Locate real 'Add to cart' CTA buttons in visual order, never matching cart icon/tab."""
    pool = sort_visual(app_nodes(nodes, PACKAGE_NAME))
    want = (boundary_label or "add to cart").strip().lower()
    blocked_ids = ("cart_summary", "tab_cart", "cart_icon", "heart", "favorite", "wishlist")
    matches: list[UiNode] = []
    seen_bounds: set[tuple[int, int, int, int]] = set()
    for n in pool:
        sid = (n.short_id or "").lower()
        if any(b in sid for b in blocked_ids):
            continue
        txt = (n.text or "").strip().lower()
        desc = (n.content_desc or "").strip().lower()
        is_cta = (
            txt == want
            or txt in ("add to cart", "add to bag")
            or desc.startswith("add to cart")
            or ("add_cart" in sid or "add_to_cart" in sid)
        )
        if not is_cta:
            continue
        target = find_clickable_ancestor(pool, n, package=PACKAGE_NAME)
        if any(b in (target.short_id or "").lower() for b in blocked_ids):
            continue
        if target.bounds not in seen_bounds:
            seen_bounds.add(target.bounds)
            matches.append(target)
    return matches


def extract_visible_records(nodes: Sequence[UiNode], *, limit: int = 25) -> list[dict[str, Any]]:
    """Extract clean, deduplicated visible content rows from the current app viewport."""
    pool = sort_visual(app_nodes(nodes, PACKAGE_NAME))
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for n in pool:
        if n.password:
            continue
        label = (n.text or n.content_desc or "").strip()
        if not label or len(label) < 2:
            continue
        if label in seen:
            continue
        seen.add(label)
        entry: dict[str, Any] = {{"text": label}}
        if n.short_id:
            entry["id"] = n.short_id
        if n.clickable:
            entry["clickable"] = True
        records.append(entry)
        if len(records) >= limit:
            break
    return records


def collect_scrolled_records(
    device: AndroidDevice,
    *,
    initial_nodes: Sequence[UiNode],
    limit: int = 25,
    max_scrolls: int = 2,
) -> list[dict[str, Any]]:
    """Collect deduplicated items across bounded vertical scrolls (viewport-relative, zero hardcoded pixels)."""
    collected = extract_visible_records(initial_nodes, limit=limit)
    seen = {{r["text"] for r in collected}}
    if len(collected) >= limit or max_scrolls <= 0:
        return collected

    for _ in range(max_scrolls):
        if len(collected) >= limit:
            break
        try:
            scroll_down(device)
            more_nodes = device.dump_nodes()
        except Exception:
            break
        added = 0
        for rec in extract_visible_records(more_nodes, limit=limit):
            if rec["text"] not in seen:
                seen.add(rec["text"])
                collected.append(rec)
                added += 1
                if len(collected) >= limit:
                    break
        if added == 0:
            break
    return collected


def navigate_to_feature(
    device: AndroidDevice,
    *,
    nav_path: Sequence[str],
    anchor_ids: Sequence[str] = (),
) -> list[UiNode]:
    """Ensure target app is foreground and follow the grounded navigation path."""
    device.wake_screen()
    cur_pkg, _ = device.current_app()
    if cur_pkg != PACKAGE_NAME:
        device.launch_app(PACKAGE_NAME, stop_first=False, wait=1.8)

    nodes = device.dump_nodes()
    # Try returning to Home tab first if we are deep in another section
    home_chain = make_nav_chain("Home", ("tab-home", "tab_home", "tab_view_home"))
    if nav_path:
        home_node = home_chain.resolve(nodes, package=PACKAGE_NAME)
        if home_node is not None:
            device.tap_node(home_node, pause=0.8)
            nodes = device.dump_nodes()

    for step in nav_path:
        chain = make_nav_chain(step, anchor_ids)
        target = chain.resolve(nodes, package=PACKAGE_NAME)
        if target is not None:
            device.tap_node(target, pause=1.2)
            nodes = device.dump_nodes()
        else:
            logger.debug("Nav step %r not found directly on current screen; continuing.", step)
    return nodes
{"".join(fn_blocks)}
'''



def _build_tier2_flows_py(plan: FeaturePlan) -> str:
    """Generate Phase B — Tier 2 Human-Gated / Pre-Approved Prepare & Commit flows."""
    fn_blocks: list[str] = []
    for feat in plan.tier2_features:
        fn_name = _safe_py_ident(feat.tool_name)
        doc = (feat.description or feat.title).replace('"""', "'")
        fn_blocks.append(
            f'''
def prepare_{fn_name}(
    device: AndroidDevice,
    *,
    payload: str = "",
    recipient: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Prepare {doc} — navigates up to and strictly stops BEFORE the final commit button."""
    meta = FEATURE_SELECTORS.get({fn_name!r}, {{}})
    nodes = navigate_to_feature(
        device,
        nav_path=meta.get("nav_path", []),
        anchor_ids=meta.get("anchor_ids", []),
    )
    text_to_enter = payload or note
    filled_field = False
    if text_to_enter:
        for n in app_nodes(nodes, PACKAGE_NAME):
            if "EditText" in (n.class_name or "") and not n.password and n.enabled:
                device.set_field_text(n, text_to_enter, clear_first=True)
                nodes = device.dump_nodes()
                filled_field = True
                break
    boundary = meta.get("boundary_label") or ""
    boundary_visible = False
    if boundary:
        chain = make_nav_chain(boundary, meta.get("anchor_ids", []))
        boundary_visible = chain.resolve(nodes, package=PACKAGE_NAME) is not None
    digest = compute_screen_digest(nodes, PACKAGE_NAME)
    live_total = extract_order_total_usd(nodes, PACKAGE_NAME)
    return {{
        "screen_digest": digest,
        "order_total_usd": live_total,
        "recipient": recipient or None,
        "preview": {{
            "feature": {fn_name!r},
            "detected_screen": detect_screen(nodes, PACKAGE_NAME),
            "boundary_label": boundary or None,
            "boundary_visible": boundary_visible,
            "filled_field": filled_field,
            "payload_preview": text_to_enter[:160] if text_to_enter else "",
            "recipient": recipient or None,
            "order_total_usd": live_total,
            "visible_items": extract_visible_records(nodes, limit=15),
        }},
    }}


def commit_{fn_name}(
    device: AndroidDevice,
    pending: PendingApproval,
) -> dict[str, Any]:
    """Commit {doc} ONLY after server-side ApprovalEngine verification."""
    meta = FEATURE_SELECTORS.get({fn_name!r}, {{}})
    nodes = device.dump_nodes()
    boundary = pending.boundary_label or meta.get("boundary_label") or ""
    tapped_label = ""
    if boundary:
        chain = make_nav_chain(boundary, meta.get("anchor_ids", []))
        btn = chain.resolve(nodes, package=PACKAGE_NAME)
        if btn is not None:
            device.tap_node(btn, pause=1.5)
            tapped_label = boundary
            nodes = device.dump_nodes()
    return {{
        "status": "executed",
        "feature": {fn_name!r},
        "boundary_tapped": tapped_label or None,
        "detected_screen": detect_screen(nodes, PACKAGE_NAME),
        "confirmation_items": extract_visible_records(nodes, limit=12),
    }}
'''
        )

    return f'''"""Phase B — Tier 2 Human-Gated / Pre-Approved Flows for {plan.app_label} (`{plan.package_name}`).

Every Tier 2 workflow is strictly split into:
  1. `prepare_*`: navigates up to (and NEVER taps) the final commitment button, returning live preview + SHA-256 screen digest.
  2. `commit_*`: invoked ONLY by server-side `ApprovalEngine` after human confirmation or verified pre-approval limits.
"""

from __future__ import annotations

from typing import Any

from rocky_core.approval import PendingApproval, compute_screen_digest, extract_order_total_usd
from rocky_core.device import AndroidDevice
from rocky_core.viewport import app_nodes

from ..selectors import FEATURE_SELECTORS, PACKAGE_NAME, detect_screen, make_nav_chain
from .tier1_safe import extract_visible_records, navigate_to_feature
{"".join(fn_blocks)}
'''

def _build_bridge_py(plan: FeaturePlan, *, include_tier2: bool = True) -> str:
    """Generate thin, policy-enforcing `bridge.py` built on `RockyMcpApp`."""
    tier1_imports = ",\n    ".join(_safe_py_ident(f.tool_name) for f in plan.tier1_features)
    registrations: list[str] = []

    for feat in plan.tier1_features:
        fn_name = _safe_py_ident(feat.tool_name)
        doc = (feat.description or feat.title).replace('"""', "'")
        needs_confirm = feat.permission_mode in ("require_approval_during", "require_intervention")
        archetype = _tool_archetype(feat)
        dec = (
            f"@app.write_tool(name=app._prefixed({fn_name!r}), require_confirm=True)"
            if needs_confirm
            else f"@app.read_tool(name=app._prefixed({fn_name!r}))"
        )
        confirm_arg = ", confirm: bool = False" if needs_confirm else ""
        confirm_del = "\n        del confirm" if needs_confirm else ""

        if archetype == "search":
            registrations.append(
                f'''
    {dec}
    def tool_{fn_name}(query: str = "", limit: int = 15, max_scrolls: int = 2{confirm_arg}) -> Any:
        """{doc}"""{confirm_del}
        denied = _enforce_policy({fn_name!r})
        if denied is not None:
            return denied
        if not (query or "").strip():
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="query must be a non-empty search string.",
                recovery_hint="Pass a search term via query='...'.",
            )
        res = {fn_name}(dev, query=query, limit=limit, max_scrolls=max_scrolls)
        if not res.get("ok"):
            return error_tool_result(
                error_code="SEARCH_FAILED",
                message=str(res.get("error") or "Search failed."),
                recovery_hint="Verify the app is open and retry with a valid query.",
                detected_screen=res.get("detected_screen"),
            )
        return res
'''
            )
        elif archetype == "detail":
            registrations.append(
                f'''
    {dec}
    def tool_{fn_name}(query: str = "", index: int = 0, limit: int = 25, max_scrolls: int = 2{confirm_arg}) -> Any:
        """{doc}"""{confirm_del}
        denied = _enforce_policy({fn_name!r})
        if denied is not None:
            return denied
        if index < 0:
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="index must be >= 0.",
                recovery_hint="Use index=0 for the first matching item.",
            )
        return {fn_name}(dev, query=query, index=index, limit=limit, max_scrolls=max_scrolls)
'''
            )
        elif archetype == "cart_add":
            registrations.append(
                f'''
    {dec}
    def tool_{fn_name}(item_number: str = "", query: str = "", quantity: int = 1, index: int = 0{confirm_arg}) -> Any:
        """{doc}"""{confirm_del}
        denied = _enforce_policy({fn_name!r})
        if denied is not None:
            return denied
        if quantity < 1:
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="quantity must be >= 1.",
                recovery_hint="Pass a positive integer quantity.",
            )
        if index < 0:
            return error_tool_result(
                error_code="INVALID_ARGUMENT",
                message="index must be >= 0.",
                recovery_hint="Use index=0 for the top match.",
            )
        return {fn_name}(dev, item_number=item_number, query=query, quantity=quantity, index=index)
'''
            )
        elif archetype == "stage_generic":
            registrations.append(
                f'''
    {dec}
    def tool_{fn_name}(query: str = "", value: str = "", limit: int = 20{confirm_arg}) -> Any:
        """{doc}"""{confirm_del}
        denied = _enforce_policy({fn_name!r})
        if denied is not None:
            return denied
        return {fn_name}(dev, query=query, value=value, limit=limit)
'''
            )
        else:
            registrations.append(
                f'''
    {dec}
    def tool_{fn_name}(limit: int = 25, max_scrolls: int = 2{confirm_arg}) -> Any:
        """{doc}"""{confirm_del}
        denied = _enforce_policy({fn_name!r})
        if denied is not None:
            return denied
        return {fn_name}(dev, limit=limit, max_scrolls=max_scrolls)
'''
            )

    has_tier2 = bool(include_tier2 and plan.tier2_features)
    tier2_registrations: list[str] = []
    tier2_import_names: list[str] = []
    if has_tier2:
        for feat in plan.tier2_features:
            fn_name = _safe_py_ident(feat.tool_name)
            tier2_import_names.extend([f"prepare_{fn_name}", f"commit_{fn_name}"])
            doc = (feat.description or feat.title).replace('"""', "'")
            boundary_literal = repr(feat.boundary_label)
            summary_literal = repr(feat.title)
            tier2_registrations.append(
                f'''
    @app.write_tool(name=app._prefixed({fn_name!r}), require_confirm=False)
    def tool_{fn_name}(
        payload: str = "",
        recipient: str = "",
        note: str = "",
        max_expected_total_usd: float | None = None,
    ) -> Any:
        """{doc} (Tier 2 server-side gated: stages preview & requires approval unless pre-approved within limits.)"""
        denied = _enforce_policy({fn_name!r})
        if denied is not None:
            return denied
        return approval_engine.execute_or_stage(
            feature_id={fn_name!r},
            tool_name={fn_name!r},
            action_summary={summary_literal},
            boundary_label={boundary_literal},
            arguments={{
                "payload": payload,
                "recipient": recipient,
                "note": note,
                "max_expected_total_usd": max_expected_total_usd,
            }},
            order_total_usd=max_expected_total_usd,
            recipient=recipient or None,
            prepare_fn=lambda: prepare_{fn_name}(
                dev,
                payload=payload,
                recipient=recipient,
                note=note,
            ),
            commit_fn=lambda pending: commit_{fn_name}(dev, pending),
        )
'''
            )

    import_lines: list[str] = []
    if tier1_imports:
        import_lines.append(f"from .flows.tier1_safe import (\n    {tier1_imports},\n)")
    if tier2_import_names:
        joined_t2 = ",\n    ".join(tier2_import_names)
        import_lines.append(f"from .flows.tier2_gated import (\n    {joined_t2},\n)")
    import_block = "\n".join(import_lines) if import_lines else "# No Tier 1/Tier 2 tools configured"
    approval_import = "from rocky_core.approval import ApprovalEngine" if has_tier2 else ""
    approval_setup = (
        '''    approval_engine = ApprovalEngine(
        package_name=PACKAGE_NAME,
        mcp_name=MCP_NAME,
        policies_path=pol_path,
        ledger_path=ledger_path,
    )
    app.register_approval_tools(approval_engine)'''
        if has_tier2
        else "    del ledger_path"
    )
    phase_label = "Phase B: Tier 1 Safe + Tier 2 Server-Side Gated" if has_tier2 else "Phase A: Tier 1 Safe Autonomous"
    all_registrations = "".join(registrations) + "".join(tier2_registrations)

    return f'''"""Rocky Bridge MCP Server for {plan.app_label} (`{plan.package_name}`).

Generated from `mcp_spec.md` ({phase_label} + server-side policy guard).
Run over stdio via: `uv run rocky serve {plan.mcp_name}`
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rocky_core.antigravity import replay_playbook_hybrid
{approval_import}
from rocky_core.device import AndroidDevice
from rocky_core.mcp_app import RockyMcpApp, error_tool_result
from rocky_core.policies import DEFAULT_POLICIES_PATH, RockyPoliciesConfig
from rocky_core.profiles import RockyUserConfig, resolve_app_runtime

{import_block}
from .selectors import APP_LABEL, FORBIDDEN_FEATURES, MCP_NAME, PACKAGE_NAME, detect_screen

BRIDGE_DIR = Path(__file__).resolve().parent


def create_bridge_app(
    *,
    device: AndroidDevice | None = None,
    serial: str | None = None,
    policies_path: Path | None = None,
    ledger_path: Path | None = None,
    tool_prefix: str = "",
) -> RockyMcpApp:
    """Create the standardized RockyMcpApp server for {plan.app_label}."""
    cfg = RockyUserConfig.load()
    runtime = resolve_app_runtime(app_slug=MCP_NAME, package_name=PACKAGE_NAME, user_config=cfg)
    dev = device or AndroidDevice(package_name=PACKAGE_NAME, serial=serial or runtime.device_serial)
    pol_path = policies_path or DEFAULT_POLICIES_PATH

    app = RockyMcpApp(
        name=MCP_NAME,
        instructions=(
            f"Rocky Bridge MCP server for {{APP_LABEL}} ({{PACKAGE_NAME}}). "
            "Enforces server-side permissions from ~/.config/rocky/policies.yaml."
        ),
        device=dev,
        detect_screen=detect_screen,
        tool_prefix=tool_prefix,
    )
{approval_setup}

    def _enforce_policy(feature_id: str) -> Any | None:
        if feature_id in FORBIDDEN_FEATURES:
            return error_tool_result(
                error_code="FORBIDDEN_BY_POLICY",
                message=f"Feature '{{feature_id}}' is forbidden for any agent to use.",
                recovery_hint="This action cannot be invoked by AI agents.",
            )
        pols = RockyPoliciesConfig.load(pol_path)
        if pols.is_forbidden(package_name=PACKAGE_NAME, feature_id=feature_id, mcp_name=MCP_NAME):
            return error_tool_result(
                error_code="FORBIDDEN_BY_POLICY",
                message=f"Feature '{{feature_id}}' is marked forbidden in ~/.config/rocky/policies.yaml.",
                recovery_hint="Update policy via `rocky review` if you wish to permit this feature.",
            )
        return None

    @app.read_tool(name=app._prefixed("login"), acquire_lock=False)
    def tool_login(fast_only: bool = True) -> dict[str, Any]:
        """Ensure {plan.app_label} is signed in using the locked fast-path playbook (0 tokens)."""
        login_md = BRIDGE_DIR / "login.md"
        login_lock = BRIDGE_DIR / "login.lock.json"
        target_file = login_md if login_md.is_file() else login_lock
        if not target_file.is_file():
            return {{"ok": True, "status": "no_login_playbook", "message": "No login playbook required."}}
        res = replay_playbook_hybrid(
            target_file,
            target_serial=dev.resolved_serial(),
            mode="fast" if fast_only else "auto",
        )
        return {{
            "ok": res.ok,
            "mode_used": res.mode_used,
            "message": res.message,
            "steps_executed": res.steps_executed,
        }}
{all_registrations}
    return app


def main() -> None:
    create_bridge_app().run_stdio()


if __name__ == "__main__":
    main()
'''


def _maybe_refine_flows_with_agy(
    *,
    bridge_dir: Path,
    plan: FeaturePlan,
    model: str | None = None,
    on_progress: ProgressCallback | None = None,
) -> bool:
    """Optionally ask Antigravity (`--effort low`) to enrich selectors, parsers, and tool flows using compact XML trees."""
    if find_agy_binary() is None:
        return False
    flows_py = bridge_dir / "flows" / "tier1_safe.py"
    selectors_py = bridge_dir / "selectors.py"
    bridge_py = bridge_dir / "bridge.py"
    spec_md = bridge_dir / "spec.md"
    if not flows_py.is_file() or not spec_md.is_file():
        return False

    # Provide compact visual tree summaries (far denser & more useful than raw truncated XML!)
    fixtures = sorted((bridge_dir / "tests" / "fixtures").glob("*.xml"))[:5]
    fixture_excerpts = "\n\n".join(
        f"### {fx.name}\n```text\n{_compact_fixture_summary(fx.read_text(encoding='utf-8'), plan.package_name)}\n```"
        for fx in fixtures
    )

    prompt = f"""You are Rocky Bridge's Phase 3 MCP Code Refiner.
Review `spec.md`, the compact UI trees from redacted fixtures, and the scaffolded bridge files below.
Improve screen detection (`selectors.py`), structured parsing & multi-step workflows (`flows/tier1_safe.py`), and flat tool parameters (`bridge.py`) so every tool fulfills the user's goals cleanly.

HARD RULES (validated immediately by AST + flat-schema check):
- Keep ALL tool names registered in `bridge.py` identical and NEVER expose forbidden features.
- Keep MCP tool input schemas flat (primitives with sensible defaults; no nested dicts/unions).
- ZERO hardcoded pixel coordinates (`tap_xy`, `click`, raw `swipe`). Use `ViewportMetrics` ratios and bounding-box containment.
- ZERO `print(...)` statements (stdout is reserved for MCP stdio!).
- ZERO references to `com.android.systemui` or `com.android.launcher3`.
- Always wait for loading shimmers / progress bars to clear (`wait_settled`) before scraping search results or detail pages.
- NEVER match cart icon / summary views (`cart_summary_view`, `tab_cart`) when locating an `Add to cart` CTA button; return `ok=False` if no real CTA button is found.
- For retail/shopping apps, parse structured product cards (title, price, unit price, rating, stock, fulfillment) and structured cart summaries, and honor `index`, `quantity`, and fulfillment (`pickup` vs `shipping`).
- Output updated file(s) using exact markers:
  ```python path=selectors.py
  <full file contents>
  ```
  ```python path=flows/tier1_safe.py
  <full file contents>
  ```
  (Include `bridge.py` only if tool parameters changed.)
  Do NOT run shell commands.

SPEC (`spec.md`):
```markdown
{spec_md.read_text(encoding='utf-8')[:4500]}
```

CURRENT `selectors.py`:
```python
{selectors_py.read_text(encoding='utf-8') if selectors_py.is_file() else ''}
```

CURRENT `flows/tier1_safe.py`:
```python
{flows_py.read_text(encoding='utf-8')}
```

COMPACT REDACTED FIXTURE TREES:
{fixture_excerpts}
"""
    if on_progress:
        on_progress("Refining selectors & Tier 1 parsers with Antigravity (`agy --effort low`)...")
    res = run_agy_prompt(prompt, model=model, effort="low", timeout_s=120.0, on_progress=on_progress)
    if not res.ok or not res.text:
        return False

    allowed_targets = {
        "selectors.py": selectors_py,
        "flows/tier1_safe.py": flows_py,
        "bridge.py": bridge_py,
    }
    patches: list[tuple[Path, str]] = []
    for m in re.finditer(r"```python\s+path=([^\s`]+)\s*\n([\s\S]*?)```", res.text, re.IGNORECASE):
        rel = m.group(1).strip().lstrip("./")
        if rel not in allowed_targets:
            continue
        code = m.group(2).strip() + "\n"
        try:
            compile(code, str(allowed_targets[rel]), "exec")
        except SyntaxError:
            return False
        patches.append((allowed_targets[rel], code))

    # Backwards-compatible fallback: single unlabeled ```python ... ``` block updates flows/tier1_safe.py
    if not patches:
        m = re.search(r"```python\s*\n([\s\S]*?)```", res.text, re.IGNORECASE)
        if not m:
            return False
        code = m.group(1).strip() + "\n"
        try:
            compile(code, str(flows_py), "exec")
        except SyntaxError:
            return False
        patches.append((flows_py, code))

    for dst, code in patches:
        dst.write_text(code, encoding="utf-8")
    return True


def scaffold_tier1_bridge(
    spec_md_path: Path,
    *,
    library_dir: Path,
    work_dir: Path | None = None,
    include_tier2: bool = True,
    use_agy_refine: bool = False,
    model: str | None = None,
    on_progress: ProgressCallback | None = None,
) -> BuildScaffoldResult:
    """Scaffold a complete, grounded Tier 1 MCP bridge inside `library/<mcp_name>/` from `mcp_spec.md`."""
    plan = FeaturePlan.load_markdown(spec_md_path)
    src_work_dir = work_dir or spec_md_path.parent
    bridge_dir = library_dir / plan.mcp_name
    flows_dir = bridge_dir / "flows"
    tests_dir = bridge_dir / "tests"
    fixtures_dst = tests_dir / "fixtures"

    flows_dir.mkdir(parents=True, exist_ok=True)
    fixtures_dst.mkdir(parents=True, exist_ok=True)

    # Load optional discovery AppGraph for grounded screen detection & anchors
    graph_path = src_work_dir / "discovery" / "app_graph.json"
    graph = AppGraph.load(graph_path) if graph_path.is_file() else None

    # Copy human-editable specs & verified fast-path lockfile (ZERO personal secrets!)
    shutil.copy2(spec_md_path, bridge_dir / "spec.md")
    for fname in ("login.md", "login.lock.json"):
        src_f = src_work_dir / fname
        if src_f.is_file():
            shutil.copy2(src_f, bridge_dir / fname)

    # Copy PHI-redacted XML fixtures from discovery/
    fixtures_copied = 0
    disc_fixtures = src_work_dir / "discovery" / "fixtures"
    if disc_fixtures.is_dir():
        for fx in sorted(disc_fixtures.glob("*.xml")):
            shutil.copy2(fx, fixtures_dst / fx.name)
            fixtures_copied += 1

    # Write Python bridge package files
    (bridge_dir / "__init__.py").write_text(
        f'"""Rocky Bridge MCP package for {plan.app_label} (`{plan.package_name}`)."""\n',
        encoding="utf-8",
    )
    (flows_dir / "__init__.py").write_text(
        '"""Grounded Tier 1 Safe workflows."""\n',
        encoding="utf-8",
    )
    has_tier2 = bool(include_tier2 and plan.tier2_features)
    (bridge_dir / "selectors.py").write_text(_build_selectors_py(plan, graph), encoding="utf-8")
    (flows_dir / "tier1_safe.py").write_text(_build_tier1_flows_py(plan), encoding="utf-8")
    tier2_flow_path = flows_dir / "tier2_gated.py"
    if has_tier2:
        tier2_flow_path.write_text(_build_tier2_flows_py(plan), encoding="utf-8")
    elif tier2_flow_path.is_file():
        tier2_flow_path.unlink()
    (bridge_dir / "bridge.py").write_text(_build_bridge_py(plan, include_tier2=has_tier2), encoding="utf-8")

    refined = False
    if use_agy_refine:
        refined = _maybe_refine_flows_with_agy(
            bridge_dir=bridge_dir,
            plan=plan,
            model=model,
            on_progress=on_progress,
        )

    # Generate multi-condition golden pytest suite
    from ..verifier.golden_tests import write_golden_test_suite

    write_golden_test_suite(bridge_dir=bridge_dir, plan=plan, include_tier2=has_tier2)

    # Count Python LOC (excluding generated tests)
    py_files = [
        bridge_dir / "selectors.py",
        flows_dir / "tier1_safe.py",
        flows_dir / "tier2_gated.py",
        bridge_dir / "bridge.py",
    ]
    total_loc = sum(len(pf.read_text(encoding="utf-8").splitlines()) for pf in py_files if pf.is_file())
    phase_status = "phase_b_ready" if has_tier2 else "phase_a_ready"

    # Register cleanly in `library/index.yaml`
    register_library_bridge(
        library_dir=library_dir,
        entry=LibraryBridgeEntry(
            mcp_name=plan.mcp_name,
            apk_package=plan.package_name,
            app_label=plan.app_label,
            bridge_dir=plan.mcp_name,
            tier1_tool_count=len(plan.tier1_features),
            tier2_tool_count=len(plan.tier2_features),
            forbidden_count=len(plan.forbidden_features),
            status=phase_status,
        ),
    )

    return BuildScaffoldResult(
        bridge_dir=bridge_dir,
        mcp_name=plan.mcp_name,
        apk_package=plan.package_name,
        app_label=plan.app_label,
        tier1_tools=[_safe_py_ident(f.tool_name) for f in plan.tier1_features],
        tier2_tools=[_safe_py_ident(f.tool_name) for f in plan.tier2_features] if has_tier2 else [],
        skipped_forbidden=[f.feature_id for f in plan.forbidden_features],
        fixtures_copied=fixtures_copied,
        total_python_loc=total_loc,
        phase=phase_status,
        refined_by_agent=refined,
    )


# Alias for Phase B full builds
scaffold_bridge = scaffold_tier1_bridge
