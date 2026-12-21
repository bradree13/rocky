"""Synthesize a clean, human-editable `login.md` playbook from a passive walkthrough trace.

Uses Antigravity (`agy`) by default to interpret the redacted frame-by-frame screen diffs
accurately (eliminating brittle heuristic mis-guesses like confusing `login-use-email-link`
with `login-send-code-btn`), with an offline deterministic Markdown fallback (`--no-agent`).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from rocky_core.antigravity import find_agy_binary, run_agy_prompt
from rocky_core.device import parse_hierarchy
from rocky_core.driver import is_stable_resource_id
from rocky_core.playbook import (
    LoginPlaybookMeta,
    parse_login_playbook,
    render_login_playbook,
)
from rocky_core.profiles import AppBindingConfig, OtpChannelConfig, RockyUserConfig
from rocky_core.viewport import app_nodes

from ..redactor import LocalPhiRedactor
from .patterns import LoginPatternSpec
from .recipe_compiler import ClarifiedSlots, _extract_final_shell_locators
from .walkthrough import WalkthroughSession

ProgressCallback = Callable[[str], None]


def summarize_walkthrough_trace(
    session: WalkthroughSession,
    *,
    redactor: LocalPhiRedactor | None = None,
    pattern: LoginPatternSpec | None = None,
) -> dict[str, Any]:
    """Build a compact, locally PHI-redacted frame-by-frame summary for Antigravity synthesis."""
    frames_summary: list[dict[str, Any]] = []
    prev_ids: set[str] = set()

    for frame in session.frames:
        nodes = parse_hierarchy(frame.redacted_xml)
        pool = app_nodes(nodes, frame.package_name) if frame.package_name else nodes
        elements: list[dict[str, Any]] = []
        curr_ids: set[str] = set()
        seen_keys: set[tuple[str, str, str]] = set()

        for n in pool:
            sid = n.short_id if is_stable_resource_id(n.short_id) else ""
            if sid:
                curr_ids.add(sid)
            is_edit = "edittext" in n.class_name.lower()
            desc = n.content_desc.strip()
            raw_txt = "[PASSWORD]" if n.password else n.text.strip()
            if redactor and raw_txt and not n.password:
                raw_txt = redactor.redact_text(raw_txt)
                desc = redactor.redact_text(desc) if desc else ""
            # Mask user-typed values inside EditText fields so PII never enters trace summaries
            if is_edit and raw_txt and raw_txt != "[PASSWORD]":
                raw_txt = "<FILLED>"

            if not (sid or desc or raw_txt or is_edit):
                continue
            key = (sid, desc[:40], raw_txt[:40])
            if key in seen_keys:
                continue
            seen_keys.add(key)
            item: dict[str, Any] = {"class": n.short_class}
            if sid:
                item["id"] = sid
            if desc:
                item["desc"] = desc[:60]
            if raw_txt:
                item["text"] = raw_txt[:60]
            if n.clickable:
                item["clickable"] = True
            if is_edit:
                item["editable"] = True
            elements.append(item)
            if len(elements) >= 28:
                break

        # Skip pure duplicate frames with identical elements & package
        if frames_summary and frames_summary[-1]["package"] == frame.package_name and frames_summary[-1]["elements"] == elements:
            continue

        added = sorted(curr_ids - prev_ids) if prev_ids else sorted(curr_ids)
        removed = sorted(prev_ids - curr_ids) if prev_ids else []
        prev_ids = curr_ids

        frames_summary.append(
            {
                "frame": frame.index,
                "package": frame.package_name,
                "added_ids": added[:12],
                "removed_ids": removed[:12],
                "elements": elements,
            }
        )

    observed_actions = [
        {
            "step": a.step_index,
            "kind": a.kind,
            "slot": a.slot_guess,
            "target_id": a.target_resource_id,
            "target_label": a.target_label,
            "note": a.note,
        }
        for a in session.actions
    ]

    return {
        "app_label": session.app_label,
        "package_name": session.package_name,
        "declared_login_pattern": (
            {
                "id": pattern.pattern_id,
                "description": pattern.summary,
                "primary_slot": pattern.primary_slot,
                "uses_password": pattern.uses_password,
                "otp_helper_package": pattern.otp_helper_package,
                "requires_login_steps": pattern.requires_login_steps,
            }
            if pattern is not None
            else ({"id": session.login_pattern} if session.login_pattern else None)
        ),
        "observed_otp_helper_package": session.observed_otp_helper_package,
        "frames": frames_summary,
        "heuristic_hints": observed_actions,
    }


def _extract_markdown_from_agy(raw_text: str) -> str | None:
    """Pull a valid YAML-frontmatter Markdown document out of an Antigravity response."""
    txt = raw_text.strip()
    # Strip surrounding fenced code block if present
    fence = re.search(r"```(?:markdown|md)?\s*\n(---[\s\S]*?)```", txt, re.IGNORECASE)
    if fence:
        txt = fence.group(1).strip()
    elif "---" in txt and not txt.startswith("---"):
        idx = txt.find("---")
        txt = txt[idx:].strip()
    if txt.startswith("---") and txt.count("---") >= 2:
        return txt + "\n"
    return None


def _build_synthesis_prompt(
    meta: LoginPlaybookMeta,
    trace: dict[str, Any],
) -> str:
    return f"""You are Rocky Bridge's Login Playbook Synthesizer.
