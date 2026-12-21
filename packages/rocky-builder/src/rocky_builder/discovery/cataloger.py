"""Plain-English Two-Tier Feature Cataloger (Tier 1 Safe Autonomous vs. Tier 2 Human-Gated).

Consumes ONLY the locally PHI-redacted `AppGraph` and produces workflow-oriented MCP tool
candidates (`FeatureCatalog`) grouped into:
- `tier1_read`   (Tier 1 Safe Autonomous: reading status, lists, details, search)
- `tier1_stage`  (Tier 1 Safe Autonomous: reversible staging like adding products to cart, saving drafts)
- `tier2_commit` (Tier 2 Human-Gated / Pre-Approved: sending messages, completing checkout/orders, booking, refills)
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from rocky_core.antigravity import find_agy_binary, run_agy_prompt

from .models import AppGraph, BoundaryAction, FeatureCandidate, FeatureCatalog

ProgressCallback = Callable[[str], None]


def _slugify_tool(name: str, prefix: str = "") -> str:
    raw = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    raw = re.sub(r"_+", "_", raw)
    if prefix and not raw.startswith(prefix):
        raw = f"{prefix}_{raw}" if raw else prefix
    return raw[:48] or "inspect_screen"


def _summarize_graph_for_agy(graph: AppGraph) -> dict:
    return {
        "package_name": graph.package_name,
        "mcp_name": graph.mcp_name,
        "app_label": graph.app_label,
        "user_guidance": graph.user_guidance.model_dump() if graph.user_guidance else None,
        "screens": [
            {
                "screen_id": s.screen_id,
                "title": s.title,
                "nav_path": s.nav_path,
                "headings": s.visible_headings[:8],
                "has_scrollable_list": s.has_scrollable_list,
                "anchor_ids": [e.short_id for e in s.interactive_elements if e.short_id][:10],
                "staging_buttons": [{"label": b.label, "id": b.short_id} for b in s.staging_boundaries],
                "commit_buttons": [{"label": b.label, "id": b.short_id} for b in s.commit_boundaries],
            }
            for s in graph.screens
        ],
    }


def _build_catalog_prompt(graph: AppGraph, *, missing_hints: list[str] | None = None) -> str:
    summary = _summarize_graph_for_agy(graph)
    return f"""You are Rocky Bridge's MCP Capability Architect.
Analyze the PHI-redacted Android AppGraph below and propose a clean, workflow-oriented catalog of MCP features the user can approve or skip.

STRICT TAXONOMY RULES:
1. Classify EVERY feature into exactly one `bucket`:
   - `tier1_read`   (runtime_tier=`tier1_safe`): Read-only status, lists, details, search (e.g. `get_order_status`, `list_medications`, `get_vitals`, `list_messages`).
   - `tier1_stage`  (runtime_tier=`tier1_safe`): Safe, reversible staging actions that do NOT spend money or send external communications (e.g. `add_to_cart`, `save_draft`, `save_for_later`). Set `requires_show_me_once: true`.
   - `tier2_commit` (runtime_tier=`tier2_gated`): External or irreversible commitments (e.g. `complete_order`, `send_message`, `book_appointment`, `request_refill`, `cancel_order`). Set `requires_show_me_once: true`.
2. Ground EVERY feature strictly in real `screen_ids`, `nav_path`, and `anchor_ids` present in the AppGraph. Do NOT invent screens or buttons that weren't observed.
3. Design workflow-oriented tools (5-16 cohesive features max, no 1:1 low-level click wrappers).
   If `user_guidance` is provided (app_description + desired_features), prioritize covering every requested feature that is grounded in the observed screens/boundaries while also including other clear capabilities found in the app.
   {f'USER-REPORTED MISSING FEATURES TO INCLUDE IF OBSERVED IN GRAPH: {missing_hints}' if missing_hints else ''}
4. Return ONLY valid JSON matching this schema (no markdown fences, no commentary, do NOT run shell commands):
{{
  "features": [
    {{
      "feature_id": "snake_case_tool_name",
      "title": "Short Plain-English Title",
      "description": "One clear sentence explaining what this feature does.",
      "bucket": "tier1_read | tier1_stage | tier2_commit",
      "runtime_tier": "tier1_safe | tier2_gated",
      "screen_ids": ["screen_01"],
      "nav_path": ["Home", "Orders"],
      "anchor_ids": ["tab_orders"],
      "boundary_label": null,
      "requires_show_me_once": false
    }}
  ]
}}

