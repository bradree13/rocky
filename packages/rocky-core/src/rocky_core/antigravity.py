"""Antigravity (`agy`) integration & Option B Hybrid Playbook Replay Engine.

Option B Architecture:
1. `login.md` is the human-editable source of truth.
2. `replay_playbook_hybrid(..., mode="auto")` checks `login.lock.json`:
   - Fresh lockfile (`playbook_sha256 == sha256(login.md)`): runs Fast-Path deterministic
     `LoginPlayer` (2-4s, 0 LLM tokens, 100% local on mini PC).
   - Missing lockfile, edited `login.md`, or Fast-Path UI drift: invokes Antigravity (`agy`)
     to read `login.md` and drive the tablet directly via secret-safe `rocky driver ...`
     commands, then locks the newly verified trace into `login.lock.json`.
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

from .device import AndroidDevice
from .login_player import LoginPlayer
from .login_recipe import LoginRecipe
from .playbook import (
    LoginLockfile,
    LoginPlaybook,
    create_lockfile_from_trace,
    is_lockfile_fresh,
    load_driver_trace,
    parse_login_playbook,
    resolve_playbook_paths,
)
from .selectors import Locator, SelectorChain

ProgressCallback = Callable[[str], None]


@dataclass
class AgyRunResult:
    ok: bool
    text: str
    error: str | None = None
    elapsed_s: float = 0.0


@dataclass
class HybridReplayResult:
    ok: bool
    mode_used: Literal["fast_path", "antigravity", "legacy_yaml"]
    message: str
    lockfile_updated: bool = False
    lockfile_path: Path | None = None
    steps_executed: int = 0
    healed_from_error: str | None = None


def find_agy_binary() -> Path | None:
    """Locate the Antigravity CLI (`agy`) using the same search order as Gotabot."""
    found = shutil.which("agy")
    if found:
        return Path(found)
    home = Path.home()
    candidates = [
        home / ".local" / "bin" / "agy",
        home / ".gemini" / "antigravity-cli" / "bin" / "agy",
        home / "bin" / "agy",
        Path("/usr/local/bin/agy"),
        Path("/opt/homebrew/bin/agy"),
    ]
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    return None



@dataclass
class AgyAuthStatus:
    ok: bool
    detail: str
    fix_hint: str | None = None


def check_agy_auth(timeout_s: float = 8.0) -> AgyAuthStatus:
    """Fast preflight check via `agy login --status` (catches locked macOS Keychain exit 36)."""
    agy_bin = find_agy_binary()
    if agy_bin is None:
        return AgyAuthStatus(
            ok=False,
            detail="Antigravity CLI (`agy`) not found.",
            fix_hint="Install `agy` or ensure ~/.local/bin is on PATH.",
        )
    try:
        proc = subprocess.run(
            [str(agy_bin), "login", "--status"],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return AgyAuthStatus(
            ok=False,
            detail="Timed out checking `agy login --status`.",
            fix_hint="Run `agy login --status` in your terminal to verify Antigravity CLI health.",
        )
    out = (proc.stdout + "\n" + proc.stderr).strip()
    if proc.returncode == 0:
        return AgyAuthStatus(ok=True, detail=out or "Signed in.")
    fix = (
        "If you are in an SSH or remote terminal on macOS, unlock your login keychain first:\n"
        "  security unlock-keychain ~/Library/Keychains/login.keychain-db\n"
        "Then verify with `agy login --status` (or sign in with `agy login`)."
    )
    return AgyAuthStatus(ok=False, detail=out or f"agy login --status exited {proc.returncode}", fix_hint=fix)


def _default_rocky_driver_cmd() -> str:
    """Return a shell-safe command prefix that invokes `rocky driver` reliably from any cwd."""
    py = shlex.quote(sys.executable)
    return f"{py} -m rocky_builder.cli driver"


def run_agy_prompt(
    prompt: str,
    *,
    model: str | None = None,
    effort: str | None = "low",
    timeout_s: float = 240.0,
    on_progress: ProgressCallback | None = None,
    cwd: Path | None = None,
) -> AgyRunResult:
    """Execute a non-interactive Antigravity (`agy -p`) turn with streaming progress."""
    agy_bin = find_agy_binary()
    if agy_bin is None:
        return AgyRunResult(
            ok=False,
            text="",
            error="Antigravity CLI (`agy`) not found on PATH or ~/.local/bin/agy.",
        )

    auth = check_agy_auth()
    if not auth.ok:
        msg = f"Antigravity CLI is not authenticated in this shell ({auth.detail})."
        if auth.fix_hint:
            msg += f"\n{auth.fix_hint}"
        return AgyRunResult(ok=False, text="", error=msg)

    cmd = [
        str(agy_bin),
        "-p",
        prompt,
        "--dangerously-skip-permissions",
        "--disable-slash-commands",
        "--output-format",
        "stream-json",
    ]
    if effort:
        cmd.extend(["--effort", effort])
    if model and model != "inherit":
        cmd.extend(["--model", model])

    env = dict(os.environ)
    for k in ("SSH_CLIENT", "SSH_CONNECTION", "SSH_TTY"):
        env.pop(k, None)

    started = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        cwd=str(cwd) if cwd else None,
        env=env,
    )

    stderr_chunks: list[str] = []

    def _drain_stderr() -> None:
        assert proc.stderr is not None
        collected = 0
        for line in proc.stderr:
            if collected < 64 * 1024:
                stderr_chunks.append(line)
                collected += len(line)

    stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
    stderr_thread.start()

    final_text = ""
    streamed_chunks: list[str] = []
    stream_error: str | None = None

    assert proc.stdout is not None
    try:
        while True:
            if time.monotonic() - started > timeout_s:
                proc.kill()
                return AgyRunResult(
                    ok=False,
                    text=final_text or "".join(streamed_chunks),
                    error=f"Antigravity timed out after {int(timeout_s)}s.",
                    elapsed_s=time.monotonic() - started,
                )
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    break
                time.sleep(0.05)
                continue
            raw = line.strip()
            if not raw:
                continue
            try:
                ev = json.loads(raw)
            except json.JSONDecodeError:
                streamed_chunks.append(raw + "\n")
                continue

            etype = ev.get("event") or ev.get("type") or ""
            if etype in ("tool_use", "tool_call"):
                tool_name = ev.get("name") or ev.get("tool") or "tool"
                if on_progress:
                    on_progress(f"[agy] calling {tool_name}...")
            elif etype in ("assistant", "message", "delta", "content_block_delta"):
                txt = ev.get("text") or ev.get("delta") or ev.get("content") or ""
                if isinstance(txt, str) and txt:
                    streamed_chunks.append(txt)
            elif etype == "result":
                res_obj = ev.get("result")
                if isinstance(res_obj, str):
                    final_text = res_obj
                elif isinstance(res_obj, dict):
                    final_text = str(res_obj.get("text") or res_obj.get("response") or "")
                elif isinstance(ev.get("text"), str):
                    final_text = ev["text"]
                if ev.get("is_error") or ev.get("error"):
                    stream_error = str(ev.get("error") or final_text or "Antigravity returned error")
            elif etype == "error":
                stream_error = str(ev.get("error") or ev.get("message") or raw)
    finally:
        proc.wait(timeout=10)
        stderr_thread.join(timeout=2)

    elapsed = time.monotonic() - started
    output_text = (final_text or "".join(streamed_chunks)).strip()
    if proc.returncode != 0 or stream_error:
        err_detail = stream_error or "".join(stderr_chunks).strip() or f"agy exited with {proc.returncode}"
        return AgyRunResult(ok=False, text=output_text, error=err_detail, elapsed_s=elapsed)

    return AgyRunResult(ok=True, text=output_text, elapsed_s=elapsed)


def build_agentic_replay_prompt(
    playbook: LoginPlaybook,
    *,
    md_path: Path,
    target_serial: str,
    trace_log_path: Path,
    driver_cmd: str,
    no_auto_otp: bool = False,
    login_started_epoch: float | None = None,
) -> str:
    """Build the disciplined Antigravity prompt to execute `login.md` via `rocky driver`."""
    meta = playbook.meta
    common_flags = f"--target {shlex.quote(target_serial)} --trace-log {shlex.quote(str(trace_log_path))}"
    shell_hint = (
        " ".join(f"--expect-id {shlex.quote(eid)}" for eid in meta.authenticated_shell_ids)
        if meta.authenticated_shell_ids
        else ""
    )
    otp_guidance = (
        "Auto-OTP is disabled; if an OTP screen appears, report STOP_MANUAL_OTP."
        if no_auto_otp
        else (
            f"When an OTP/verification code screen appears, call:\n"
            f"  {driver_cmd} fetch-otp {common_flags} "
            f"{f'--since-epoch {int(login_started_epoch)} ' if login_started_epoch is not None else ''}"
            f"--helper {shlex.quote(meta.otp_helper_package or 'com.google.android.gm')} "
            f"--target-pkg {shlex.quote(meta.package_name)} "
            f"{'--sender ' + shlex.quote(meta.otp_sender_hint) + ' ' if meta.otp_sender_hint else ''}"
            f"--id <otp_input_id> --submit-id <verify_btn_id>\n"
            "  (Do NOT manually open Gmail or Recents yourself; `fetch-otp` handles Notification Shade -> Helper App -> Return automatically!)"
        )
    )

    return f"""You are Rocky Bridge's Live Android Playbook Executor.
