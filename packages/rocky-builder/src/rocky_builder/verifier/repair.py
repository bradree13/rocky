"""Bounded 3-Iteration Verification & Self-Repair Loop for generated Rocky Bridges."""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from rocky_core.antigravity import find_agy_binary, run_agy_prompt

from ..codegen.validator import StaticBridgeValidator, ValidationReport

ProgressCallback = Callable[[str], None]


@dataclass
class VerificationResult:
    ok: bool
    iterations_used: int
    validation: ValidationReport
    pytest_ok: bool
    pytest_output: str = ""
    repair_notes: list[str] = field(default_factory=list)


def run_bridge_pytest(bridge_dir: Path, *, timeout_s: float = 60.0) -> tuple[bool, str]:
    """Run pytest strictly on `<bridge_dir>/tests/` using the active Python environment."""
    tests_dir = bridge_dir / "tests"
    if not tests_dir.is_dir():
        return True, "No tests directory found."
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", str(tests_dir), "-v", "--tb=short"],
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    out = (proc.stdout + "\n" + proc.stderr).strip()
    return proc.returncode == 0, out


def _attempt_agy_repair(
    bridge_dir: Path,
    *,
    validation: ValidationReport,
    pytest_output: str,
    model: str | None = None,
    on_progress: ProgressCallback | None = None,
) -> tuple[bool, str]:
    """Ask Antigravity (`--effort low`) to repair specific failing bridge files."""
    if find_agy_binary() is None:
        return False, "Antigravity CLI (`agy`) unavailable for auto-repair."

    # Identify candidate files to share (keep prompt focused & fast)
    target_files = [
        bridge_dir / "bridge.py",
        bridge_dir / "selectors.py",
        bridge_dir / "flows" / "tier1_safe.py",
    ]
    files_blob = "\n\n".join(
        f"### FILE: {p.relative_to(bridge_dir)}\n```python\n{p.read_text(encoding='utf-8')}\n```"
        for p in target_files
        if p.is_file()
    )
    issues_txt = "\n".join(f"- [{i.code}] {i.file}:{i.line or '?'}: {i.message}" for i in validation.errors)

    prompt = f"""You are Rocky Bridge's Automated Static-Validation & Pytest Repair Agent.
Fix the exact failures below in the generated MCP bridge (`{bridge_dir.name}`).

STATIC VALIDATION ERRORS:
{issues_txt or '(none)'}

PYTEST OUTPUT:
```text
{pytest_output[-2500:]}
```

CURRENT SOURCE FILES:
{files_blob}

RULES:
- Zero bare `print()` calls (use logger).
- Zero hardcoded pixel coordinates (`tap_xy(int, int)`, `click(int, int)`, `swipe(int, int, int, int)`).
- Never expose forbidden tools; keep MCP tool schemas flat.
- Return ONLY the fixed file(s) using exact markers:
  ```python path=<relative_path>
  <full file contents>
  ```
  Do NOT run shell commands.
"""
    if on_progress:
        on_progress("Running bounded Antigravity self-repair on failing bridge files...")
    res = run_agy_prompt(prompt, model=model, effort="low", timeout_s=120.0, on_progress=on_progress)
    if not res.ok or not res.text:
        return False, f"Antigravity repair failed: {res.error or 'empty response'}"

    applied = 0
    for m in re.finditer(r"```python\s+path=([^\s`]+)\s*\n([\s\S]*?)```", res.text, re.IGNORECASE):
        rel_path = m.group(1).strip()
        code = m.group(2).strip() + "\n"
        # Safety: only allow writing inside bridge_dir!
        dst = (bridge_dir / rel_path).resolve()
        if not str(dst).startswith(str(bridge_dir.resolve())):
            continue
        if dst.suffix != ".py":
            continue
        dst.write_text(code, encoding="utf-8")
        applied += 1

    if applied == 0:
        return False, "Antigravity returned no valid `path=...` Python patches."
    return True, f"Applied {applied} repaired file(s)."


def run_bounded_repair(
    bridge_dir: Path,
    *,
    max_iterations: int = 3,
    allow_agy_repair: bool = True,
    model: str | None = None,
    on_progress: ProgressCallback | None = None,
) -> VerificationResult:
    """Validate + pytest a generated bridge, running at most `max_iterations` repair rounds."""
    validator = StaticBridgeValidator()
    notes: list[str] = []

    for iteration in range(1, max_iterations + 1):
        if on_progress:
            on_progress(f"[Verify {iteration}/{max_iterations}] Running StaticBridgeValidator & golden pytest...")
        val_report = validator.validate(bridge_dir)
        pytest_ok, pytest_out = run_bridge_pytest(bridge_dir)

        if val_report.ok and pytest_ok:
            return VerificationResult(
                ok=True,
                iterations_used=iteration,
                validation=val_report,
                pytest_ok=True,
                pytest_output=pytest_out,
                repair_notes=notes,
            )

        if not allow_agy_repair or iteration >= max_iterations:
            return VerificationResult(
                ok=False,
                iterations_used=iteration,
                validation=val_report,
                pytest_ok=pytest_ok,
                pytest_output=pytest_out,
                repair_notes=notes,
            )

        repaired, note = _attempt_agy_repair(
            bridge_dir,
            validation=val_report,
            pytest_output=pytest_out,
            model=model,
            on_progress=on_progress,
        )
        notes.append(f"Iteration {iteration}: {note}")
        if not repaired:
            return VerificationResult(
                ok=False,
                iterations_used=iteration,
                validation=val_report,
                pytest_ok=pytest_ok,
                pytest_output=pytest_out,
                repair_notes=notes,
            )

    # Unreachable defensive return
    final_val = validator.validate(bridge_dir)
    final_ok, final_out = run_bridge_pytest(bridge_dir)
    return VerificationResult(
        ok=final_val.ok and final_ok,
        iterations_used=max_iterations,
        validation=final_val,
        pytest_ok=final_ok,
        pytest_output=final_out,
        repair_notes=notes,
    )