APP GRAPH (PHI-REDACTED JSON):
{json.dumps(summary, indent=2)}
"""


def _deterministic_catalog(graph: AppGraph) -> list[FeatureCandidate]:
    """Grounded offline feature cataloger mapping every discovered screen & boundary cleanly."""
    features: list[FeatureCandidate] = []
    seen_ids: set[str] = set()

    # 1. Tier 1A: Safe Read features from every discovered screen
    for screen in graph.screens:
        title_clean = screen.title.strip() or screen.screen_id
        low = title_clean.lower()
        if any(w in low for w in ("order", "delivery", "shipment", "track")):
            fid = _slugify_tool(f"get_{title_clean}_status")
            desc = f"Read current status and history from the '{title_clean}' screen."
        elif any(w in low for w in ("message", "inbox", "chat", "talk", "support", "mail")):
            fid = _slugify_tool(f"list_{title_clean}")
            desc = f"Read recent messages and threads from '{title_clean}'."
        elif any(w in low for w in ("med", "rx", "prescrip", "pharmacy")):
            fid = _slugify_tool(f"list_{title_clean}")
            desc = f"Read active medications and prescription details from '{title_clean}'."
        elif any(w in low for w in ("vital", "weight", "health", "lab", "result")):
            fid = _slugify_tool(f"get_{title_clean}")
            desc = f"Read latest health readings and status from '{title_clean}'."
        elif any(w in low for w in ("appt", "appointment", "visit", "schedule", "calendar")):
            fid = _slugify_tool(f"list_{title_clean}")
            desc = f"Read upcoming and past appointments from '{title_clean}'."
        elif any(w in low for w in ("cart", "bag", "basket")):
            fid = _slugify_tool(f"view_{title_clean}")
            desc = f"Inspect items and totals currently staged in '{title_clean}'."
        elif screen.screen_id == "screen_00":
            fid = _slugify_tool(f"get_{graph.mcp_name}_status")
            desc = f"Read main dashboard summary and status from {graph.app_label}."
        else:
            fid = _slugify_tool(title_clean, prefix="read")
            desc = f"Read status and visible items from the '{title_clean}' screen."

        if fid in seen_ids:
            fid = f"{fid}_{screen.screen_id}"
        seen_ids.add(fid)

        anchors = [e.short_id for e in screen.interactive_elements if e.short_id][:6]
        features.append(
            FeatureCandidate(
                feature_id=fid,
                title=f"Read {title_clean}",
                description=desc,
                bucket="tier1_read",
                runtime_tier="tier1_safe",
                screen_ids=[screen.screen_id],
                nav_path=list(screen.nav_path),
                anchor_ids=anchors,
                requires_show_me_once=False,
            )
        )

    # 2. Tier 1B: Safe Reversible Staging features from detected staging boundaries
    def _add_boundary_feature(b: BoundaryAction) -> None:
        is_stage = b.bucket == "tier1_stage"
        low = b.label.lower()
        if "cart" in low or "bag" in low or "basket" in low:
            fid = "add_to_cart"
            title = "Add Product to Cart"
            desc = f"Stage an item in the shopping cart via '{b.label}' on '{b.screen_title}' (reversible; does not check out)."
        elif "draft" in low:
            fid = "save_draft"
            title = "Save Draft"
            desc = f"Save a draft via '{b.label}' on '{b.screen_title}' without sending."
        elif "checkout" in low or "place order" in low or "buy now" in low or "pay" in low:
            fid = "complete_order"
            title = "Complete Order / Checkout"
            desc = f"Complete checkout / place order via '{b.label}' on '{b.screen_title}' (requires human approval or pre-approval policy)."
        elif "send" in low or "reply" in low:
            fid = "send_message"
            title = "Send Message"
            desc = f"Send an external message via '{b.label}' on '{b.screen_title}' (requires human approval or pre-approval policy)."
        elif "refill" in low:
            fid = "request_refill"
            title = "Request Prescription Refill"
            desc = f"Submit a refill request via '{b.label}' on '{b.screen_title}' (requires human approval or pre-approval policy)."
        elif "book" in low or "schedule" in low or "appointment" in low:
            fid = "book_appointment"
            title = "Book / Schedule Appointment"
            desc = f"Book or schedule via '{b.label}' on '{b.screen_title}' (requires human approval or pre-approval policy)."
        elif "cancel" in low or "delete" in low:
            fid = _slugify_tool(b.label)
            title = b.label.title()
            desc = f"Irreversible action '{b.label}' on '{b.screen_title}' (requires human approval or pre-approval policy)."
        else:
            fid = _slugify_tool(b.label)
            title = b.label.title()
            desc = (
                f"Reversible staging action '{b.label}' on '{b.screen_title}'."
                if is_stage
                else f"External commitment action '{b.label}' on '{b.screen_title}' (requires human approval or pre-approval policy)."
            )

        if fid in seen_ids:
            return
        seen_ids.add(fid)
        features.append(
            FeatureCandidate(
                feature_id=fid,
                title=title,
                description=desc,
                bucket=b.bucket,
                runtime_tier="tier1_safe" if is_stage else "tier2_gated",
                screen_ids=[b.screen_id],
                nav_path=list(b.nav_path),
                anchor_ids=[b.short_id] if b.short_id else [],
                boundary_label=b.label,
                requires_show_me_once=True,
            )
        )

    for b in graph.staging_boundaries:
        _add_boundary_feature(b)
    for b in graph.commit_boundaries:
        _add_boundary_feature(b)

    return features


def render_catalog_markdown(catalog: FeatureCatalog) -> str:
    """Render a clean human-readable `catalog.md` split into Tier 1 Safe vs. Tier 2 Gated."""
    t1_read = [f for f in catalog.features if f.bucket == "tier1_read"]
    t1_stage = [f for f in catalog.features if f.bucket == "tier1_stage"]
    t2 = [f for f in catalog.features if f.bucket == "tier2_commit"]

    lines = [
        f"# {catalog.app_label} — Discovered Feature Catalog",
        f"- **APK Package:** `{catalog.package_name}` | **MCP Server:** `{catalog.mcp_name}` | **Synthesized By:** `{catalog.synthesized_by}`",
        *( [f"- **User App Description:** {catalog.user_guidance.app_description}"] if catalog.user_guidance and catalog.user_guidance.app_description else [] ),
        *( [f"- **Requested Goals:** {', '.join(catalog.user_guidance.desired_features)}"] if catalog.user_guidance and catalog.user_guidance.desired_features else [] ),
        "",
        "## Phase A — Tier 1 (Safe Autonomous Features)",
        "",
        "### Tier 1A — Reading Status & Data",
    ]
    if t1_read:
        for f in t1_read:
            path_str = " → ".join(f.nav_path) if f.nav_path else "Home"
            lines.append(f"- **`{f.feature_id}`** — **{f.title}**: {f.description} *(Path: {path_str})*")
    else:
        lines.append("- *(None detected)*")

    lines.extend(["", "### Tier 1B — Safe Reversible Staging (e.g., Add to Cart, Save Draft)"])
    if t1_stage:
        for f in t1_stage:
            lines.append(
                f"- **`{f.feature_id}`** — **{f.title}**: {f.description} "
                f"*(Boundary: `{f.boundary_label or 'detected'}`)*"
            )
    else:
        lines.append("- *(None detected)*")

    lines.extend(["", "## Phase B — Tier 2 (Human-Gated / Pre-Approved Commitments)"])
    if t2:
        for f in t2:
            lines.append(
                f"- **`{f.feature_id}`** — **{f.title}**: {f.description} "
                f"*(Boundary: `{f.boundary_label or 'detected'}` — requires user intervention or pre-approval)*"
            )
    else:
        lines.append("- *(None detected)*")

    lines.append("")
    return "\n".join(lines)


def _parse_agy_catalog_json(raw_text: str) -> list[FeatureCandidate] | None:
    txt = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*\n([\s\S]*?)```", txt, re.IGNORECASE)
    if fence:
        txt = fence.group(1).strip()
    start = txt.find("{")
    end = txt.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        data = json.loads(txt[start : end + 1])
        items = data.get("features") if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            return None
        parsed: list[FeatureCandidate] = []
        for item in items:
            cand = FeatureCandidate.model_validate(item)
            # Enforce tier invariant strictly!
            if cand.bucket == "tier2_commit":
                cand.runtime_tier = "tier2_gated"
            else:
                cand.runtime_tier = "tier1_safe"
            parsed.append(cand)
        return parsed
    except Exception:
        return None


def build_feature_catalog(
    graph: AppGraph,
    *,
    out_dir: Path,
    use_agy: bool = True,
    model: str | None = None,
    missing_hints: list[str] | None = None,
    existing_catalog: FeatureCatalog | None = None,
    on_progress: ProgressCallback | None = None,
) -> tuple[FeatureCatalog, Path]:
    """Synthesize `catalog.json` + `catalog.md` from a PHI-redacted `AppGraph`."""
    synthesized_by: str = "deterministic"
    features: list[FeatureCandidate] | None = None

    if use_agy and find_agy_binary() is not None:
        if on_progress:
            on_progress("Cataloging discovered Tier 1 & Tier 2 features with Antigravity (`agy`)...")
        res = run_agy_prompt(
            _build_catalog_prompt(graph, missing_hints=missing_hints),
            model=model,
            effort="low",
            timeout_s=120.0,
            on_progress=on_progress,
        )
        if res.ok and res.text:
            parsed = _parse_agy_catalog_json(res.text)
            if parsed:
                features = parsed
                synthesized_by = "antigravity"

    if features is None:
        features = _deterministic_catalog(graph)
        synthesized_by = "deterministic"

    if existing_catalog is not None:
        merged: list[FeatureCandidate] = list(existing_catalog.features)
        known_ids = {f.feature_id for f in merged}
        for cand in features:
            if cand.feature_id not in known_ids:
                known_ids.add(cand.feature_id)
                merged.append(cand)
        features = merged

    catalog = FeatureCatalog(
        package_name=graph.package_name,
        mcp_name=graph.mcp_name,
        app_label=graph.app_label,
        synthesized_by=synthesized_by,  # type: ignore[arg-type]
        user_guidance=graph.user_guidance,
        features=features,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    catalog.save(out_dir / "catalog.json")
    md_path = out_dir / "catalog.md"
    md_path.write_text(render_catalog_markdown(catalog), encoding="utf-8")
    return catalog, md_path
