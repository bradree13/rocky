"""Discovers and loads Android app bridges from rocky/library/ and ~/.config/rocky/library/."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from .profiles import DEFAULT_USER_LIBRARY_DIR


class BridgeSpec(BaseModel):
    """Declarative metadata loaded from library/<slug>/spec.yaml."""

    schema_version: str = "1.0"
    slug: str
    display_name: str
    mcp_server_name: str
    package_name: str
    ui_stack: Literal[
        "native_android",
        "jetpack_compose",
        "react_native",
        "webview_hybrid",
        "flutter",
        "hybrid",
    ] = "hybrid"
    auth_archetype: Literal[
        "pre_authenticated",
        "email_password",
        "email_password_otp",
        "passwordless_otp",
        "subapp_or_deeplink_profile_otp",
        "sso_or_manual_hitl",
    ] = "pre_authenticated"
    otp_kind: Literal["none", "email", "sms", "totp"] = "none"
    entry_intent_url: str | None = None
    requires_webview_nudge: bool = False
    patterns: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    plugin_module: str | None = "bridge.py"
    env_prefix: str | None = None
    status: Literal["production", "beta", "experimental"] = "production"
    description: str = ""


class DiscoveredBridge(BaseModel):
    spec: BridgeSpec
    directory: Path
    source: Literal["builtin", "user_overlay"]


def find_repo_root(start: Path | None = None) -> Path:
    """Locate the rocky monorepo root containing `library/`."""
    candidates = [
        start,
        Path.cwd(),
        Path(__file__).resolve().parents[4],
    ]
    for cand in candidates:
        if cand is None:
            continue
        cur = cand.resolve()
        for parent in (cur, *cur.parents):
            if (parent / "library").is_dir() and (parent / "pyproject.toml").is_file():
                return parent
    return Path(__file__).resolve().parents[4]


def discover_bridges(
    *,
    repo_root: Path | None = None,
    user_library_dir: Path | None = None,
) -> dict[str, DiscoveredBridge]:
    """Scan rocky/library/ and ~/.config/rocky/library/ for spec.yaml manifests."""
    root = find_repo_root(repo_root)
    builtin_dir = root / "library"
    overlay_dir = (user_library_dir or DEFAULT_USER_LIBRARY_DIR).expanduser()

    discovered: dict[str, DiscoveredBridge] = {}
    for source, base in (("builtin", builtin_dir), ("user_overlay", overlay_dir)):
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            if not child.is_dir():
                continue
            spec_file = child / "spec.yaml"
            if not spec_file.is_file():
                continue
            raw = yaml.safe_load(spec_file.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                continue
            spec = BridgeSpec.model_validate(raw)
            discovered[spec.slug] = DiscoveredBridge(
                spec=spec,
                directory=child,
                source=source,  # type: ignore[arg-type]
            )
    return discovered


def rebuild_library_index(repo_root: Path | None = None) -> Path:
    """Regenerate rocky/library/index.yaml from all built-in bridge spec.yaml files."""
    root = find_repo_root(repo_root)
    bridges = discover_bridges(repo_root=root, user_library_dir=Path("/nonexistent"))
    index_data: dict[str, Any] = {
        "schema_version": "1.0",
        "bridges": [
            {
                "slug": b.spec.slug,
                "display_name": b.spec.display_name,
                "mcp_server_name": b.spec.mcp_server_name,
                "package_name": b.spec.package_name,
                "ui_stack": b.spec.ui_stack,
                "auth_archetype": b.spec.auth_archetype,
                "otp_kind": b.spec.otp_kind,
                "patterns": b.spec.patterns,
                "tools": b.spec.tools,
                "status": b.spec.status,
            }
            for b in bridges.values()
        ],
    }
    index_path = root / "library" / "index.yaml"
    index_path.write_text(
        yaml.safe_dump(index_data, sort_keys=False, allow_unicode=False),
        encoding="utf-8",
    )
    return index_path


def ensure_bridge_package(bridge: DiscoveredBridge) -> str:
    """Register an isolated `rocky_lib.<slug_ident>` package so bridges never collide in sys.modules."""
    if "rocky_lib" not in sys.modules:
        root_pkg = ModuleType("rocky_lib")
        root_pkg.__path__ = []  # type: ignore[attr-defined]
        sys.modules["rocky_lib"] = root_pkg

    pkg_ident = bridge.spec.slug.replace("-", "_")
    full_pkg = f"rocky_lib.{pkg_ident}"
    if full_pkg not in sys.modules:
        pkg = ModuleType(full_pkg)
        pkg.__path__ = [str(bridge.directory)]  # type: ignore[attr-defined]
        pkg.__package__ = full_pkg
        sys.modules[full_pkg] = pkg
    return full_pkg


def load_bridge_module(bridge: DiscoveredBridge) -> ModuleType:
    """Dynamically load a library bridge's Python entrypoint under `rocky_lib.<slug>.bridge`."""
    if not bridge.spec.plugin_module:
        raise RuntimeError(f"Bridge '{bridge.spec.slug}' has no plugin_module defined.")
    entry_path = bridge.directory / bridge.spec.plugin_module
    if not entry_path.is_file():
        raise FileNotFoundError(f"Bridge entrypoint not found: {entry_path}")

    full_pkg = ensure_bridge_package(bridge)
    stem = entry_path.stem
    mod_name = f"{full_pkg}.{stem}"
    if mod_name in sys.modules:
        return sys.modules[mod_name]

    spec = importlib.util.spec_from_file_location(mod_name, entry_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load module spec from {entry_path}")
    module = importlib.util.module_from_spec(spec)
    module.__package__ = full_pkg
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module
