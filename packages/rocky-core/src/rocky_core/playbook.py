"""Markdown Login Playbook (`login.md`) & SHA-pinned Deterministic Lockfile (`login.lock.json`).

Option B Hybrid Architecture (v2.2):
- `login.md` is the human-readable, human-editable source of truth.
- `login.lock.json` is the verified, zero-token deterministic fast-path compiled from a
  passing Antigravity (`agy`) run via `rocky driver`, pinned to `sha256(login.md)`.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from .login_recipe import FieldFillSpec, FieldSlot, LoginRecipe, LoginStep, OtpKind
from .selectors import Locator


class LoginPlaybookMeta(BaseModel):
    """YAML frontmatter of a human-editable `login.md` playbook."""

    schema_version: str = "2.2"
    slug: str
    mcp_name: str | None = None
    app_label: str
    package_name: str
    login_pattern: str | None = None
    identity_name: str | None = None
    otp_channel_name: str | None = None
    otp_helper_package: str | None = None
    otp_sender_hint: str | None = None
    entry_intent_url: str | None = None
    authenticated_shell_ids: list[str] = Field(default_factory=list)


class LoginPlaybook(BaseModel):
    """Parsed representation of `login.md`."""

    meta: LoginPlaybookMeta
    body: str
    raw_markdown: str
    sha256: str


class LoginLockfile(BaseModel):
    """SHA-pinned deterministic fast-path recipe generated after a verified live run."""

    schema_version: str = "2.2"
    playbook_sha256: str
    verified_at: str
    verified_by: Literal["antigravity", "deterministic"] = "antigravity"
    recipe: LoginRecipe

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.model_dump(exclude_none=True), indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    @classmethod
    def load(cls, path: Path) -> LoginLockfile:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls.model_validate(raw)


class DriverTraceEvent(BaseModel):
    """Structured event logged by `rocky driver` during an Antigravity replay run."""

    ts: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    action: Literal[
        "launch",
        "tap",
        "fill_slot",
        "otp_verify",
        "verified_shell",
        "back",
        "wait",
    ]
    package_name: str = ""
    when_screen_has: list[Locator] = Field(default_factory=list)
    selector_chain: list[Locator] = Field(default_factory=list)
    submit_selector_chain: list[Locator] = Field(default_factory=list)
    slot: FieldSlot | None = None
    is_password: bool = False
    otp_kind: OtpKind = "none"
    otp_helper_package: str | None = None
    otp_sender_hint: str | None = None
    url: str | None = None
    authenticated_shell: list[Locator] = Field(default_factory=list)
    note: str = ""


def compute_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def playbook_sha256(md_path: Path) -> str:
    return compute_sha256(md_path.read_text(encoding="utf-8"))


def render_login_playbook(
    meta: LoginPlaybookMeta,
    *,
    logged_in_check: str,
    steps: list[str],
    notes: list[str] | None = None,
) -> str:
    """Render a clean, human-editable `login.md` with YAML frontmatter."""
    fm_data = meta.model_dump(exclude_none=True)
    # Omit empty lists from frontmatter to keep it tidy
    if not fm_data.get("authenticated_shell_ids"):
        fm_data.pop("authenticated_shell_ids", None)
    frontmatter = yaml.safe_dump(fm_data, sort_keys=False, allow_unicode=False).strip()

    lines: list[str] = [
        "---",
        frontmatter,
        "---",
        "",
        f"# {meta.app_label} — Login Playbook",
        "",
        "## Logged-In Check",
        f"- {logged_in_check}",
        "",
        "## Steps",
    ]
    if steps:
        for i, step in enumerate(steps, start=1):
            cleaned = step.strip().lstrip("0123456789.").strip()
            lines.append(f"{i}. {cleaned}")
    else:
        lines.append("1. App is already authenticated; verify the main screen loads.")

    if notes:
        lines.extend(["", "## Notes"])
        for n in notes:
            lines.append(f"- {n.strip()}")

    lines.append("")
    return "\n".join(lines)


def parse_login_playbook(md_path: Path) -> LoginPlaybook:
    """Parse `login.md` YAML frontmatter + Markdown body."""
    raw = md_path.read_text(encoding="utf-8")
    digest = compute_sha256(raw)

    if not raw.startswith("---"):
        raise ValueError(f"{md_path} is missing YAML frontmatter (`--- ... ---`).")

    parts = raw.split("---", 2)
    if len(parts) < 3:
        raise ValueError(f"{md_path} has malformed YAML frontmatter.")

    fm_raw = yaml.safe_load(parts[1])
    if not isinstance(fm_raw, dict):
        raise ValueError(f"{md_path} frontmatter must be a YAML mapping.")

    meta = LoginPlaybookMeta.model_validate(fm_raw)
    body = parts[2].strip()
    return LoginPlaybook(meta=meta, body=body, raw_markdown=raw, sha256=digest)


def resolve_playbook_paths(target: Path) -> tuple[Path | None, Path | None, Path | None]:
    """Resolve `(md_path, lock_path, legacy_yaml_path)` from a file or directory."""
    if target.is_dir():
        md = target / "login.md"
        lock = target / "login.lock.json"
        legacy = target / "login_recipe.yaml"
        return (
            md if md.exists() else None,
            lock if lock.exists() else (target / "login.lock.json" if md.exists() else None),
            legacy if legacy.exists() else None,
        )

    suffix = target.suffix.lower()
    if suffix == ".md":
        lock = target.with_name("login.lock.json")
        return target, lock, None
    if suffix == ".json":
        md = target.with_name("login.md")
        return (md if md.exists() else None), target, None
    if suffix in (".yaml", ".yml"):
        md = target.with_name("login.md")
        lock = target.with_name("login.lock.json")
        return (md if md.exists() else None), (lock if lock.exists() else None), target

    raise ValueError(f"Unsupported login playbook/recipe path: {target}")


def is_lockfile_fresh(md_path: Path, lock_path: Path) -> tuple[bool, LoginLockfile | None, str]:
    """Check whether `login.lock.json` exists and matches `sha256(login.md)`."""
    if not lock_path.exists():
        return False, None, "No login.lock.json found (first run)."
    try:
        lock = LoginLockfile.load(lock_path)
    except Exception as exc:
        return False, None, f"login.lock.json is unreadable: {exc}"
    current_sha = playbook_sha256(md_path)
    if lock.playbook_sha256 != current_sha:
        return False, lock, "login.md was edited since last lockfile verification."
    return True, lock, "login.lock.json matches login.md."


def load_driver_trace(trace_path: Path) -> list[DriverTraceEvent]:
    """Read JSONL trace emitted by `rocky driver`."""
    if not trace_path.exists():
        return []
    events: list[DriverTraceEvent] = []
    for line in trace_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        events.append(DriverTraceEvent.model_validate(json.loads(line)))
    return events


def append_driver_trace(trace_path: Path | None, event: DriverTraceEvent) -> None:
    if trace_path is None:
        return
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    with trace_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event.model_dump(exclude_none=True)) + "\n")


def _same_screen_fingerprint(a: list[Locator], b: list[Locator]) -> bool:
    if not a or not b:
        return False
    a_ids = {loc.resource_id for loc in a if loc.resource_id}
    b_ids = {loc.resource_id for loc in b if loc.resource_id}
    if a_ids and b_ids:
        return bool(a_ids & b_ids) and (len(a_ids ^ b_ids) <= 1)
    return a == b


def build_recipe_from_driver_trace(
    events: list[DriverTraceEvent],
    playbook: LoginPlaybook,
) -> LoginRecipe:
    """Compile verified `rocky driver` actions into a clean, zero-noise `LoginRecipe`."""
    meta = playbook.meta
    steps: list[LoginStep] = []
    pending_fields: list[FieldFillSpec] = []
    pending_when: list[Locator] = []
    shell_locators: list[Locator] = []

    def _flush_pending(
        submit_chain: list[Locator] | None = None,
        note: str = "",
    ) -> None:
        nonlocal pending_fields, pending_when
        if not pending_fields:
            return
        steps.append(
            LoginStep(
                step=len(steps) + 1,
                when_screen_has=pending_when,
                action="fill_and_submit",
                fields=pending_fields,
                submit_selector_chain=submit_chain or [],
                note=note or "Fill credentials and submit",
            )
        )
        pending_fields = []
        pending_when = []

    for ev in events:
        if ev.action == "verified_shell":
            if ev.authenticated_shell:
                shell_locators = ev.authenticated_shell
            continue

        if ev.action in ("back", "wait"):
            continue

        if ev.action == "launch":
            if ev.url:
                _flush_pending()
                steps.append(
                    LoginStep(
                        step=len(steps) + 1,
                        when_screen_has=ev.when_screen_has,
                        action="open_url",
                        url=ev.url,
                        note=ev.note or f"Open {ev.url}",
                    )
                )
            continue

        if ev.action == "fill_slot" and ev.slot:
            # If filling another field on a different screen, flush previous screen's fills
            if pending_fields and pending_when and not _same_screen_fingerprint(pending_when, ev.when_screen_has):
                _flush_pending()
            if not pending_when:
                pending_when = ev.when_screen_has
            # Replace if Antigravity re-filled the same slot on the same screen
            pending_fields = [f for f in pending_fields if f.slot != ev.slot]
            pending_fields.append(
                FieldFillSpec(
                    slot=ev.slot,
                    selector_chain=ev.selector_chain,
                    is_password=ev.is_password or ev.slot == "secret.password",
                )
            )
            continue

        if ev.action == "tap":
            if pending_fields and (
                not ev.when_screen_has
                or _same_screen_fingerprint(pending_when, ev.when_screen_has)
            ):
                _flush_pending(submit_chain=ev.selector_chain, note=ev.note or "Fill and submit")
            else:
                _flush_pending()
                steps.append(
                    LoginStep(
                        step=len(steps) + 1,
                        when_screen_has=ev.when_screen_has,
                        action="tap",
                        selector_chain=ev.selector_chain,
                        note=ev.note or "Tap element",
                    )
                )
            continue

        if ev.action == "otp_verify":
            _flush_pending()
            steps.append(
                LoginStep(
                    step=len(steps) + 1,
                    when_screen_has=ev.when_screen_has,
                    action="otp_verify",
                    selector_chain=ev.selector_chain,
                    submit_selector_chain=ev.submit_selector_chain,
                    otp_kind=ev.otp_kind if ev.otp_kind != "none" else "tablet_app",
                    otp_helper_package=ev.otp_helper_package or meta.otp_helper_package,
                    otp_sender_hint=ev.otp_sender_hint or meta.otp_sender_hint,
                    note=ev.note or "On-tablet OTP verification",
                )
            )
            continue

    _flush_pending()

    # Fallback authenticated shell from playbook frontmatter if verify-logged-in didn't log one
    if not shell_locators and meta.authenticated_shell_ids:
        shell_locators = [Locator(resource_id=rid) for rid in meta.authenticated_shell_ids]

    return LoginRecipe(
        schema_version="2.2",
        slug=meta.slug,
        app_label=meta.app_label,
        package_name=meta.package_name,
        entry_intent_url=meta.entry_intent_url,
        identity_name=meta.identity_name,
        otp_channel_name=meta.otp_channel_name,
        otp_helper_package=meta.otp_helper_package,
        authenticated_shell=shell_locators,
        steps=steps,
    )


def create_lockfile_from_trace(
    md_path: Path,
    trace_path: Path,
    *,
    verified_by: Literal["antigravity", "deterministic"] = "antigravity",
) -> LoginLockfile:
    """Compile and persist `login.lock.json` next to `login.md`."""
    playbook = parse_login_playbook(md_path)
    events = load_driver_trace(trace_path)
    recipe = build_recipe_from_driver_trace(events, playbook)
    lock = LoginLockfile(
        schema_version="2.2",
        playbook_sha256=playbook.sha256,
        verified_at=datetime.now(timezone.utc).isoformat(),
        verified_by=verified_by,
        recipe=recipe,
    )
    lock.save(md_path.with_name("login.lock.json"))
    return lock
