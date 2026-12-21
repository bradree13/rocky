"""Unified Rocky Bridge library registry (`library/index.yaml`) & dynamic bridge loader."""

from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from .secrets import DEFAULT_ROCKY_DIR

DEFAULT_USER_LIBRARY_DIR = DEFAULT_ROCKY_DIR / "library"


class LibraryBridgeEntry(BaseModel):
    """Metadata for a single registered MCP bridge inside `library/index.yaml`."""

    mcp_name: str
    apk_package: str
    app_label: str
    bridge_dir: str
    tier1_tool_count: int = 0
    tier2_tool_count: int = 0
    forbidden_count: int = 0
    status: str = "phase_a_ready"
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class LibraryIndex(BaseModel):
    """Root catalog of `rocky/library/index.yaml`."""

    schema_version: str = "2.2"
    bridges: dict[str, LibraryBridgeEntry] = Field(default_factory=dict)

    @classmethod
    def load(cls, index_path: Path) -> LibraryIndex:
        if not index_path.is_file():
            return cls()
        raw = yaml.safe_load(index_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return cls()
        return cls.model_validate(raw)

    def save(self, index_path: Path) -> Path:
        index_path.parent.mkdir(parents=True, exist_ok=True)
        index_path.write_text(
            yaml.safe_dump(
                self.model_dump(exclude_none=True),
                sort_keys=False,
                allow_unicode=False,
            ),
            encoding="utf-8",
        )
        return index_path


def find_repo_library_dir(start: Path | None = None) -> Path:
    """Locate `rocky/library/` relative to cwd or package install path."""
    cwd = (start or Path.cwd()).resolve()
    for base in (cwd, *cwd.parents):
        if (base / "library").is_dir() and (base / "packages" / "rocky-core").is_dir():
            return base / "library"
    # Fallback relative to this source file
    here = Path(__file__).resolve()
    for base in here.parents:
        if (base / "library").is_dir() and (base / "packages" / "rocky-core").is_dir():
            return base / "library"
    return cwd / "library"


def register_library_bridge(
    *,
    library_dir: Path,
    entry: LibraryBridgeEntry,
) -> Path:
    """Add or update a bridge entry in `library/index.yaml`."""
    index_path = library_dir / "index.yaml"
    idx = LibraryIndex.load(index_path)
    idx.bridges[entry.mcp_name] = entry
    return idx.save(index_path)


def list_library_bridges(library_dir: Path | None = None) -> list[LibraryBridgeEntry]:
    """Return all bridges registered in repo `library/` plus optional `~/.config/rocky/library/` overlay."""
    merged: dict[str, LibraryBridgeEntry] = {}
    repo_lib = library_dir or find_repo_library_dir()
    for lib_root in (repo_lib, DEFAULT_USER_LIBRARY_DIR):
        idx_path = lib_root / "index.yaml"
        if idx_path.is_file():
            idx = LibraryIndex.load(idx_path)
            for name, entry in idx.bridges.items():
                merged[name] = entry
    return [merged[k] for k in sorted(merged.keys())]


def resolve_bridge_dir(mcp_name_or_apk: str, library_dir: Path | None = None) -> Path | None:
    """Resolve the directory of a bridge by `mcp_name` or `apk_package`."""
    repo_lib = library_dir or find_repo_library_dir()
    for lib_root in (DEFAULT_USER_LIBRARY_DIR, repo_lib):
        direct = lib_root / mcp_name_or_apk
        if (direct / "bridge.py").is_file():
            return direct
        idx_path = lib_root / "index.yaml"
        if idx_path.is_file():
            idx = LibraryIndex.load(idx_path)
            for entry in idx.bridges.values():
                if entry.mcp_name == mcp_name_or_apk or entry.apk_package == mcp_name_or_apk:
                    cand = lib_root / entry.bridge_dir
                    if (cand / "bridge.py").is_file():
                        return cand
    return None


def load_bridge_module(bridge_dir: Path) -> Any:
    """Dynamically load `<bridge_dir>/bridge.py` with clean isolated module naming."""
    bridge_py = bridge_dir / "bridge.py"
    if not bridge_py.is_file():
        raise FileNotFoundError(f"No bridge.py found at {bridge_py}")

    parent_str = str(bridge_dir.parent.resolve())
    if parent_str not in sys.path:
        sys.path.insert(0, parent_str)

    pkg_mod_name = f"rocky_lib_{bridge_dir.name.replace('-', '_')}"
    # Purge any previously loaded modules for this bridge so edits/repairs reload cleanly
    for key in [k for k in list(sys.modules.keys()) if k == pkg_mod_name or k.startswith(f"{pkg_mod_name}.")]:
        del sys.modules[key]
    # Load as a proper package so relative imports (`.selectors`, `.flows.tier1_safe`) work cleanly!
    init_py = bridge_dir / "__init__.py"
    if init_py.is_file():
        pkg_spec = importlib.util.spec_from_file_location(
            pkg_mod_name,
            init_py,
            submodule_search_locations=[str(bridge_dir.resolve())],
        )
        if pkg_spec and pkg_spec.loader:
            pkg_mod = importlib.util.module_from_spec(pkg_spec)
            sys.modules[pkg_mod_name] = pkg_mod
            pkg_spec.loader.exec_module(pkg_mod)

    mod_name = f"{pkg_mod_name}.bridge"
    spec = importlib.util.spec_from_file_location(mod_name, bridge_py)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not create module spec for {bridge_py}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module
