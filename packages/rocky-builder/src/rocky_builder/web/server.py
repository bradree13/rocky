"""Rocky Studio Starlette ASGI backend (`uv run rocky web`).

Provides:
- Registered Rocky MCP Server catalog with live tool introspection (schemas, tiers, policies)
- Application onboarding wizard + 5-phase visual pipeline (`doctor` -> `login` -> `explore` -> `review` -> `build`)
- Safe artifact viewer & Markdown editor (`.md` files inside `.rocky-work/` and `library/`)
- PTY-backed live phase runner with Server-Sent Events (SSE) log streaming & interactive stdin input
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import pty
import re
import secrets
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import threading

from rocky_core.adb_doctor import run_adb_doctor
from rocky_core.device import AndroidDevice
from rocky_core.pool import list_connected_devices
from rocky_core.secrets import SecretStore
from rocky_core.library_loader import (
    LibraryIndex,
    find_repo_library_dir,
    list_library_bridges,
    load_bridge_module,
)
from rocky_core.policies import DEFAULT_POLICIES_PATH, RockyPoliciesConfig, Tier2FeaturePolicy
from rocky_core.profiles import AppBindingConfig, DEFAULT_CONFIG_PATH, DeviceConfig, RockyUserConfig
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from ..discovery.models import ApprovedFeature, DiscoveryGuidance, FeatureCatalog, FeaturePlan
from ..recorder.patterns import LOGIN_PATTERNS, get_login_pattern
from ..recorder.playbook_synthesizer import synthesize_login_playbook
from ..recorder.recipe_compiler import ClarifiedSlots
from ..recorder.walkthrough import PassiveWalkthroughRecorder
from ..redactor import LocalPhiRedactor

ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
STATIC_DIR = Path(__file__).resolve().parent / "static"

CORE_TOOLS = frozenset({"get_device_status", "inspect_current_screen", "login"})
APPROVAL_GATE_TOOLS = frozenset(
    {"approve_pending_action", "cancel_pending_action", "list_pending_approvals"}
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text)


def _safe_slug(value: str) -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", value.strip().lower()).strip("-")
    return s or "app"


def _find_repo_root(start: Path | None = None) -> Path:
    lib_dir = find_repo_library_dir(start)
    return lib_dir.parent.resolve()


@dataclass
class RunRecord:
    run_id: str
    apk_package: str
    phase: str
    command: list[str]
    status: str = "running"  # "running" | "succeeded" | "failed" | "cancelled"
    exit_code: int | None = None
    started_at: str = field(default_factory=_utc_now)
    finished_at: str | None = None
    chunks: list[str] = field(default_factory=list)
    _master_fd: int | None = None
    _proc: subprocess.Popen[bytes] | None = None
    _subscribers: list[asyncio.Queue[dict[str, Any]]] = field(default_factory=list)

    def to_summary(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "apk_package": self.apk_package,
            "phase": self.phase,
            "command": " ".join(self.command),
            "status": self.status,
            "exit_code": self.exit_code,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "output_len": sum(len(c) for c in self.chunks),
        }

    def to_detail(self) -> dict[str, Any]:
        d = self.to_summary()
        d["output"] = "".join(self.chunks)
        return d

    def publish(self, event: dict[str, Any]) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass


class PhaseRunManager:
    """Manages live PTY-backed Rocky CLI executions with SSE streaming & interactive stdin."""

    def __init__(self, *, repo_root: Path) -> None:
        self.repo_root = repo_root
        self.runs: dict[str, RunRecord] = {}
        self.order: list[str] = []

    def _rocky_base_cmd(self) -> list[str]:
        uv_bin = shutil.which("uv")
        if uv_bin:
            return [uv_bin, "--directory", str(self.repo_root), "run", "rocky"]
        return [sys.executable, "-m", "rocky_builder.cli"]

    async def start_run(
        self,
        *,
        apk_package: str,
        phase: str,
        args: list[str],
    ) -> RunRecord:
        run_id = f"run_{secrets.token_hex(5)}"
        cmd = [*self._rocky_base_cmd(), *args]
        rec = RunRecord(run_id=run_id, apk_package=apk_package, phase=phase, command=cmd)
        self.runs[run_id] = rec
        self.order.append(run_id)
        if len(self.order) > 40:
            oldest = self.order.pop(0)
            old_rec = self.runs.get(oldest)
            if old_rec and old_rec.status != "running":
                self.runs.pop(oldest, None)

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["TERM"] = "dumb"
        env["NO_COLOR"] = "1"
        env["COLUMNS"] = "120"

        master_fd, slave_fd = pty.openpty()
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(self.repo_root),
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                env=env,
                close_fds=True,
                start_new_session=True,
            )
        finally:
            os.close(slave_fd)

        # Make master_fd non-blocking for async reading
        flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
        fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)
        rec._master_fd = master_fd
        rec._proc = proc

        asyncio.create_task(self._pump_pty(rec))
        return rec

    async def _pump_pty(self, rec: RunRecord) -> None:
        fd = rec._master_fd
        proc = rec._proc
        if fd is None or proc is None:
            return
        try:
            while True:
                got_data = False
                try:
                    raw = os.read(fd, 4096)
                    if raw:
                        got_data = True
                        text = _strip_ansi(raw.decode("utf-8", errors="replace")).replace("\r\n", "\n").replace("\r", "\n")
                        rec.chunks.append(text)
                        rec.publish({"type": "chunk", "text": text})
                except BlockingIOError:
                    pass
                except OSError:
                    break

                rc = proc.poll()
                if rc is not None and not got_data:
                    # Drain any remaining bytes once more
                    try:
                        tail = os.read(fd, 4096)
                        if tail:
                            text = _strip_ansi(tail.decode("utf-8", errors="replace")).replace("\r\n", "\n").replace("\r", "\n")
                            rec.chunks.append(text)
                            rec.publish({"type": "chunk", "text": text})
                    except OSError:
                        pass
                    rec.exit_code = rc
                    if rec.status == "running":
                        rec.status = "succeeded" if rc == 0 else "failed"
                    rec.finished_at = _utc_now()
                    rec.publish(
                        {
                            "type": "done",
                            "status": rec.status,
                            "exit_code": rec.exit_code,
                            "finished_at": rec.finished_at,
                        }
                    )
                    break

                await asyncio.sleep(0.05 if got_data else 0.12)
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
            rec._master_fd = None

    def send_input(self, run_id: str, text: str) -> bool:
        rec = self.runs.get(run_id)
        if rec is None or rec._master_fd is None or rec.status != "running":
            return False
        os.write(rec._master_fd, text.encode("utf-8"))
        return True

    def cancel(self, run_id: str) -> bool:
        rec = self.runs.get(run_id)
        if rec is None or rec._proc is None or rec.status != "running":
            return False
        rec.status = "cancelled"
        try:
            os.killpg(os.getpgid(rec._proc.pid), signal.SIGTERM)
        except OSError:
            try:
                rec._proc.terminate()
            except OSError:
                pass
        return True



@dataclass
class ActiveWalkthrough:
    apk_package: str
    mcp_name: str
    app_label: str
    pattern_id: str
    stop_event: threading.Event = field(default_factory=threading.Event)
    status: str = "recording"  # "recording" | "synthesizing" | "completed" | "error"
    events: list[str] = field(default_factory=list)
    frames_count: int = 0
    actions_count: int = 0
    login_md_rel: str | None = None
    synthesizer: str | None = None
    error: str | None = None
    _done_event: threading.Event = field(default_factory=threading.Event)

    def to_dict(self) -> dict[str, Any]:
        return {
            "apk_package": self.apk_package,
            "mcp_name": self.mcp_name,
            "pattern_id": self.pattern_id,
            "status": self.status,
            "events": self.events[-40:],
            "frames_count": self.frames_count,
            "actions_count": self.actions_count,
            "login_md_rel": self.login_md_rel,
            "synthesizer": self.synthesizer,
            "error": self.error,
        }

def _resolve_safe_artifact(
    rel_path: str,
    *,
    repo_root: Path,
    work_root: Path,
    library_dir: Path,
) -> Path | None:
    """Strictly allow paths inside `.rocky-work/` or `library/` with zero traversal."""
    cleaned = rel_path.strip().lstrip("/")
    if not cleaned or ".." in Path(cleaned).parts:
        return None
    candidate = (repo_root / cleaned).resolve()
    allowed_roots = (work_root.resolve(), library_dir.resolve())
    for root in allowed_roots:
        try:
            candidate.relative_to(root)
            return candidate
        except ValueError:
            continue
    return None


def _artifact_meta(
    label: str,
    abs_path: Path,
    *,
    repo_root: Path,
    kind: str = "markdown",
    editable: bool | None = None,
) -> dict[str, Any]:
    exists = abs_path.is_file()
    try:
        rel_path = str(abs_path.resolve().relative_to(repo_root.resolve()))
    except ValueError:
        rel_path = str(abs_path)
    is_md = abs_path.suffix.lower() == ".md"
    size = abs_path.stat().st_size if exists else 0
    mtime = (
        datetime.fromtimestamp(abs_path.stat().st_mtime, tz=timezone.utc).isoformat()
        if exists
        else None
    )
    return {
        "label": label,
        "rel_path": rel_path,
        "abs_path": str(abs_path.resolve()),
        "file_url": abs_path.resolve().as_uri(),
        "exists": exists,
        "is_markdown": is_md,
        "editable": is_md if editable is None else editable,
        "kind": kind,
        "size_bytes": size,
        "updated_at": mtime,
    }


def _introspect_bridge_tools(
    bridge_dir: Path,
    *,
    apk_package: str,
    mcp_name: str,
    policies_cfg: RockyPoliciesConfig,
) -> tuple[list[dict[str, Any]], str | None]:
    """Load `<bridge_dir>/bridge.py` with a mock device and extract every registered MCP tool."""
    spec_tier1: set[str] = set()
    spec_tier2: set[str] = set()
    spec_md = bridge_dir / "spec.md"
    if spec_md.is_file():
        try:
            plan = FeaturePlan.load_markdown(spec_md)
            spec_tier1 = {f.tool_name for f in plan.tier1_features}
            spec_tier2 = {f.tool_name for f in plan.tier2_features}
        except Exception:
            pass

    try:
        mod = load_bridge_module(bridge_dir)
        fake_dev = MagicMock()
        fake_dev.package_name = apk_package
        fake_dev.serial = "STUDIO_INTROSPECT"
        fake_dev.resolved_serial.return_value = "STUDIO_INTROSPECT"
        app_inst = mod.create_bridge_app(device=fake_dev)
        tm = getattr(app_inst.mcp, "_tool_manager", None)
        tools_map = dict(getattr(tm, "_tools", {})) if tm is not None else {}
    except Exception as exc:
        return [], str(exc)

    result: list[dict[str, Any]] = []
    for tname, tobj in tools_map.items():
        if tname in CORE_TOOLS:
            category = "core"
        elif tname in APPROVAL_GATE_TOOLS:
            category = "approval_gate"
        elif tname in spec_tier2:
            category = "tier2_gated"
        elif tname in spec_tier1:
            category = "tier1_safe"
        else:
            category = "tier1_safe"

        schema = getattr(tobj, "parameters", None) or getattr(tobj, "input_schema", None) or {}
        props = schema.get("properties", {}) if isinstance(schema, dict) else {}
        required = set(schema.get("required", [])) if isinstance(schema, dict) else set()
        params = [
            {
                "name": pname,
                "type": pinfo.get("type") or ("number" if "anyOf" in pinfo else "string"),
                "default": pinfo.get("default"),
                "required": pname in required,
            }
            for pname, pinfo in props.items()
            if isinstance(pinfo, dict)
        ]

        pol = policies_cfg.get_feature_policy(
            package_name=apk_package,
            feature_id=tname,
            mcp_name=mcp_name,
        )
        app_policies = policies_cfg.apps.get(apk_package) or policies_cfg.apps.get(mcp_name) or {}
        explicit_pol = tname in app_policies

        result.append(
            {
                "name": tname,
                "category": category,
                "description": (getattr(tobj, "description", "") or "").strip(),
                "parameters": params,
                "policy": {
                    "mode": pol.mode if explicit_pol else ("auto_approved" if category in ("core", "tier1_safe", "approval_gate") else pol.mode),
                    "explicit": explicit_pol,
                    "max_order_total_usd": pol.max_order_total_usd,
                    "max_executions_per_day": pol.max_executions_per_day,
                    "allowed_recipients": pol.allowed_recipients,
                },
            }
        )

    order = {"core": 0, "tier1_safe": 1, "tier2_gated": 2, "approval_gate": 3}
    result.sort(key=lambda item: (order.get(item["category"], 9), item["name"]))
    return result, None


def _build_apps_overview(
    *,
    repo_root: Path,
    work_root: Path,
    library_dir: Path,
    config_path: Path,
) -> list[dict[str, Any]]:
    cfg = RockyUserConfig.load(config_path)
    lib_entries = list_library_bridges(library_dir=library_dir)
    lib_by_apk = {e.apk_package: e for e in lib_entries}
    lib_by_name = {e.mcp_name: e for e in lib_entries}

    # Collect canonical APKs from `.rocky-work/`, `library/index.yaml`, and `~/.config/rocky/config.yaml`
    discovered: dict[str, dict[str, Any]] = {}

    if work_root.is_dir():
        for child in sorted(work_root.iterdir()):
            if not child.is_dir():
                continue
            name = child.name
            # Skip non-APK legacy scratch dirs like `m`, `launcher3`, `formhealth` when canonical APK exists
            if "." not in name and any(
                (work_root / other).is_dir() and "." in other for other in os.listdir(work_root)
            ):
                if name in ("launcher3", "m", "formhealth"):
                    continue
            discovered[name] = {"apk_package": name, "work_dir": child}

    for entry in lib_entries:
        rec = discovered.setdefault(
            entry.apk_package,
            {"apk_package": entry.apk_package, "work_dir": work_root / entry.apk_package},
        )
        rec["library_entry"] = entry

    for key, binding in cfg.apps.items():
        apk = binding.package_name or key
        if "." not in apk:
            continue
        discovered.setdefault(
            apk,
            {"apk_package": apk, "work_dir": work_root / apk},
        )

    apps_out: list[dict[str, Any]] = []
    for apk in sorted(discovered.keys()):
        info = discovered[apk]
        wdir: Path = info["work_dir"]
        lib_entry = info.get("library_entry") or lib_by_apk.get(apk)

        # Resolve mcp_name & app_label from library, spec, config, or fallback
        binding = cfg.apps.get(apk)
        mcp_name = (
            (lib_entry.mcp_name if lib_entry else None)
            or (binding.mcp_name if binding and binding.mcp_name else None)
            or _safe_slug(apk.split(".")[-1])
        )
        if not lib_entry and mcp_name in lib_by_name:
            lib_entry = lib_by_name[mcp_name]
        app_label = (
            (lib_entry.app_label if lib_entry else None)
            or mcp_name.replace("-", " ").title()
        )

        # Read mcp_spec.md header if present
        spec_path = wdir / "mcp_spec.md"
        if spec_path.is_file():
            try:
                plan = FeaturePlan.load_markdown(spec_path)
                mcp_name = plan.mcp_name or mcp_name
                app_label = plan.app_label or app_label
                if not lib_entry and mcp_name in lib_by_name:
                    lib_entry = lib_by_name[mcp_name]
            except Exception:
                pass

        login_md = wdir / "login.md"
        login_lock = wdir / "login.lock.json"
        trace_json = wdir / "walkthrough_trace.json"
        guidance_md = wdir / "discovery" / "guidance.md"
        catalog_md = wdir / "discovery" / "catalog.md"
        catalog_json = wdir / "discovery" / "catalog.json"
        graph_json = wdir / "discovery" / "app_graph.json"

        bdir = (library_dir / lib_entry.bridge_dir) if lib_entry else (library_dir / mcp_name)
        bridge_py = bdir / "bridge.py"
        lib_spec_md = bdir / "spec.md"
        lib_login_md = bdir / "login.md"
        tier1_py = bdir / "flows" / "tier1_safe.py"
        tier2_py = bdir / "flows" / "tier2_gated.py"

        phase0 = {
            "id": "doctor",
            "number": 0,
            "title": "Phase 0 — Device & ADB Doctor",
            "description": "Verify B-Tab USB/Wi-Fi ADB connectivity, screen lock state, and Antigravity CLI auth.",
            "status": "ready",
            "artifacts": [],
            "actions": [{"id": "doctor", "label": "Run ADB Doctor"}],
        }
        phase1_done = login_md.is_file()
        phase1 = {
            "id": "login",
            "number": 1,
            "title": "Phase 1 — Walkthrough Sign-In & Replay",
            "description": "Record human walkthrough -> editable login.md + zero-token login.lock.json fast-path.",
            "status": "completed" if phase1_done else "pending",
            "artifacts": [
                _artifact_meta("login.md", login_md, repo_root=repo_root, kind="markdown"),
                _artifact_meta("login.lock.json", login_lock, repo_root=repo_root, kind="json", editable=False),
                _artifact_meta("walkthrough_trace.json", trace_json, repo_root=repo_root, kind="json", editable=False),
            ],
            "actions": [
                {"id": "watch-login", "label": "Record Walkthrough" if not phase1_done else "Re-Record Walkthrough"},
                {"id": "replay-login", "label": "Run Replay Login", "disabled": not phase1_done},
                {"id": "replay-login-heal", "label": "Auto-Heal Lockfile", "disabled": not phase1_done},
            ],
        }
        phase2_done = catalog_md.is_file() or graph_json.is_file()
        phase2 = {
            "id": "explore",
            "number": 2,
            "title": "Phase 2 — Guided Safe Discovery",
            "description": "Firewall-protected read-only crawler + PHI redactor -> discovery/catalog.md & fixtures.",
            "status": "completed" if phase2_done else ("ready" if phase1_done else "pending"),
            "artifacts": [
                _artifact_meta("discovery/guidance.md", guidance_md, repo_root=repo_root, kind="markdown"),
                _artifact_meta("discovery/catalog.md", catalog_md, repo_root=repo_root, kind="markdown"),
                _artifact_meta("discovery/app_graph.json", graph_json, repo_root=repo_root, kind="json", editable=False),
            ],
            "actions": [
                {"id": "explore", "label": "Run Discovery" if not phase2_done else "Rerun Discovery"},
            ],
        }
        phase3_done = spec_path.is_file()
        phase3 = {
            "id": "review",
            "number": 3,
            "title": "Phase 3 — Feature Review & MCP Spec",
            "description": "Assign 3-state permissions (Auto-Approved / Human Approval / Forbidden) -> editable mcp_spec.md.",
            "status": "completed" if phase3_done else ("ready" if catalog_json.is_file() else "pending"),
            "artifacts": [
                _artifact_meta("mcp_spec.md", spec_path, repo_root=repo_root, kind="markdown"),
            ],
            "actions": [
                {
                    "id": "generate-spec",
                    "label": "Generate mcp_spec.md" if not phase3_done else "Regenerate mcp_spec.md",
                    "disabled": not catalog_json.is_file(),
                },
                {"id": "review", "label": "Interactive Review CLI", "disabled": not catalog_json.is_file()},
            ],
        }
        phase4_done = bridge_py.is_file() and lib_entry is not None
        phase4 = {
            "id": "build",
            "number": 4,
            "title": "Phase 4 — Build, Validate & Register MCP",
            "description": "Generate Tier 1 + Tier 2 Gated MCP bridge, pass AST/flat-schema/golden pytest, register in library.",
            "status": "completed" if phase4_done else ("ready" if phase3_done else "pending"),
            "artifacts": [
                _artifact_meta(f"library/{mcp_name}/spec.md", lib_spec_md, repo_root=repo_root, kind="markdown"),
                _artifact_meta(f"library/{mcp_name}/login.md", lib_login_md, repo_root=repo_root, kind="markdown"),
                _artifact_meta(f"library/{mcp_name}/bridge.py", bridge_py, repo_root=repo_root, kind="code", editable=False),
                _artifact_meta(f"library/{mcp_name}/flows/tier1_safe.py", tier1_py, repo_root=repo_root, kind="code", editable=False),
                _artifact_meta(f"library/{mcp_name}/flows/tier2_gated.py", tier2_py, repo_root=repo_root, kind="code", editable=False),
            ],
            "actions": [
                {"id": "build", "label": "Build MCP Server" if not phase4_done else "Rebuild MCP Server", "disabled": not phase3_done},
                {"id": "build-smoke", "label": "Build + Live Smoke", "disabled": not phase3_done},
                {"id": "repair", "label": "Validate & Repair", "disabled": not phase4_done},
            ],
        }

        guidance_obj = DiscoveryGuidance.load(guidance_md) if guidance_md.is_file() else DiscoveryGuidance()
        apps_out.append(
            {
                "apk_package": apk,
                "mcp_name": mcp_name,
                "app_label": app_label,
                "work_dir": str(wdir),
                "has_library_bridge": phase4_done,
                "library_status": lib_entry.status if lib_entry else None,
                "tier1_tool_count": lib_entry.tier1_tool_count if lib_entry else 0,
                "tier2_tool_count": lib_entry.tier2_tool_count if lib_entry else 0,
                "has_catalog": catalog_json.is_file(),
                "guidance": {
                    "app_description": guidance_obj.app_description,
                    "desired_features": guidance_obj.desired_features,
                },
                "saved_username": (binding.username if binding else None) or "",
                "has_saved_password": bool(binding and binding.password_ref),
                "phases": [phase0, phase1, phase2, phase3, phase4],
            }
        )

    return apps_out


def create_web_app(
    *,
    repo_root: Path | None = None,
    library_dir: Path | None = None,
    work_root: Path | None = None,
    policies_path: Path | None = None,
    config_path: Path | None = None,
) -> Starlette:
    """Create the Rocky Studio Starlette ASGI web application."""
    resolved_repo = (repo_root or _find_repo_root()).resolve()
    resolved_lib = (library_dir or (resolved_repo / "library")).resolve()
    resolved_work = (work_root or (resolved_repo / ".rocky-work")).resolve()
    resolved_policies = (policies_path or DEFAULT_POLICIES_PATH).expanduser()
    resolved_config = (config_path or DEFAULT_CONFIG_PATH).expanduser()

    runner = PhaseRunManager(repo_root=resolved_repo)
    active_walkthroughs: dict[str, ActiveWalkthrough] = {}

    async def index_page(_request: Request) -> HTMLResponse | FileResponse:
        html_file = STATIC_DIR / "index.html"
        if html_file.is_file():
            return HTMLResponse(html_file.read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})
        return HTMLResponse("<h1>Rocky Studio UI missing static/index.html</h1>", status_code=500)

    async def logo_svg_asset(_request: Request) -> Response:
        svg_file = STATIC_DIR / "rocky-logo.svg"
        if svg_file.is_file():
            return Response(
                content=svg_file.read_bytes(),
                media_type="image/svg+xml",
                headers={"Cache-Control": "public, max-age=3600"},
            )
        return HTMLResponse("Logo not found", status_code=404)

    async def api_bridges(_request: Request) -> JSONResponse:
        entries = list_library_bridges(library_dir=resolved_lib)
        pol_cfg = RockyPoliciesConfig.load(resolved_policies)
        bridges: list[dict[str, Any]] = []
        for entry in entries:
            bdir = resolved_lib / entry.bridge_dir
            tools, load_error = _introspect_bridge_tools(
                bdir,
                apk_package=entry.apk_package,
                mcp_name=entry.mcp_name,
                policies_cfg=pol_cfg,
            )
            artifacts = [
                _artifact_meta("spec.md", bdir / "spec.md", repo_root=resolved_repo, kind="markdown"),
                _artifact_meta("login.md", bdir / "login.md", repo_root=resolved_repo, kind="markdown"),
                _artifact_meta("login.lock.json", bdir / "login.lock.json", repo_root=resolved_repo, kind="json", editable=False),
                _artifact_meta("bridge.py", bdir / "bridge.py", repo_root=resolved_repo, kind="code", editable=False),
                _artifact_meta("selectors.py", bdir / "selectors.py", repo_root=resolved_repo, kind="code", editable=False),
                _artifact_meta("flows/tier1_safe.py", bdir / "flows" / "tier1_safe.py", repo_root=resolved_repo, kind="code", editable=False),
                _artifact_meta("flows/tier2_gated.py", bdir / "flows" / "tier2_gated.py", repo_root=resolved_repo, kind="code", editable=False),
            ]
            bridges.append(
                {
                    **entry.model_dump(exclude_none=True),
                    "tools": tools,
                    "tool_count": len(tools),
                    "load_error": load_error,
                    "serve_command": f"uv --directory {resolved_repo} run rocky serve {entry.mcp_name}",
                    "artifacts": [a for a in artifacts if a["exists"]],
                }
            )
        return JSONResponse(
            {
                "repo_root": str(resolved_repo),
                "library_dir": str(resolved_lib),
                "default_tier2_mode": pol_cfg.default_tier2_mode,
                "bridges": bridges,
            }
        )

    async def api_delete_bridge(request: Request) -> JSONResponse:
        mcp_name = request.path_params["mcp_name"]
        idx_path = resolved_lib / "index.yaml"
        idx = LibraryIndex.load(idx_path)
        entry = idx.bridges.pop(mcp_name, None)
        if entry is None:
            return JSONResponse({"error": f"Bridge '{mcp_name}' not found"}, status_code=404)
        idx.save(idx_path)
        bdir = (resolved_lib / entry.bridge_dir).resolve()
        try:
            bdir.relative_to(resolved_lib.resolve())
            if bdir.is_dir():
                shutil.rmtree(bdir)
        except ValueError:
            pass
        return JSONResponse({"ok": True, "removed": mcp_name})

    async def api_update_policy(request: Request) -> JSONResponse:
        body = await request.json()
        apk = str(body.get("apk_package") or "").strip()
        feature_id = str(body.get("feature_id") or "").strip()
        mode = str(body.get("mode") or "require_approval_during").strip()
        if not apk or not feature_id:
            return JSONResponse({"error": "apk_package and feature_id are required"}, status_code=400)
        if mode not in (
            "auto_approved",
            "require_approval_during",
            "require_approval_prior",
            "forbidden",
            "require_intervention",
            "pre_approved_with_limits",
        ):
            return JSONResponse({"error": f"Invalid policy mode: {mode}"}, status_code=400)

        timing = "none"
        if mode in ("require_approval_prior", "pre_approved_with_limits"):
            timing = "prior"
        elif mode in ("require_approval_during", "require_intervention"):
            timing = "during"

        max_usd = body.get("max_order_total_usd")
        max_day = body.get("max_executions_per_day")
        recipients = body.get("allowed_recipients") or []
        pol = Tier2FeaturePolicy(
            mode=mode,  # type: ignore[arg-type]
            approval_timing=timing,  # type: ignore[arg-type]
            max_order_total_usd=float(max_usd) if max_usd not in (None, "") else None,
            max_executions_per_day=int(max_day) if max_day not in (None, "") else None,
            allowed_recipients=[str(r).strip() for r in recipients if str(r).strip()],
        )
        cfg = RockyPoliciesConfig.load(resolved_policies)
        cfg.set_feature_policy(package_name=apk, feature_id=feature_id, policy=pol)
        cfg.save(resolved_policies)
        return JSONResponse({"ok": True, "apk_package": apk, "feature_id": feature_id, "policy": pol.model_dump(exclude_none=True)})

    async def api_sync_agy(request: Request) -> JSONResponse:
        mcp_name = request.path_params["mcp_name"]
        body = await request.json() if await request.body() else {}
        target = str(body.get("target") or "").strip()
        agy_bin = shutil.which("agy") or str(Path.home() / ".local" / "bin" / "agy")
        uv_bin = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")
        if not Path(agy_bin).is_file():
            return JSONResponse({"ok": False, "error": "Antigravity CLI (`agy`) not found"}, status_code=404)

        cmd = [agy_bin, "mcp", "add", mcp_name, "--", uv_bin, "--directory", str(resolved_repo), "run", "rocky", "serve", mcp_name]
        if target:
            cmd.extend(["--target", target])
        proc = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            return JSONResponse({"ok": False, "error": proc.stderr.strip() or proc.stdout.strip()}, status_code=500)
        return JSONResponse({"ok": True, "message": proc.stdout.strip() or f"Registered {mcp_name} in Antigravity"})

    async def api_apps(_request: Request) -> JSONResponse:
        apps = _build_apps_overview(
            repo_root=resolved_repo,
            work_root=resolved_work,
            library_dir=resolved_lib,
            config_path=resolved_config,
        )
        cfg = RockyUserConfig.load(resolved_config)
        default_target = ""
        if cfg.devices:
            first_dev = next(iter(cfg.devices.values()))
            default_target = first_dev.serial or ""
        return JSONResponse({"apps": apps, "default_target": default_target})

    async def api_onboard_app(request: Request) -> JSONResponse:
        body = await request.json()
        apk = str(body.get("apk_package") or "").strip()
        if not apk or "." not in apk or "/" in apk or ".." in apk:
            return JSONResponse({"error": "Enter a valid Android APK package name (e.g. com.example.app)"}, status_code=400)
        mcp_name = _safe_slug(str(body.get("mcp_name") or apk.split(".")[-1]))
        app_desc = str(body.get("app_description") or "").strip()
        goals_raw = body.get("desired_features") or []
        if isinstance(goals_raw, str):
            goals = [g.strip() for g in goals_raw.split(",") if g.strip()]
        else:
            goals = [str(g).strip() for g in goals_raw if str(g).strip()]
        target_serial = str(body.get("target") or "").strip()

        wdir = resolved_work / apk
        disc_dir = wdir / "discovery"
        disc_dir.mkdir(parents=True, exist_ok=True)

        # Save editable discovery/guidance.md
        guidance = DiscoveryGuidance(
            app_description=app_desc or f"Android application `{apk}`.",
            desired_features=goals,
        )
        guidance_path = disc_dir / "guidance.md"
        guidance.save(guidance_path)

        # Bind APK -> mcp_name in ~/.config/rocky/config.yaml
        cfg = RockyUserConfig.load(resolved_config)
        existing_bind = cfg.apps.get(apk) or AppBindingConfig(package_name=apk)
        existing_bind.package_name = apk
        existing_bind.mcp_name = mcp_name
        cfg.apps[apk] = existing_bind
        if target_serial and not cfg.devices:
            cfg.devices["default"] = DeviceConfig(serial=target_serial)
        cfg.save(resolved_config)

        # Create starter login.md if requested and not yet present
        if body.get("create_starter_login") and not (wdir / "login.md").is_file():
            starter = (
                "---\n"
                "schema_version: '2.2'\n"
                f"apk_package: {apk}\n"
                f"mcp_name: {mcp_name}\n"
                f"app_label: {mcp_name.replace('-', ' ').title()}\n"
                "---\n\n"
                f"# {mcp_name.replace('-', ' ').title()} — Login Playbook\n\n"
                f"1. Launch `{apk}`.\n"
                "2. Verify authenticated home screen or describe the sign-in steps here.\n"
            )
            (wdir / "login.md").write_text(starter, encoding="utf-8")

        return JSONResponse(
            {
                "ok": True,
                "apk_package": apk,
                "mcp_name": mcp_name,
                "guidance_path": str(guidance_path.resolve().relative_to(resolved_repo)),
            }
        )

    async def api_generate_spec(request: Request) -> JSONResponse:
        apk = request.path_params["apk"]
        wdir = resolved_work / apk
        catalog_path = wdir / "discovery" / "catalog.json"
        if not catalog_path.is_file():
            return JSONResponse(
                {"error": f"No discovery/catalog.json found for {apk}. Run Phase 2 Discovery first."},
                status_code=404,
            )

        catalog = FeatureCatalog.load(catalog_path)
        cfg = RockyUserConfig.load(resolved_config)
        binding = cfg.apps.get(apk)
        mcp_name = (binding.mcp_name if binding and binding.mcp_name else None) or _safe_slug(apk.split(".")[-1])
        app_label = mcp_name.replace("-", " ").title()

        guidance_path = wdir / "discovery" / "guidance.md"
        guidance = DiscoveryGuidance.load(guidance_path) if guidance_path.is_file() else None

        tier1: list[ApprovedFeature] = []
        tier2: list[ApprovedFeature] = []
        pol_cfg = RockyPoliciesConfig.load(resolved_policies)

        for feat in catalog.features:
            if feat.bucket in ("tier1_read", "tier1_stage"):
                tier1.append(
                    ApprovedFeature(
                        feature_id=feat.feature_id,
                        tool_name=feat.feature_id,
                        title=feat.title,
                        description=feat.description,
                        bucket=feat.bucket,
                        runtime_tier="tier1_safe",
                        screen_ids=feat.screen_ids,
                        nav_path=feat.nav_path,
                        anchor_ids=feat.anchor_ids,
                        boundary_label=feat.boundary_label,
                        permission_mode="auto_approved",
                        approval_timing="none",
                    )
                )
                pol_cfg.set_feature_policy(
                    package_name=apk,
                    feature_id=feat.feature_id,
                    policy=Tier2FeaturePolicy(mode="auto_approved", approval_timing="none"),
                )
            else:
                tier2.append(
                    ApprovedFeature(
                        feature_id=feat.feature_id,
                        tool_name=feat.feature_id,
                        title=feat.title,
                        description=feat.description,
                        bucket="tier2_commit",
                        runtime_tier="tier2_gated",
                        screen_ids=feat.screen_ids,
                        nav_path=feat.nav_path,
                        anchor_ids=feat.anchor_ids,
                        boundary_label=feat.boundary_label,
                        permission_mode="require_approval_during",
                        approval_timing="during",
                    )
                )
                pol_cfg.set_feature_policy(
                    package_name=apk,
                    feature_id=feat.feature_id,
                    policy=Tier2FeaturePolicy(mode="require_approval_during", approval_timing="during"),
                )

        plan = FeaturePlan(
            package_name=apk,
            mcp_name=mcp_name,
            app_label=app_label,
            tier1_features=tier1,
            tier2_features=tier2,
            user_guidance=guidance,
        )
        spec_path = wdir / "mcp_spec.md"
        spec_path.write_text(plan.to_markdown(), encoding="utf-8")
        pol_cfg.save(resolved_policies)

        rel_spec = str(spec_path.resolve().relative_to(resolved_repo))
        return JSONResponse(
            {
                "ok": True,
                "rel_path": rel_spec,
                "tier1_count": len(tier1),
                "tier2_count": len(tier2),
            }
        )

    async def api_device_status(request: Request) -> JSONResponse:
        target = request.query_params.get("target") or None
        try:
            devices = await asyncio.to_thread(list_connected_devices)
        except Exception as exc:
            return JSONResponse({"ok": False, "devices": [], "error": str(exc)})

        dev_list = [{"serial": d.serial, "state": d.state, "model": d.model} for d in devices]
        selected = target or (devices[0].serial if devices else None)
        foreground_pkg: str | None = None
        installed_packages: list[str] = []

        if selected and any(d.serial == selected and d.state == "device" for d in devices):
            try:
                adev = AndroidDevice(package_name="", serial=selected)
                pkg, _ = await asyncio.to_thread(adev.current_app)
                foreground_pkg = pkg
            except Exception:
                pass
            try:
                proc = await asyncio.to_thread(
                    subprocess.run,
                    ["adb", "-s", selected, "shell", "pm", "list", "packages", "-3"],
                    capture_output=True,
                    text=True,
                    timeout=8,
                    check=False,
                )
                if proc.returncode == 0:
                    installed_packages = sorted(
                        line.replace("package:", "").strip()
                        for line in proc.stdout.splitlines()
                        if line.strip().startswith("package:")
                    )
            except Exception:
                pass

        return JSONResponse(
            {
                "ok": bool(devices),
                "selected_serial": selected,
                "devices": dev_list,
                "foreground_package": foreground_pkg,
                "installed_packages": installed_packages,
            }
        )

    async def api_get_artifact(request: Request) -> JSONResponse:
        rel = request.query_params.get("path", "")
        resolved = _resolve_safe_artifact(
            rel,
            repo_root=resolved_repo,
            work_root=resolved_work,
            library_dir=resolved_lib,
        )
        if resolved is None:
            return JSONResponse({"error": "Access denied: artifact path must stay inside .rocky-work/ or library/"}, status_code=403)
        if not resolved.is_file():
            return JSONResponse({"error": f"Artifact not found: {rel}"}, status_code=404)

        content = resolved.read_text(encoding="utf-8", errors="replace")
        meta = _artifact_meta(resolved.name, resolved, repo_root=resolved_repo)
        meta["content"] = content
        return JSONResponse(meta)

    async def api_put_artifact(request: Request) -> JSONResponse:
        body = await request.json()
        rel = str(body.get("path") or "")
        content = body.get("content")
        if not isinstance(content, str):
            return JSONResponse({"error": "content must be a string"}, status_code=400)
        resolved = _resolve_safe_artifact(
            rel,
            repo_root=resolved_repo,
            work_root=resolved_work,
            library_dir=resolved_lib,
        )
        if resolved is None:
            return JSONResponse({"error": "Access denied: path must stay inside .rocky-work/ or library/"}, status_code=403)
        if resolved.suffix.lower() != ".md":
            return JSONResponse({"error": "Only Markdown (.md) artifacts may be edited in Rocky Studio"}, status_code=400)

        resolved.parent.mkdir(parents=True, exist_ok=True)
        tmp = resolved.with_suffix(".md.tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, resolved)

        hint = "Saved Markdown artifact."
        if resolved.name == "login.md":
            hint = "Saved login.md. Run Replay Login or Auto-Heal Lockfile to refresh login.lock.json."
        elif resolved.name in ("mcp_spec.md", "spec.md"):
            hint = "Saved spec Markdown. Run Phase 4 Rebuild MCP Server to regenerate & re-verify code."
        elif resolved.name == "guidance.md":
            hint = "Saved guidance.md. Rerun Phase 2 Discovery to prioritize your updated goals."

        meta = _artifact_meta(resolved.name, resolved, repo_root=resolved_repo)
        meta["ok"] = True
        meta["hint"] = hint
        return JSONResponse(meta)

    async def api_start_run(request: Request) -> JSONResponse:
        body = await request.json()
        phase = str(body.get("phase") or "").strip()
        apk = str(body.get("apk_package") or "").strip()
        mcp_name = str(body.get("mcp_name") or "").strip()
        target = str(body.get("target") or "").strip()
        opts = body.get("options") or {}

        args: list[str]
        if phase == "doctor":
            args = ["doctor"]
            if target:
                args.extend(["--target", target])
        elif phase == "watch-login":
            if not apk:
                return JSONResponse({"error": "apk_package is required"}, status_code=400)
            args = ["watch-login"]
            if target:
                args.extend(["--target", target])
            if mcp_name:
                args.extend(["--slug", mcp_name])
        elif phase in ("replay-login", "replay-login-heal"):
            if not apk:
                return JSONResponse({"error": "apk_package is required"}, status_code=400)
            playbook = resolved_work / apk / "login.md"
            if not playbook.is_file():
                return JSONResponse({"error": f"No login.md found at {playbook}"}, status_code=404)
            args = ["replay-login", str(playbook)]
            if target:
                args.extend(["--target", target])
            if phase == "replay-login-heal" or opts.get("heal"):
                args.append("--agent")
            elif opts.get("fast_only"):
                args.append("--fast-only")
        elif phase == "explore":
            if not apk:
                return JSONResponse({"error": "apk_package is required"}, status_code=400)
            args = ["explore", apk, "--no-prompt"]
            if target:
                args.extend(["--target", target])
            if opts.get("ensure_login"):
                args.append("--ensure-login")
            if opts.get("rescan"):
                args.extend(["--rescan", str(opts["rescan"])])
            if opts.get("no_agent"):
                args.append("--no-agent")
            if opts.get("max_screens"):
                args.extend(["--max-screens", str(int(opts["max_screens"]))])
        elif phase == "review":
            if not apk:
                return JSONResponse({"error": "apk_package is required"}, status_code=400)
            args = ["review", apk]
            if target:
                args.extend(["--target", target])
        elif phase in ("build", "build-smoke"):
            spec_override = str(opts.get("spec_path") or "").strip()
            if spec_override:
                spec_resolved = _resolve_safe_artifact(
                    spec_override,
                    repo_root=resolved_repo,
                    work_root=resolved_work,
                    library_dir=resolved_lib,
                )
                if spec_resolved is None or not spec_resolved.is_file():
                    return JSONResponse({"error": "Invalid spec_path"}, status_code=400)
                spec_arg = str(spec_resolved)
            else:
                spec_file = resolved_work / apk / "mcp_spec.md"
                if not spec_file.is_file():
                    return JSONResponse({"error": f"No mcp_spec.md found for {apk}. Run Phase 3 first."}, status_code=404)
                spec_arg = str(spec_file)
            args = ["build", spec_arg, "--library-dir", str(resolved_lib)]
            if phase == "build-smoke" or opts.get("smoke"):
                args.append("--smoke")
                if target:
                    args.extend(["--target", target])
            if opts.get("tier1_only"):
                args.append("--tier1-only")
            if opts.get("refine"):
                args.append("--refine")
            if opts.get("no_agent"):
                args.append("--no-agent")
        elif phase == "repair":
            ref = mcp_name or apk
            if not ref:
                return JSONResponse({"error": "mcp_name or apk_package is required"}, status_code=400)
            args = ["repair", ref, "--library-dir", str(resolved_lib)]
            if opts.get("no_agent"):
                args.append("--no-agent")
        else:
            return JSONResponse({"error": f"Unsupported phase: {phase!r}"}, status_code=400)

        rec = await runner.start_run(apk_package=apk or "device", phase=phase, args=args)
        return JSONResponse(rec.to_summary(), status_code=202)

    async def api_list_runs(_request: Request) -> JSONResponse:
        items = [runner.runs[rid].to_summary() for rid in reversed(runner.order) if rid in runner.runs]
        return JSONResponse({"runs": items})

    async def api_get_run(request: Request) -> JSONResponse:
        rid = request.path_params["run_id"]
        rec = runner.runs.get(rid)
        if rec is None:
            return JSONResponse({"error": "Run not found"}, status_code=404)
        return JSONResponse(rec.to_detail())

    async def api_stream_run(request: Request) -> StreamingResponse | JSONResponse:
        rid = request.path_params["run_id"]
        rec = runner.runs.get(rid)
        if rec is None:
            return JSONResponse({"error": "Run not found"}, status_code=404)

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        rec._subscribers.append(queue)

        async def event_gen():
            try:
                if rec.chunks:
                    yield f"data: {json.dumps({'type': 'chunk', 'text': ''.join(rec.chunks)})}\n\n"
                if rec.status != "running":
                    yield f"data: {json.dumps({'type': 'done', 'status': rec.status, 'exit_code': rec.exit_code})}\n\n"
                    return
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(queue.get(), timeout=10.0)
                        yield f"data: {json.dumps(ev)}\n\n"
                        if ev.get("type") == "done":
                            break
                    except TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                if queue in rec._subscribers:
                    rec._subscribers.remove(queue)

        return StreamingResponse(event_gen(), media_type="text/event-stream")

    async def api_run_input(request: Request) -> JSONResponse:
        rid = request.path_params["run_id"]
        body = await request.json()
        text = str(body.get("text") or "")
        ok = runner.send_input(rid, text)
        if not ok:
            return JSONResponse({"error": "Run is not active"}, status_code=409)
        return JSONResponse({"ok": True})

    async def api_run_cancel(request: Request) -> JSONResponse:
        rid = request.path_params["run_id"]
        ok = runner.cancel(rid)
        if not ok:
            return JSONResponse({"error": "Run is not active"}, status_code=409)
        return JSONResponse({"ok": True})


    async def api_update_guidance(request: Request) -> JSONResponse:
        apk = request.path_params["apk"]
        body = await request.json()
        app_desc = str(body.get("app_description") or "").strip()
        goals_raw = body.get("desired_features") or []
        if isinstance(goals_raw, str):
            goals = [g.strip() for g in goals_raw.split(",") if g.strip()]
        else:
            goals = [str(g).strip() for g in goals_raw if str(g).strip()]
        gpath = resolved_work / apk / "discovery" / "guidance.md"
        guidance = DiscoveryGuidance(app_description=app_desc, desired_features=goals)
        guidance.save(gpath)
        return JSONResponse(
            {
                "ok": True,
                "rel_path": str(gpath.resolve().relative_to(resolved_repo)),
                "guidance": guidance.model_dump(),
            }
        )

    async def api_walkthrough_start(request: Request) -> JSONResponse:
        apk = request.path_params["apk"]
        body = await request.json()
        pattern_id = str(body.get("pattern") or "password").strip()
        chosen_pattern = get_login_pattern(pattern_id)
        if chosen_pattern is None:
            return JSONResponse({"error": f"Unknown login pattern: {pattern_id}"}, status_code=400)

        cfg = RockyUserConfig.load(resolved_config)
        binding = cfg.apps.get(apk) or AppBindingConfig(package_name=apk)
        mcp_name = _safe_slug(str(body.get("mcp_name") or binding.mcp_name or apk.split(".")[-1]))
        app_label = mcp_name.replace("-", " ").title()
        target = str(body.get("target") or "").strip()
        if not target and cfg.devices:
            target = next(iter(cfg.devices.values())).serial
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        otp_sender_hint = str(body.get("otp_sender_hint") or "").strip() or None
        use_agy = not bool(body.get("no_agent", False))

        # Save username & encrypted password immediately (never logged!)
        chosen_identity = (
            binding.identity
            or (next(iter(cfg.identities.keys())) if cfg.identities else "default")
        )
        password_ref = binding.password_ref
        if username:
            binding.username = username
        if password:
            password_ref = f"vault:{apk}/{chosen_identity}"
            SecretStore().store(password_ref, password)
            binding.password_ref = password_ref
        binding.package_name = apk
        binding.mcp_name = mcp_name
        cfg.apps[apk] = binding
        cfg.save(resolved_config)

        # ADB Doctor check
        report = await asyncio.to_thread(run_adb_doctor, target=target or None, auto_fix=True)
        if not report.ok or not report.selected_serial:
            return JSONResponse(
                {"error": f"Tablet not reachable ({report.code}): {report.message}"},
                status_code=503,
            )

        dev = AndroidDevice(package_name=apk, serial=report.selected_serial)
        # Launch the target app on B-Tab so the user sees it immediately
        try:
            await asyncio.to_thread(dev.wake_screen)
            await asyncio.to_thread(dev.launch_app, apk, False, 1.5)
        except Exception:
            pass

        known_names = [
            n
            for ident in cfg.identities.values()
            for n in (ident.display_name, ident.full_name)
            if n
        ]
        redactor = LocalPhiRedactor(known_names=known_names)
        wdir = resolved_work / apk

        def _build_clarified(observed_helper: str | None) -> ClarifiedSlots:
            helper = observed_helper or chosen_pattern.otp_helper_package
            return ClarifiedSlots(
                identity_name=chosen_identity if chosen_identity in cfg.identities else None,
                app_username=username or binding.username or None,
                app_email=(username if "@" in username else (binding.username if binding.username and "@" in binding.username else None)),
                password_secret_ref=password_ref if chosen_pattern.uses_password else None,
                otp_kind="tablet_app" if helper else "none",
                otp_helper_package=helper,
                otp_sender_hint=otp_sender_hint,
            )

        # Instant capture for pre-authenticated / Google SSO apps
        if not chosen_pattern.requires_login_steps:
            wt = ActiveWalkthrough(
                apk_package=apk,
                mcp_name=mcp_name,
                app_label=app_label,
                pattern_id=chosen_pattern.pattern_id,
                status="synthesizing",
            )
            active_walkthroughs[apk] = wt

            def _instant() -> None:
                try:
                    rec = PassiveWalkthroughRecorder(
                        dev,
                        app_label=app_label,
                        redactor=redactor,
                        known_profile_names=known_names,
                        enable_touch_stream=False,
                        on_event=lambda m: wt.events.append(m),
                    )
                    session = rec.capture_authenticated_shell(login_pattern=chosen_pattern.pattern_id)
                    wt.frames_count = len(session.frames)
                    wt.actions_count = len(session.actions)
                    clarified = _build_clarified(session.observed_otp_helper_package)
                    md_path, _, synth_by = synthesize_login_playbook(
                        session,
                        slug=mcp_name,
                        clarified=clarified,
                        out_dir=wdir,
                        redactor=redactor,
                        pattern=chosen_pattern,
                        use_agy=use_agy,
                        bind_config_path=resolved_config,
                        on_progress=lambda m: wt.events.append(m),
                    )
                    wt.login_md_rel = str(md_path.resolve().relative_to(resolved_repo))
                    wt.synthesizer = synth_by
                    wt.status = "completed"
                except Exception as exc:
                    wt.status = "error"
                    wt.error = str(exc)
                finally:
                    wt._done_event.set()

            await asyncio.to_thread(_instant)
            return JSONResponse(wt.to_dict())

        # Stop any previous active recording for this APK
        prev = active_walkthroughs.get(apk)
        if prev and prev.status == "recording":
            prev.stop_event.set()

        wt = ActiveWalkthrough(
            apk_package=apk,
            mcp_name=mcp_name,
            app_label=app_label,
            pattern_id=chosen_pattern.pattern_id,
            status="recording",
            events=[f"Opened {apk} on {report.selected_serial}. Sign in on your tablet, then click Finish."],
        )
        active_walkthroughs[apk] = wt

        def _bg_record() -> None:
            try:
                rec = PassiveWalkthroughRecorder(
                    dev,
                    app_label=app_label,
                    redactor=redactor,
                    known_profile_names=known_names,
                    enable_touch_stream=True,
                    on_event=lambda m: wt.events.append(m),
                )
                session = rec.record_until_enter(stop_event=wt.stop_event)
                session.login_pattern = chosen_pattern.pattern_id
                wt.frames_count = len(session.frames)
                wt.actions_count = len(session.actions)
                wt.status = "synthesizing"
                wt.events.append(
                    f"Captured {wt.frames_count} screen(s) and {wt.actions_count} action(s). Synthesizing login.md..."
                )
                clarified = _build_clarified(session.observed_otp_helper_package)
                md_path, _, synth_by = synthesize_login_playbook(
                    session,
                    slug=mcp_name,
                    clarified=clarified,
                    out_dir=wdir,
                    redactor=redactor,
                    pattern=chosen_pattern,
                    use_agy=use_agy,
                    bind_config_path=resolved_config,
                    on_progress=lambda m: wt.events.append(m),
                )
                wt.login_md_rel = str(md_path.resolve().relative_to(resolved_repo))
                wt.synthesizer = synth_by
                wt.status = "completed"
                wt.events.append(f"Saved editable playbook: {wt.login_md_rel}")
            except Exception as exc:
                wt.status = "error"
                wt.error = str(exc)
                wt.events.append(f"ERROR: {exc}")
            finally:
                wt._done_event.set()

        threading.Thread(target=_bg_record, daemon=True).start()
        return JSONResponse(wt.to_dict(), status_code=202)

    async def api_walkthrough_status(request: Request) -> JSONResponse:
        apk = request.path_params["apk"]
        wt = active_walkthroughs.get(apk)
        if wt is None:
            return JSONResponse({"apk_package": apk, "status": "idle", "events": []})
        return JSONResponse(wt.to_dict())

    async def api_walkthrough_stop(request: Request) -> JSONResponse:
        apk = request.path_params["apk"]
        wt = active_walkthroughs.get(apk)
        if wt is None:
            return JSONResponse({"error": f"No active walkthrough recording for {apk}"}, status_code=404)
        wt.stop_event.set()
        # Wait up to 90s for synthesis to complete cleanly
        await asyncio.to_thread(wt._done_event.wait, 90.0)
        return JSONResponse(wt.to_dict())

    async def api_get_catalog(request: Request) -> JSONResponse:
        apk = request.path_params["apk"]
        wdir = resolved_work / apk
        cat_path = wdir / "discovery" / "catalog.json"
        if not cat_path.is_file():
            return JSONResponse({"apk_package": apk, "has_catalog": False, "features": []})

        catalog = FeatureCatalog.load(cat_path)
        pol_cfg = RockyPoliciesConfig.load(resolved_policies)
        existing_spec: dict[str, ApprovedFeature] = {}
        spec_path = wdir / "mcp_spec.md"
        if spec_path.is_file():
            try:
                plan = FeaturePlan.load_markdown(spec_path)
                for f in (*plan.tier1_features, *plan.tier2_features, *plan.forbidden_features):
                    existing_spec[f.feature_id] = f
                    existing_spec[f.tool_name] = f
            except Exception:
                pass

        items: list[dict[str, Any]] = []
        for feat in catalog.features:
            prev = existing_spec.get(feat.feature_id)
            app_pols = pol_cfg.apps.get(apk) or pol_cfg.apps.get(catalog.mcp_name) or {}
            pol = app_pols.get(feat.feature_id)
            if prev is not None:
                mode = prev.permission_mode
            elif pol is not None:
                mode = pol.mode
            else:
                mode = "auto_approved" if feat.bucket in ("tier1_read", "tier1_stage") else "require_approval_during"

            items.append(
                {
                    "feature_id": feat.feature_id,
                    "tool_name": prev.tool_name if prev else feat.feature_id,
                    "title": prev.title if prev else feat.title,
                    "description": prev.description if prev else feat.description,
                    "bucket": feat.bucket,
                    "runtime_tier": feat.runtime_tier,
                    "nav_path": feat.nav_path,
                    "screen_ids": feat.screen_ids,
                    "anchor_ids": feat.anchor_ids,
                    "boundary_label": feat.boundary_label,
                    "permission_mode": mode,
                    "max_order_total_usd": (
                        (prev.tier2_policy.max_order_total_usd if prev and prev.tier2_policy else None)
                        or (pol.max_order_total_usd if pol else None)
                    ),
                    "max_executions_per_day": (
                        (prev.tier2_policy.max_executions_per_day if prev and prev.tier2_policy else None)
                        or (pol.max_executions_per_day if pol else None)
                    ),
                    "allowed_recipients": (
                        (prev.tier2_policy.allowed_recipients if prev and prev.tier2_policy else None)
                        or (pol.allowed_recipients if pol else [])
                    ),
                    "include": True,
                }
            )

        return JSONResponse(
            {
                "apk_package": apk,
                "mcp_name": catalog.mcp_name,
                "app_label": catalog.app_label,
                "has_catalog": True,
                "features": items,
            }
        )

    async def api_save_review(request: Request) -> JSONResponse:
        apk = request.path_params["apk"]
        body = await request.json()
        features_in = body.get("features") or []
        cfg = RockyUserConfig.load(resolved_config)
        binding = cfg.apps.get(apk)
        mcp_name = _safe_slug(str(body.get("mcp_name") or (binding.mcp_name if binding and binding.mcp_name else apk.split(".")[-1])))
        app_label = str(body.get("app_label") or mcp_name.replace("-", " ").title()).strip()

        wdir = resolved_work / apk
        wdir.mkdir(parents=True, exist_ok=True)
        guidance_path = wdir / "discovery" / "guidance.md"
        guidance = DiscoveryGuidance.load(guidance_path) if guidance_path.is_file() else None

        tier1: list[ApprovedFeature] = []
        tier2: list[ApprovedFeature] = []
        forbidden: list[ApprovedFeature] = []
        skipped: list[str] = []
        pol_cfg = RockyPoliciesConfig.load(resolved_policies)

        for item in features_in:
            fid = str(item.get("feature_id") or item.get("tool_name") or "").strip()
            if not fid:
                continue
            tool_name = re.sub(r"[^a-z0-9_]+", "_", str(item.get("tool_name") or fid).lower()).strip("_") or fid
            if not item.get("include", True):
                skipped.append(fid)
                continue

            mode = str(item.get("permission_mode") or "require_approval_during").strip()
            bucket = str(item.get("bucket") or "tier1_read")
            if bucket not in ("tier1_read", "tier1_stage", "tier2_commit"):
                bucket = "tier1_read"

            max_usd = item.get("max_order_total_usd")
            max_day = item.get("max_executions_per_day")
            recips_raw = item.get("allowed_recipients") or []
            if isinstance(recips_raw, str):
                recips = [r.strip() for r in recips_raw.split(",") if r.strip()]
            else:
                recips = [str(r).strip() for r in recips_raw if str(r).strip()]

            timing = "none"
            if mode in ("require_approval_prior", "pre_approved_with_limits"):
                timing = "prior"
            elif mode in ("require_approval_during", "require_intervention"):
                timing = "during"

            pol_obj = Tier2FeaturePolicy(
                mode=mode,  # type: ignore[arg-type]
                approval_timing=timing,  # type: ignore[arg-type]
                max_order_total_usd=float(max_usd) if max_usd not in (None, "") else None,
                max_executions_per_day=int(max_day) if max_day not in (None, "") else None,
                allowed_recipients=recips,
            )
            pol_cfg.set_feature_policy(package_name=apk, feature_id=tool_name, policy=pol_obj)

            approved = ApprovedFeature(
                feature_id=fid,
                tool_name=tool_name,
                title=str(item.get("title") or tool_name.replace("_", " ").title()),
                description=str(item.get("description") or "").strip(),
                bucket=bucket,  # type: ignore[arg-type]
                runtime_tier="tier1_safe" if mode == "auto_approved" else "tier2_gated",
                screen_ids=[str(s) for s in (item.get("screen_ids") or [])],
                nav_path=[str(s) for s in (item.get("nav_path") or [])],
                anchor_ids=[str(s) for s in (item.get("anchor_ids") or [])],
                boundary_label=item.get("boundary_label") or None,
                permission_mode=mode,  # type: ignore[arg-type]
                approval_timing=timing,  # type: ignore[arg-type]
                tier2_policy=pol_obj if mode != "auto_approved" else None,
            )
            if mode == "forbidden":
                forbidden.append(approved)
            elif mode == "auto_approved":
                tier1.append(approved)
            else:
                tier2.append(approved)

        plan = FeaturePlan(
            package_name=apk,
            mcp_name=mcp_name,
            app_label=app_label,
            tier1_features=tier1,
            tier2_features=tier2,
            forbidden_features=forbidden,
            skipped_feature_ids=skipped,
            user_guidance=guidance,
        )
        spec_path = wdir / "mcp_spec.md"
        spec_path.write_text(plan.to_markdown(), encoding="utf-8")
        pol_cfg.save(resolved_policies)

        return JSONResponse(
            {
                "ok": True,
                "rel_path": str(spec_path.resolve().relative_to(resolved_repo)),
                "tier1_count": len(tier1),
                "tier2_count": len(tier2),
                "forbidden_count": len(forbidden),
                "skipped_count": len(skipped),
            }
        )

    routes = [
        Route("/", index_page, methods=["GET"]),
        Route("/favicon.svg", logo_svg_asset, methods=["GET"]),
        Route("/favicon.ico", logo_svg_asset, methods=["GET"]),
        Route("/static/rocky-logo.svg", logo_svg_asset, methods=["GET"]),
        Route("/api/bridges", api_bridges, methods=["GET"]),
        Route("/api/bridges/{mcp_name}", api_delete_bridge, methods=["DELETE"]),
        Route("/api/bridges/{mcp_name}/sync-agy", api_sync_agy, methods=["POST"]),
        Route("/api/policy", api_update_policy, methods=["POST"]),
        Route("/api/apps", api_apps, methods=["GET"]),
        Route("/api/apps/onboard", api_onboard_app, methods=["POST"]),
        Route("/api/apps/{apk}/generate-spec", api_generate_spec, methods=["POST"]),
        Route("/api/apps/{apk}/guidance", api_update_guidance, methods=["PUT"]),
        Route("/api/apps/{apk}/walkthrough/start", api_walkthrough_start, methods=["POST"]),
        Route("/api/apps/{apk}/walkthrough/status", api_walkthrough_status, methods=["GET"]),
        Route("/api/apps/{apk}/walkthrough/stop", api_walkthrough_stop, methods=["POST"]),
        Route("/api/apps/{apk}/catalog", api_get_catalog, methods=["GET"]),
        Route("/api/apps/{apk}/review", api_save_review, methods=["POST"]),
        Route("/api/device/status", api_device_status, methods=["GET"]),
        Route("/api/artifacts", api_get_artifact, methods=["GET"]),
        Route("/api/artifacts", api_put_artifact, methods=["PUT"]),
        Route("/api/runs", api_list_runs, methods=["GET"]),
        Route("/api/runs", api_start_run, methods=["POST"]),
        Route("/api/runs/{run_id}", api_get_run, methods=["GET"]),
        Route("/api/runs/{run_id}/stream", api_stream_run, methods=["GET"]),
        Route("/api/runs/{run_id}/input", api_run_input, methods=["POST"]),
        Route("/api/runs/{run_id}/cancel", api_run_cancel, methods=["POST"]),
    ]

    return Starlette(debug=False, routes=routes)