Your mission: execute the Login Playbook below on the connected Android tablet (`{target_serial}`) using ONLY the secret-safe `rocky driver` shell commands, verify the app is signed in, and stop.

PLAYBOOK FILE: {md_path}
```markdown
{playbook.raw_markdown.strip()}
```

AVAILABLE DRIVER COMMANDS (EVERY action below already returns the updated post-action `screen` JSON — DO NOT waste turns calling `inspect` separately after an action!):
1. Launch app (returns current screen automatically):
   `{driver_cmd} launch {common_flags} --pkg {shlex.quote(meta.package_name)}{' --url ' + shlex.quote(meta.entry_intent_url) if meta.entry_intent_url else ''}`
2. FAST COMPOUND FORM FILL (PREFER THIS for username/email + password + submit on the same screen — completes all 3 in ONE call!):
   `{driver_cmd} fill-form {common_flags} --pkg {shlex.quote(meta.package_name)} --slug {shlex.quote(meta.slug)} {'--identity ' + shlex.quote(meta.identity_name) + ' ' if meta.identity_name else ''}--user-slot <identity.email|identity.username|identity.phone> [--user-id <id>] [--fill-password] [--password-id <id>] [--submit-id <id> | --submit-text "<text>"]`
3. Tap a single element (prefer `--id`, then `--desc`, then `--text`; returns updated screen):
   `{driver_cmd} tap {common_flags} --id <resource_id>` (or `--desc "<desc>"` / `--text "<text>"`)
