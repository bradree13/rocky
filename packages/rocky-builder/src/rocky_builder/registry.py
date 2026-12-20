"""Atomic MCP client registration (`~/.gemini/config/mcp_config.json`)."""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

from rocky_core.library_loader import find_repo_root
from rocky_core.pool import find_adb_binary

DEFAULT_MCP_CONFIG_PATH = Path.home() / ".gemini" / "config" / "mcp_config.json"


def register_bridge_in_mcp_config(
    *,
    server_name: str,
    slug: str,
    mcp_config_path: Path = DEFAULT_MCP_CONFIG_PATH,
    repo_root: Path | None = None,
    device_serial: str | None = None,
) -> tuple[Path, Path | None]:
    """Register `rocky serve <slug>` in mcp_config.json with an atomic timestamped backup."""
    cfg_path = mcp_config_path.expanduser()
    root = find_repo_root(repo_root)
    uv_bin = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")
    adb_bin = find_adb_binary()

    backup_path: Path | None = None
    data: dict[str, Any] = {"mcpServers": {}}
    if cfg_path.is_file():
        ts = int(time.time())
        backup_path = cfg_path.with_name(f"{cfg_path.name}.bak.{ts}")
        shutil.copy2(cfg_path, backup_path)
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
        if not isinstance(data.get("mcpServers"), dict):
            data["mcpServers"] = {}

    env: dict[str, str] = {"ADBUTILS_ADB_PATH": adb_bin}
    if device_serial:
        env["ANDROID_SERIAL"] = device_serial

    data["mcpServers"][server_name] = {
        "command": uv_bin,
        "args": ["--directory", str(root), "run", "rocky", "serve", slug],
        "env": env,
    }

    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cfg_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, cfg_path)
    return cfg_path, backup_path
