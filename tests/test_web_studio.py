"""End-to-end tests for Rocky Studio Web App (`rocky_builder.web.server`)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest
from rocky_builder.discovery.models import FeatureCandidate, FeatureCatalog
from rocky_builder.web.server import create_web_app
from rocky_core.library_loader import find_repo_library_dir


async def _asgi_request(
    app,
    method: str,
    path: str,
    *,
    query: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    raw_body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    qs = urlencode(query or {}).encode("utf-8")
    headers = [(b"host", b"testserver")]
    if json_body is not None:
        headers.append((b"content-type", b"application/json"))
        headers.append((b"content-length", str(len(raw_body)).encode("utf-8")))

    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": raw_body, "more_body": False}
        return {"type": "http.disconnect"}

    status_code = 500
    resp_headers: dict[str, str] = {}
    body_parts: list[bytes] = []

    async def send(msg: dict[str, Any]) -> None:
        nonlocal status_code
        if msg["type"] == "http.response.start":
            status_code = int(msg["status"])
            for k, v in msg.get("headers", []):
                resp_headers[k.decode("latin1").lower()] = v.decode("latin1")
        elif msg["type"] == "http.response.body":
            body_parts.append(msg.get("body", b""))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": qs,
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }
    await app(scope, receive, send)
    return status_code, resp_headers, b"".join(body_parts)


@pytest.mark.asyncio
async def test_web_studio_serves_ui_and_introspects_registered_bridges(tmp_path: Path) -> None:
    repo_root = find_repo_library_dir().parent
    app = create_web_app(
        repo_root=repo_root,
        policies_path=tmp_path / "policies.yaml",
        config_path=tmp_path / "config.yaml",
    )

    status, headers, body = await _asgi_request(app, "GET", "/")
    assert status == 200
    assert "text/html" in headers.get("content-type", "")
    assert b"Rocky Studio" in body

    status, _, body = await _asgi_request(app, "GET", "/api/bridges")
    assert status == 200
    data = json.loads(body)
    bridges = data["bridges"]
    assert any(b["mcp_name"] == "formhealth" for b in bridges)
    fh = next(b for b in bridges if b["mcp_name"] == "formhealth")
    tool_names = {t["name"] for t in fh["tools"]}
    assert "get_device_status" in tool_names
    assert "list_medications" in tool_names
    assert "approve_pending_action" in tool_names
    assert fh["tool_count"] >= 20


@pytest.mark.asyncio
async def test_web_studio_onboard_edit_markdown_security_and_generate_spec(tmp_path: Path) -> None:
    repo_root = tmp_path / "rocky-repo"
    (repo_root / "library").mkdir(parents=True)
    (repo_root / ".rocky-work").mkdir(parents=True)

    app = create_web_app(
        repo_root=repo_root,
        library_dir=repo_root / "library",
        work_root=repo_root / ".rocky-work",
        policies_path=tmp_path / "policies.yaml",
        config_path=tmp_path / "config.yaml",
    )

    # 1. Onboard a new application
    status, _, body = await _asgi_request(
        app,
        "POST",
        "/api/apps/onboard",
        json_body={
            "apk_package": "com.acme.health",
            "mcp_name": "acme-health",
            "app_description": "Acme Health portal",
            "desired_features": "View medications, Send message",
            "create_starter_login": True,
        },
    )
    assert status == 200
    onboard_data = json.loads(body)
    assert onboard_data["mcp_name"] == "acme-health"

    # 2. Apps overview shows all 5 phases with artifact links
    status, _, body = await _asgi_request(app, "GET", "/api/apps")
    assert status == 200
    apps = json.loads(body)["apps"]
    assert len(apps) == 1
    acme = apps[0]
    assert acme["apk_package"] == "com.acme.health"
    assert len(acme["phases"]) == 5
    assert acme["phases"][1]["status"] == "completed"  # starter login.md created

    # 3. Read & edit Markdown artifact (`login.md`)
    rel_login = ".rocky-work/com.acme.health/login.md"
    status, _, body = await _asgi_request(app, "GET", "/api/artifacts", query={"path": rel_login})
    assert status == 200
    art = json.loads(body)
    assert art["editable"] is True
    assert "com.acme.health" in art["content"]

    updated_md = art["content"] + "\n3. Tap Home tab.\n"
    status, _, body = await _asgi_request(
        app,
        "PUT",
        "/api/artifacts",
        json_body={"path": rel_login, "content": updated_md},
    )
    assert status == 200
    assert (repo_root / rel_login).read_text(encoding="utf-8") == updated_md

    # 4. Path traversal & non-Markdown edits MUST be rejected
    status, _, _ = await _asgi_request(app, "GET", "/api/artifacts", query={"path": "../../etc/passwd"})
    assert status == 403
    status, _, _ = await _asgi_request(
        app,
        "PUT",
        "/api/artifacts",
        json_body={"path": ".rocky-work/com.acme.health/evil.py", "content": "print(1)"},
    )
    assert status == 400

    # 5. Generate mcp_spec.md from discovery catalog.json
    cat = FeatureCatalog(
        package_name="com.acme.health",
        mcp_name="acme-health",
        app_label="Acme Health",
        features=[
            FeatureCandidate(
                feature_id="list_medications",
                title="View Medications",
                description="List active prescriptions.",
                bucket="tier1_read",
                runtime_tier="tier1_safe",
                nav_path=["Home", "Medications"],
                anchor_ids=["tab-meds"],
            ),
            FeatureCandidate(
                feature_id="send_message",
                title="Send Message",
                description="Send a message to care team.",
                bucket="tier2_commit",
                runtime_tier="tier2_gated",
                nav_path=["Home", "Messages"],
                anchor_ids=["btn-send"],
                boundary_label="Send",
            ),
        ],
    )
    cat.save(repo_root / ".rocky-work" / "com.acme.health" / "discovery" / "catalog.json")

    status, _, body = await _asgi_request(app, "POST", "/api/apps/com.acme.health/generate-spec")
    assert status == 200
    gen = json.loads(body)
    assert gen["tier1_count"] == 1
    assert gen["tier2_count"] == 1
    assert (repo_root / gen["rel_path"]).is_file()

    # 6. Policy update API persists cleanly
    status, _, body = await _asgi_request(
        app,
        "POST",
        "/api/policy",
        json_body={
            "apk_package": "com.acme.health",
            "feature_id": "send_message",
            "mode": "require_approval_prior",
            "max_executions_per_day": 3,
        },
    )
    assert status == 200
    assert json.loads(body)["ok"] is True


@pytest.mark.asyncio
async def test_web_studio_live_phase_runner_executes_build(tmp_path: Path) -> None:
    repo_root = find_repo_library_dir().parent
    lib_dir = tmp_path / "library"
    work_root = tmp_path / ".rocky-work"
    apk = "com.demo.studio"
    (work_root / apk).mkdir(parents=True)

    # Write a minimal valid mcp_spec.md
    (work_root / apk / "mcp_spec.md").write_text(
        "---\n"
        "schema_version: '2.2'\n"
        f"apk_package: {apk}\n"
        "mcp_server_name: demo-studio\n"
        "app_label: Demo Studio\n"
        "login_playbook: login.md\n"
        "---\n\n"
        "# Demo Studio — MCP Spec\n\n"
        "## 1. Auto-Approved for Agent Control\n\n"
        "### `get_summary` — View Summary\n"
        "- **Description:** Read home summary.\n"
        "- **Capability Type:** `tier1_read` (Safe Read)\n"
        "- **Agent Permission:** `auto_approved` (approval_timing: `none`)\n"
        "- **Navigation Path:** Home\n",
        encoding="utf-8",
    )

    app = create_web_app(
        repo_root=repo_root,
        library_dir=lib_dir,
        work_root=work_root,
        policies_path=tmp_path / "policies.yaml",
        config_path=tmp_path / "config.yaml",
    )

    status, _, body = await _asgi_request(
        app,
        "POST",
        "/api/runs",
        json_body={
            "apk_package": apk,
            "mcp_name": "demo-studio",
            "phase": "build",
            "options": {"no_agent": True},
        },
    )
    assert status == 202
    run_id = json.loads(body)["run_id"]

    # Wait up to 25s for the live build subprocess to complete
    final: dict[str, Any] = {}
    for _ in range(100):
        await asyncio.sleep(0.25)
        st, _, b = await _asgi_request(app, "GET", f"/api/runs/{run_id}")
        assert st == 200
        final = json.loads(b)
        if final["status"] != "running":
            break

    assert final["status"] == "succeeded", final.get("output", "")
    assert (lib_dir / "demo-studio" / "bridge.py").is_file()


@pytest.mark.asyncio
async def test_web_studio_native_phase2_guidance_and_phase3_interactive_review(tmp_path: Path) -> None:
    repo_root = tmp_path / "rocky-repo"
    (repo_root / "library").mkdir(parents=True)
    (repo_root / ".rocky-work" / "com.test.portal" / "discovery").mkdir(parents=True)

    app = create_web_app(
        repo_root=repo_root,
        library_dir=repo_root / "library",
        work_root=repo_root / ".rocky-work",
        policies_path=tmp_path / "policies.yaml",
        config_path=tmp_path / "config.yaml",
    )

    # Phase 2 native guidance save
    st, _, body = await _asgi_request(
        app,
        "PUT",
        "/api/apps/com.test.portal/guidance",
        json_body={
            "app_description": "Patient care portal",
            "desired_features": "View labs, Request refills, Send message",
        },
    )
    assert st == 200
    assert "Patient care portal" in (repo_root / ".rocky-work/com.test.portal/discovery/guidance.md").read_text(encoding="utf-8")

    # Seed catalog.json from discovery
    cat = FeatureCatalog(
        package_name="com.test.portal",
        mcp_name="test-portal",
        app_label="Test Portal",
        features=[
            FeatureCandidate(
                feature_id="view_labs",
                title="View Labs",
                description="Read lab results.",
                bucket="tier1_read",
                runtime_tier="tier1_safe",
                nav_path=["Home", "Labs"],
            ),
            FeatureCandidate(
                feature_id="send_message",
                title="Send Message",
                description="Send care message.",
                bucket="tier2_commit",
                runtime_tier="tier2_gated",
                nav_path=["Home", "Messages"],
                boundary_label="Send",
            ),
            FeatureCandidate(
                feature_id="delete_account",
                title="Delete Account",
                description="Permanently delete account.",
                bucket="tier2_commit",
                runtime_tier="tier2_gated",
                boundary_label="Delete",
            ),
        ],
    )
    cat.save(repo_root / ".rocky-work/com.test.portal/discovery/catalog.json")

    # Phase 3 catalog fetch
    st, _, body = await _asgi_request(app, "GET", "/api/apps/com.test.portal/catalog")
    assert st == 200
    cat_resp = json.loads(body)
    assert cat_resp["has_catalog"] is True
    assert len(cat_resp["features"]) == 3

    # Phase 3 interactive review save with Auto-Approved + Pre-Approved limits + Forbidden
    st, _, body = await _asgi_request(
        app,
        "POST",
        "/api/apps/com.test.portal/review",
        json_body={
            "mcp_name": "test-portal",
            "app_label": "Test Portal",
            "features": [
                {**cat_resp["features"][0], "permission_mode": "auto_approved", "include": True},
                {
                    **cat_resp["features"][1],
                    "permission_mode": "require_approval_prior",
                    "max_executions_per_day": 2,
                    "allowed_recipients": ["Support"],
                    "include": True,
                },
                {**cat_resp["features"][2], "permission_mode": "forbidden", "include": True},
            ],
        },
    )
    assert st == 200
    rev = json.loads(body)
    assert rev["tier1_count"] == 1
    assert rev["tier2_count"] == 1
    assert rev["forbidden_count"] == 1

    spec_text = (repo_root / ".rocky-work/com.test.portal/mcp_spec.md").read_text(encoding="utf-8")
    assert "view_labs" in spec_text
    assert "send_message" in spec_text
    assert "delete_account" in spec_text


def test_web_studio_index_html_js_syntax_valid() -> None:
    import re
    import shutil
    import subprocess
    import tempfile

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node not installed")
    html_path = (
        find_repo_library_dir().parent
        / "packages"
        / "rocky-builder"
        / "src"
        / "rocky_builder"
        / "web"
        / "static"
        / "index.html"
    )
    html = html_path.read_text(encoding="utf-8")
    m = re.search(r"<script>([\s\S]*?)</script>", html)
    assert m is not None
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
        tf.write(m.group(1))
        tmp_js = Path(tf.name)
    try:
        res = subprocess.run([node_bin, "--check", str(tmp_js)], capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"JS syntax error in index.html:\n{res.stderr}"
    finally:
        tmp_js.unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_web_studio_serves_mountain_logo_and_favicon(tmp_path: Path) -> None:
    repo_root = find_repo_library_dir().parent
    app = create_web_app(
        repo_root=repo_root,
        policies_path=tmp_path / "policies.yaml",
        config_path=tmp_path / "config.yaml",
    )

    status, _, body = await _asgi_request(app, "GET", "/")
    assert status == 200
    html = body.decode("utf-8")
    assert '<div class="brand-badge">R</div>' not in html
    assert 'aria-label="Rocky Studio logo"' in html
    assert '<link rel="icon" type="image/svg+xml"' in html
    assert 'href="/favicon.svg"' in html

    for asset_path in ("/favicon.svg", "/favicon.ico", "/static/rocky-logo.svg"):
        st, hdrs, svg_bytes = await _asgi_request(app, "GET", asset_path)
        assert st == 200, f"{asset_path} returned {st}"
        assert "image/svg+xml" in hdrs.get("content-type", "")
        assert b"<svg" in svg_bytes
        assert b"<polygon" in svg_bytes