4. Fill a single slot (use when only one input is visible; returns updated screen):
   `{driver_cmd} fill-slot {common_flags} --pkg {shlex.quote(meta.package_name)} --slug {shlex.quote(meta.slug)} --slot <identity.email|identity.phone|identity.username|secret.password> {'--identity ' + shlex.quote(meta.identity_name) + ' ' if meta.identity_name else ''}--id <input_id>`
5. Fetch & submit on-tablet OTP:
   {otp_guidance}
6. Press Back / Wait (both return updated screen):
   `{driver_cmd} back {common_flags}` | `{driver_cmd} wait {common_flags} --seconds 2`
7. Inspect screen (ONLY needed if you haven't received a `screen` snapshot yet):
   `{driver_cmd} inspect {common_flags}`
8. REQUIRED FINAL STEP — confirm logged-in shell before finishing:
   `{driver_cmd} verify-logged-in {common_flags} --pkg {shlex.quote(meta.package_name)} {shell_hint}`

STRICT SPEED & SAFETY RULES:
- Minimize turns! Start with `launch` (which returns `screen`). Use `fill-form` whenever email/username + password + Submit appear together.
- If the Logged-In Check indicators are ALREADY visible in `screen`, run `verify-logged-in` immediately.
- NEVER attempt to bypass CAPTCHAs, biometric prompts, or OS security dialogs; if encountered, stop and report `BLOCKED_HITL: <reason>`.
- NEVER read `~/.config/rocky/` or print raw secrets/passwords.
- Once `verify-logged-in` returns `"ok": true`, respond immediately with ONE line: `LOGIN_VERIFIED: <brief summary>`.
"""


def run_playbook_with_agy(
    md_path: Path,
    *,
    target_serial: str,
    model: str | None = None,
    no_auto_otp: bool = False,
    on_progress: ProgressCallback | None = None,
    driver_cmd: str | None = None,
    timeout_s: float = 240.0,
) -> HybridReplayResult:
    """Have Antigravity execute `login.md` live via `rocky driver` and lock `login.lock.json`."""
    playbook = parse_login_playbook(md_path)
    lock_path = md_path.with_name("login.lock.json")

    # Record exact tablet clock BEFORE login starts so OTP fetch rejects all prior emails/texts
    try:
        login_started_epoch = AndroidDevice(
            package_name=playbook.meta.package_name, serial=target_serial
        ).tablet_epoch_seconds()
    except Exception:
        login_started_epoch = time.time()

    with tempfile.TemporaryDirectory(prefix="rocky-agy-trace-") as tmpdir:
        trace_path = Path(tmpdir) / "driver_trace.jsonl"
        prompt = build_agentic_replay_prompt(
            playbook,
            md_path=md_path,
            target_serial=target_serial,
            trace_log_path=trace_path,
            driver_cmd=driver_cmd or _default_rocky_driver_cmd(),
            no_auto_otp=no_auto_otp,
            login_started_epoch=login_started_epoch,
        )

        if on_progress:
            on_progress(f"Launching Antigravity (`agy`) to execute {md_path.name} on {target_serial}...")

        res = run_agy_prompt(
            prompt,
            model=model,
            timeout_s=timeout_s,
            on_progress=on_progress,
            cwd=md_path.parent,
        )

        events = load_driver_trace(trace_path)
        has_verified_shell = any(e.action == "verified_shell" for e in events)

        # Fallback live shell verification in case Antigravity succeeded but forgot the final verify command
        if not has_verified_shell and res.ok and playbook.meta.authenticated_shell_ids:
            try:
                dev = AndroidDevice(package_name=playbook.meta.package_name, serial=target_serial)
                nodes = dev.dump_nodes()
                matched = [
                    Locator(resource_id=eid)
                    for eid in playbook.meta.authenticated_shell_ids
                    if SelectorChain(name="shell", candidates=[Locator(resource_id=eid)]).resolve(
                        nodes, package=playbook.meta.package_name
                    )
                    is not None
                ]
                if matched:
                    has_verified_shell = True
            except Exception:
                pass

        if not res.ok and not has_verified_shell:
            return HybridReplayResult(
                ok=False,
                mode_used="antigravity",
                message=f"Antigravity replay failed: {res.error or res.text}",
                steps_executed=len(events),
            )

        if not has_verified_shell:
            return HybridReplayResult(
                ok=False,
                mode_used="antigravity",
                message=(
                    "Antigravity finished without confirming logged-in shell (`verify-logged-in`). "
                    f"Agent summary: {res.text[:1200]}"
                ),
                steps_executed=len(events),
            )

        # Compile & lock the deterministic fast-path from verified driver events!
        lockfile = create_lockfile_from_trace(md_path, trace_path, verified_by="antigravity")
        if on_progress:
            on_progress(
                f"Locked deterministic fast-path -> {lock_path.name} "
                f"({len(lockfile.recipe.steps)} step(s), sha={lockfile.playbook_sha256[:10]})."
            )

        return HybridReplayResult(
            ok=True,
            mode_used="antigravity",
            message=(
                f"Antigravity verified login for {playbook.meta.app_label} in {res.elapsed_s:.1f}s "
                f"and locked {len(lockfile.recipe.steps)} deterministic step(s) to {lock_path.name}."
            ),
            lockfile_updated=True,
            lockfile_path=lock_path,
            steps_executed=len(lockfile.recipe.steps),
        )


def replay_playbook_hybrid(
    target_path: Path,
    *,
    target_serial: str,
    mode: Literal["auto", "agent", "fast"] = "auto",
    no_auto_otp: bool = False,
    model: str | None = None,
    on_progress: ProgressCallback | None = None,
) -> HybridReplayResult:
    """Option B Hybrid Replay Engine: Fast-Path Lockfile -> Antigravity Auto-Heal & Re-Lock."""
    md_path, lock_path, legacy_yaml = resolve_playbook_paths(target_path)

    # Legacy login_recipe.yaml fallback (when no login.md exists alongside it)
    if md_path is None and legacy_yaml is not None:
        recipe = LoginRecipe.load(legacy_yaml)
        dev = AndroidDevice(package_name=recipe.package_name, serial=target_serial)
        player = LoginPlayer(dev, recipe, on_progress=on_progress)
        res = asyncio.run(player.replay(auto_fetch_otp=not no_auto_otp))
        ok = res.status in {"logged_in", "already_logged_in"}
        return HybridReplayResult(
            ok=ok,
            mode_used="legacy_yaml",
            message=res.message,
            steps_executed=len(recipe.steps),
        )

    if md_path is None or not md_path.exists():
        # Lockfile-only fast path (e.g. mini-PC deployment with just login.lock.json)
        if lock_path and lock_path.exists():
            lock = LoginLockfile.load(lock_path)
            dev = AndroidDevice(package_name=lock.recipe.package_name, serial=target_serial)
            player = LoginPlayer(dev, lock.recipe, on_progress=on_progress)
            res = asyncio.run(player.replay(auto_fetch_otp=not no_auto_otp))
            ok = res.status in {"logged_in", "already_logged_in"}
            return HybridReplayResult(
                ok=ok,
                mode_used="fast_path",
                message=res.message,
                lockfile_path=lock_path,
                steps_executed=len(lock.recipe.steps),
            )
        return HybridReplayResult(
            ok=False,
            mode_used="fast_path",
            message=f"No login.md or login.lock.json found at {target_path}.",
        )

    assert lock_path is not None

    # Forced Agentic Mode (`--agent` / `--heal`)
    if mode == "agent":
        return run_playbook_with_agy(
            md_path,
            target_serial=target_serial,
            model=model,
            no_auto_otp=no_auto_otp,
            on_progress=on_progress,
        )

    # Check lockfile freshness against sha256(login.md)
    fresh, lock, reason = is_lockfile_fresh(md_path, lock_path)

    if fresh and lock is not None:
        if on_progress:
            on_progress(
                f"Fast-Path: {lock_path.name} matches {md_path.name} "
                f"(sha={lock.playbook_sha256[:10]}) — running deterministic replay (0 LLM tokens)..."
            )
        dev = AndroidDevice(package_name=lock.recipe.package_name, serial=target_serial)
        player = LoginPlayer(dev, lock.recipe, on_progress=on_progress)
        fast_res = asyncio.run(player.replay(auto_fetch_otp=not no_auto_otp))
        if fast_res.status in {"logged_in", "already_logged_in"}:
            return HybridReplayResult(
                ok=True,
                mode_used="fast_path",
                message=fast_res.message,
                lockfile_path=lock_path,
                steps_executed=len(lock.recipe.steps),
            )
        if mode == "fast":
            return HybridReplayResult(
                ok=False,
                mode_used="fast_path",
                message=f"Fast-path deterministic replay failed: {fast_res.message}",
                lockfile_path=lock_path,
                steps_executed=len(lock.recipe.steps),
            )
        # Auto-heal via Antigravity!
        if on_progress:
            on_progress(
                f"Fast-Path failed ({fast_res.message}) — escalating to Antigravity self-heal using {md_path.name}..."
            )
        healed = run_playbook_with_agy(
            md_path,
            target_serial=target_serial,
            model=model,
            no_auto_otp=no_auto_otp,
            on_progress=on_progress,
        )
        healed.healed_from_error = fast_res.message
        return healed

    # Lockfile missing or stale (`login.md` edited)
    if mode == "fast":
        return HybridReplayResult(
            ok=False,
            mode_used="fast_path",
            message=f"Fast-path unavailable ({reason}). Run without --fast-only to verify & lock via Antigravity.",
        )

    if on_progress:
        on_progress(f"{reason} Running Antigravity direct replay on {md_path.name} to verify & lock...")
    return run_playbook_with_agy(
        md_path,
        target_serial=target_serial,
        model=model,
        no_auto_otp=no_auto_otp,
        on_progress=on_progress,
    )
