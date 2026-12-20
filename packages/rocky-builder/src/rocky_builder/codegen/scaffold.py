"""Deterministic Jinja2 bridge generator writing clean <850 LOC packages into rocky/library/."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from rocky_core.library_loader import find_repo_root, rebuild_library_index
from rocky_core.profiles import DEFAULT_USER_LIBRARY_DIR

from ..auth_interview import AuthCaptureSpec
from ..explorer.graph import AppGraph
from ..planner.spec import GeneratedToolSpec, compile_bridge_spec, dump_spec_yaml

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


@dataclass(frozen=True)
class GeneratedBridgeArtifact:
    slug: str
    bridge_dir: Path
    spec_path: Path
    files_written: list[Path]
    total_python_loc: int


def generate_bridge(
    *,
    slug: str,
    mcp_server_name: str,
    graph: AppGraph,
    auth: AuthCaptureSpec | None,
    selected_tools: list[GeneratedToolSpec],
    source_work_dir: Path | None = None,
    target_dir: Path | None = None,
    private_overlay: bool = False,
    manifest_only: bool = False,
    repo_root: Path | None = None,
    update_index: bool = True,
) -> GeneratedBridgeArtifact:
    """Compile `spec.yaml` and render a complete, grounded bridge package."""
    root = find_repo_root(repo_root)
    if target_dir is not None:
        bridge_dir = target_dir
    elif private_overlay:
        bridge_dir = DEFAULT_USER_LIBRARY_DIR.expanduser() / slug
    else:
        bridge_dir = root / "library" / slug

    bridge_dir.mkdir(parents=True, exist_ok=True)
    fixtures_dst = bridge_dir / "tests" / "fixtures"
    fixtures_dst.mkdir(parents=True, exist_ok=True)

    # Copy redacted XML fixtures from Stage 3 exploration directory if provided
    copied_files: list[Path] = []
    if source_work_dir is not None:
        src_fixtures = source_work_dir / "fixtures"
        if src_fixtures.is_dir():
            for xf in sorted(src_fixtures.glob("*.xml")):
                dst_f = fixtures_dst / xf.name
                shutil.copy2(xf, dst_f)
                copied_files.append(dst_f)

    spec_dict = compile_bridge_spec(
        slug=slug,
        mcp_server_name=mcp_server_name,
        graph=graph,
        auth=auth,
        selected_tools=selected_tools,
        manifest_only=manifest_only,
    )
    spec_path = bridge_dir / "spec.yaml"
    spec_path.write_text(dump_spec_yaml(spec_dict), encoding="utf-8")
    files_written = [spec_path, *copied_files]

    total_loc = 0
    if not manifest_only:
        flows_dir = bridge_dir / "flows"
        flows_dir.mkdir(parents=True, exist_ok=True)

        env = Environment(
            loader=FileSystemLoader(str(TEMPLATES_DIR)),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        env.filters['pyrepr'] = repr

        otp_kind_raw = spec_dict.get("otp_kind", "none")
        preferred_otp_kind = otp_kind_raw if otp_kind_raw in {"email", "sms"} else "none"
        screen_selectors = {
            scr_id: cfg.get("fingerprint_selectors", [])
            for scr_id, cfg in (spec_dict.get("screens") or {}).items()
        }
        auth_shell_selectors = (spec_dict.get("auth") or {}).get("authenticated_shell_selectors", [])

        template_tools = []
        for ts in selected_tools:
            d = ts.model_dump()
            d["entry_steps_raw"] = [st.model_dump(exclude_none=True) for st in ts.entry_steps]
            template_tools.append(d)

        ctx = {
            "slug": slug,
            "display_name": graph.app_label,
            "mcp_server_name": mcp_server_name,
            "package_name": graph.package_name,
            "entry_intent_url": spec_dict.get("entry_intent_url"),
            "env_prefix": spec_dict["env_prefix"],
            "preferred_otp_kind": preferred_otp_kind,
            "requires_webview_nudge": bool(spec_dict.get("requires_webview_nudge")),
            "description": spec_dict["description"],
            "screen_selectors": screen_selectors,
            "auth_shell_selectors": auth_shell_selectors,
            "tool_specs": template_tools,
        }

        render_map = {
            "__init__.py": f'"""{graph.app_label} Rocky Bridge."""\n',
            "flows/__init__.py": f'"""{graph.app_label} flows."""\n',
            "config.py": env.get_template("config.py.j2").render(**ctx) + "\n",
            "models.py": env.get_template("models.py.j2").render(**ctx) + "\n",
            "selectors.py": env.get_template("selectors.py.j2").render(**ctx) + "\n",
            "flows/common.py": env.get_template("flows_common.py.j2").render(**ctx) + "\n",
            "flows/features.py": env.get_template("flows_features.py.j2").render(**ctx) + "\n",
            "bridge.py": env.get_template("bridge.py.j2").render(**ctx) + "\n",
        }
        for rel_path, content in render_map.items():
            out_p = bridge_dir / rel_path
            out_p.write_text(content, encoding="utf-8")
            files_written.append(out_p)
            total_loc += len(content.splitlines())

    if update_index and not private_overlay and target_dir is None:
        rebuild_library_index(repo_root=root)

    return GeneratedBridgeArtifact(
        slug=slug,
        bridge_dir=bridge_dir,
        spec_path=spec_path,
        files_written=files_written,
        total_python_loc=total_loc,
    )