Analyze the PHI-redacted Android UI walkthrough trace below and produce a clean, concise, human-editable `login.md` Markdown playbook.

REQUIRED YAML FRONTMATTER (copy these exact values; you may populate `authenticated_shell_ids` from the final logged-in screen):
```yaml
schema_version: '2.2'
slug: {meta.slug}
{f"mcp_name: {meta.mcp_name}" if meta.mcp_name else ""}
app_label: {meta.app_label}
package_name: {meta.package_name}
{f"login_pattern: {meta.login_pattern}" if meta.login_pattern else ""}
{f"identity_name: {meta.identity_name}" if meta.identity_name else ""}
{f"otp_channel_name: {meta.otp_channel_name}" if meta.otp_channel_name else ""}
{f"otp_helper_package: {meta.otp_helper_package}" if meta.otp_helper_package else ""}
{f"otp_sender_hint: {meta.otp_sender_hint}" if meta.otp_sender_hint else ""}
{f"entry_intent_url: {meta.entry_intent_url}" if meta.entry_intent_url else ""}
authenticated_shell_ids: {json.dumps(meta.authenticated_shell_ids)}
```

RULES:
1. Honor `declared_login_pattern` as the user's stated general login direction, AND capture every extra detail observed in screen-to-screen `added_ids`/`removed_ids` and `elements` (such as mode toggles, extra prompts, or an additional 2FA step) (ignore noisy duplicate/loading frames like `busy`, Launcher, Recents, or Clipboard paste clicks).
   - Example: if Frame 0 has `login-phone-input` + `login-use-email-link` and Frame 1 switches to `login-email-input`, then Step 1 is clearly: Tap **Use Email** (`login-use-email-link`).
2. Keep steps concise (typically 2-5 numbered steps total).
3. Reference exact UI anchors in backticks (e.g., `` `login-use-email-link` ``, `` `login-email-input` ``, `` `login-send-code-btn` ``).
4. Use slot placeholders for credentials: `{{{{identity.email}}}}`, `{{{{identity.phone}}}}`, `{{{{identity.username}}}}`, `{{{{secret.password}}}}`. NEVER include real personal info or passwords.
5. For OTP steps, state the on-tablet helper app (e.g., `{meta.otp_helper_package or 'com.google.android.gm'}`), OTP input ID, and Verify button ID.
6. Output ONLY the raw `login.md` file starting with `---` and containing `# <App> — Login Playbook`, `## Logged-In Check`, and `## Steps`. Do NOT run any shell commands or write files.

WALKTHROUGH TRACE (JSON):
```json
{json.dumps(trace, indent=2)}
```
"""


def _deterministic_steps_from_trace(
    meta: LoginPlaybookMeta,
    trace: dict[str, Any],
    *,
    pattern: LoginPatternSpec | None = None,
) -> list[str]:
    """Smart offline Markdown step synthesizer when `agy` is unavailable or `--no-agent` is set."""
    if pattern is not None and not pattern.requires_login_steps:
        return []
    frames = trace.get("frames", [])
    steps: list[str] = []

    for i in range(len(frames) - 1):
        cur = frames[i]
        nxt = frames[i + 1]
        if cur.get("package") != meta.package_name or nxt.get("package") != meta.package_name:
            continue

        cur_els = cur.get("elements", [])
        nxt_added = set(nxt.get("added_ids", []))
        cur_ids = {e.get("id", "") for e in cur_els if e.get("id")}

        cur_edit_ids = {e.get("id", "").lower() for e in cur_els if e.get("editable") and e.get("id")}
        nxt_edit_ids = {e.get("id", "").lower() for e in nxt.get("elements", []) if e.get("editable") and e.get("id")}

        # 1. Detect mode toggle (e.g., phone input screen -> email input screen via login-use-email-link)
        if any("email" in eid for eid in nxt_edit_ids) and not any("email" in eid for eid in cur_edit_ids):
            toggle = next(
                (
                    e
                    for e in cur_els
                    if not e.get("editable")
                    and "email" in (e.get("id", "") + " " + e.get("desc", "") + " " + e.get("text", "")).lower()
                ),
                None,
            )
            if toggle:
                anchor = f" (`{toggle['id']}`)" if toggle.get("id") else ""
                lbl = toggle.get("desc") or toggle.get("text") or "Use Email"
                steps.append(f"If the phone login screen is shown, tap **{lbl}**{anchor}.")
                continue

        # 2. Detect email/phone/password fill + submit
        edits = [e for e in cur_els if e.get("editable")]
        filled_edits = [e for e in edits if e.get("text") in ("<FILLED>", "[PASSWORD]")]
        if filled_edits:
            parts: list[str] = []
            for ed in filled_edits:
                hay = (ed.get("id", "") + " " + ed.get("desc", "")).lower()
                if "code" in hay or "otp" in hay or "verif" in hay:
                    helper = meta.otp_helper_package or "com.google.android.gm"
                    sender = f" from **{meta.otp_sender_hint}**" if meta.otp_sender_hint else ""
                    submit = next(
                        (e for e in cur_els if e.get("clickable") and not e.get("editable") and any(w in (e.get("id", "") + " " + e.get("desc", "") + " " + e.get("text", "")).lower() for w in ("verify", "confirm", "submit", "continue"))),
                        None,
                    )
                    otp_anchor = f" (`{ed['id']}`)" if ed.get("id") else ""
                    sub_txt = (
                        f" and tap **{submit.get('desc') or submit.get('text') or 'Verify'}** (`{submit['id']}`)"
                        if submit and submit.get("id")
                        else ""
                    )
                    step_line = (
                        f"Fetch the one-time code{sender} via on-tablet `{helper}`, "
                        f"enter it into **{ed.get('desc') or 'OTP input'}**{otp_anchor}{sub_txt}."
                    )
                    if step_line not in steps:
                        steps.append(step_line)
                    parts = []
                    break
                if ed.get("text") == "[PASSWORD]" or "pass" in hay:
                    slot = "{{secret.password}}"
                elif "email" in hay:
                    slot = "{{identity.email}}"
                elif "phone" in hay or "mobile" in hay:
                    slot = "{{identity.phone}}"
                elif pattern is not None and pattern.primary_slot:
                    slot = "{{" + pattern.primary_slot + "}}"
                else:
                    slot = "{{identity.username}}"
                ed_anchor = f" (`{ed['id']}`)" if ed.get("id") else ""
                parts.append(f"enter `{slot}` into **{ed.get('desc') or ed.get('id') or 'input'}**{ed_anchor}")

            if parts:
                submit = next(
                    (
                        e
                        for e in cur_els
                        if e.get("clickable")
                        and not e.get("editable")
                        and any(
                            w in (e.get("id", "") + " " + e.get("desc", "") + " " + e.get("text", "")).lower()
                            for w in ("send", "sign in", "log in", "login", "continue", "next", "submit")
                        )
                    ),
                    None,
                )
                sub_clause = ""
                if submit:
                    sub_lbl = submit.get("desc") or submit.get("text") or "Continue"
                    sub_anchor = f" (`{submit['id']}`)" if submit.get("id") else ""
                    sub_clause = f", then tap **{sub_lbl}**{sub_anchor}"
                step_line = (", ".join(parts)).capitalize() + sub_clause + "."
                if step_line not in steps:
                    steps.append(step_line)

    if not steps and meta.otp_helper_package:
        steps.append(
            f"Sign in with `{{{{identity.email}}}}` and verify using on-tablet `{meta.otp_helper_package}`."
        )
    return steps


def synthesize_login_playbook(
    session: WalkthroughSession,
    *,
    slug: str,
    clarified: ClarifiedSlots,
    out_dir: Path,
    redactor: LocalPhiRedactor | None = None,
    pattern: LoginPatternSpec | None = None,
    use_agy: bool = True,
    model: str | None = None,
    bind_config_path: Path | None = None,
    on_progress: ProgressCallback | None = None,
) -> tuple[Path, str, str]:
    """Save fixtures + trace and synthesize human-editable `login.md`.

    Returns `(md_path, markdown_text, synthesizer_used)`.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    fixtures_dir = out_dir / "fixtures"
    fixtures_dir.mkdir(parents=True, exist_ok=True)

    for frame in session.frames:
        (fixtures_dir / f"login_frame_{frame.index:02d}.xml").write_text(
            frame.redacted_xml,
            encoding="utf-8",
        )

    trace = summarize_walkthrough_trace(session, redactor=redactor, pattern=pattern)
    (out_dir / "walkthrough_trace.json").write_text(
        json.dumps(trace, indent=2) + "\n",
        encoding="utf-8",
    )

    shell_locators = _extract_final_shell_locators(session)
    shell_ids = [loc.resource_id for loc in shell_locators if loc.resource_id]

    meta = LoginPlaybookMeta(
        schema_version="2.2",
        slug=slug,
        mcp_name=slug,
        app_label=session.app_label,
        package_name=session.package_name,
        login_pattern=(pattern.pattern_id if pattern else session.login_pattern),
        identity_name=clarified.identity_name,
        otp_channel_name=clarified.otp_channel_name,
        otp_helper_package=clarified.otp_helper_package or session.observed_otp_helper_package or (pattern.otp_helper_package if pattern else None),
        otp_sender_hint=clarified.otp_sender_hint,
        entry_intent_url=clarified.entry_intent_url,
        authenticated_shell_ids=shell_ids,
    )

    # Bind shared identity / on-tablet OTP channel in ~/.config/rocky/config.yaml
    if bind_config_path is not None:
        cfg = RockyUserConfig.load(bind_config_path)
        channel_name = clarified.otp_channel_name
        if meta.otp_helper_package and not channel_name:
            channel_name = f"tablet_{meta.otp_helper_package.rsplit('.', 1)[-1]}"
            if channel_name not in cfg.otp_channels:
                cfg.otp_channels[channel_name] = OtpChannelConfig(
                    type="tablet_app",
                    helper_package=meta.otp_helper_package,
                )
        apk_key = session.package_name or slug
        default_ident = next(iter(cfg.identities.keys()), "default")
        existing = cfg.apps.get(apk_key) or cfg.apps.get(slug)
        cfg.apps[apk_key] = AppBindingConfig(
            mcp_name=slug,
            package_name=session.package_name or None,
            identity=meta.identity_name or (existing.identity if existing else default_ident),
            username=clarified.app_username or (existing.username if existing else None),
            email=clarified.app_email or (existing.email if existing else None),
            password_ref=clarified.password_secret_ref or (existing.password_ref if existing else None),
            otp_channel=channel_name or (existing.otp_channel if existing else None),
            device=existing.device if existing else None,
        )
        cfg.save(bind_config_path)

    synthesizer_used = "deterministic"
    markdown_text: str | None = None

    if use_agy and (pattern is None or pattern.requires_login_steps) and find_agy_binary() is not None:
        if on_progress:
            on_progress("Synthesizing clean login.md playbook with Antigravity (`agy`)...")
        prompt = _build_synthesis_prompt(meta, trace)
        res = run_agy_prompt(prompt, model=model, timeout_s=120.0, on_progress=on_progress)
        if res.ok and res.text:
            candidate = _extract_markdown_from_agy(res.text)
            if candidate:
                tmp_path = out_dir / ".login.md.tmp"
                tmp_path.write_text(candidate, encoding="utf-8")
                try:
                    parse_login_playbook(tmp_path)
                    markdown_text = candidate
                    synthesizer_used = "antigravity"
                except Exception:
                    markdown_text = None
                finally:
                    tmp_path.unlink(missing_ok=True)

    if markdown_text is None:
        steps = _deterministic_steps_from_trace(meta, trace, pattern=pattern)
        shell_desc = (
            "Main navigation indicators are visible: " + ", ".join(f"`{sid}`" for sid in shell_ids)
            if shell_ids
            else f"`{meta.package_name}` main home screen is visible."
        )
        markdown_text = render_login_playbook(
            meta,
            logged_in_check=shell_desc,
            steps=steps,
            notes=[
                "Edit any step above in plain English, then run `uv run rocky replay-login <path>/login.md`.",
                "When Antigravity verifies your edits live, Rocky automatically locks a fast zero-token `login.lock.json`.",
            ],
        )

    md_path = out_dir / "login.md"
    md_path.write_text(markdown_text, encoding="utf-8")

    # Remove stale lockfile so next replay verifies the fresh playbook via Antigravity
    lock_path = out_dir / "login.lock.json"
    if lock_path.exists():
        lock_path.unlink()

    return md_path, markdown_text, synthesizer_used
