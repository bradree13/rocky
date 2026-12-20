"""Static AST, Selector Grounding, Form-Factor & MCP Flat-Schema Validator (Pre-Test Gate)."""

from __future__ import annotations

import ast
import asyncio
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml
from pydantic import BaseModel, Field
from rocky_core.device import parse_hierarchy
from rocky_core.gateway import _instantiate_bridge
from rocky_core.library_loader import BridgeSpec, DiscoveredBridge
from rocky_core.mcp_app import validate_flat_tool_schema


class ValidationViolation(BaseModel):
    rule: str
    file: str
    line: int = 0
    message: str


class ValidationReport(BaseModel):
    passed: bool
    violations: list[ValidationViolation] = Field(default_factory=list)
    total_python_loc: int = 0
    tools_validated: int = 0


def _collect_xml_resource_ids(fixtures_dir: Path) -> set[str]:
    rids: set[str] = set()
    if not fixtures_dir.is_dir():
        return rids
    for xf in fixtures_dir.glob("*.xml"):
        try:
            nodes = parse_hierarchy(xf.read_text(encoding="utf-8"))
        except ET.ParseError:
            continue
        for n in nodes:
            if n.resource_id:
                rids.add(n.resource_id.lower())
            if n.short_id:
                rids.add(n.short_id.lower())
    return rids


def _is_bounds_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "bounds":
        return True
    if isinstance(node, ast.Attribute) and node.attr in {"width", "height"}:
        return True
    return False


def _numeric_const(node: ast.AST) -> float | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    return None


class StaticBridgeValidator:
    """Enforces Rocky Bridge's 6 hard engineering guarantees on every generated bridge."""

    def validate_directory(
        self,
        bridge_dir: Path,
        *,
        check_mcp_schemas: bool = True,
        max_loc: int = 1200,
    ) -> ValidationReport:
        violations: list[ValidationViolation] = []
        spec_path = bridge_dir / "spec.yaml"
        if not spec_path.is_file():
            return ValidationReport(
                passed=False,
                violations=[
                    ValidationViolation(
                        rule="MISSING_SPEC",
                        file="spec.yaml",
                        message="Bridge directory is missing spec.yaml.",
                    )
                ],
            )

        raw_spec = yaml.safe_load(spec_path.read_text(encoding="utf-8")) or {}
        spec = BridgeSpec.model_validate(raw_spec)
        xml_rids = _collect_xml_resource_ids(bridge_dir / "tests" / "fixtures")

        # 1. Selector Grounding in spec.yaml against captured XML fixtures
        if xml_rids:
            for scr_id, scr_cfg in (raw_spec.get("screens") or {}).items():
                for sel in scr_cfg.get("fingerprint_selectors") or []:
                    rid = sel.get("resource_id") if isinstance(sel, dict) else None
                    if rid and str(rid).lower() not in xml_rids:
                        violations.append(
                            ValidationViolation(
                                rule="HALLUCINATED_SELECTOR",
                                file="spec.yaml",
                                message=f"Screen '{scr_id}' references resource_id {rid!r} absent from captured XML fixtures.",
                            )
                        )

        # 2. AST validation across all Python files (excluding tests/)
        total_loc = 0
        py_files = [
            p
            for p in sorted(bridge_dir.rglob("*.py"))
            if "tests" not in p.relative_to(bridge_dir).parts
        ]
        for py_file in py_files:
            rel = str(py_file.relative_to(bridge_dir))
            source = py_file.read_text(encoding="utf-8")
            total_loc += len(source.splitlines())
            try:
                tree = ast.parse(source, filename=rel)
            except SyntaxError as exc:
                violations.append(
                    ValidationViolation(
                        rule="SYNTAX_ERROR",
                        file=rel,
                        line=exc.lineno or 0,
                        message=str(exc),
                    )
                )
                continue

            self._check_ast(tree, rel=rel, xml_rids=xml_rids, violations=violations)

        if total_loc > max_loc:
            violations.append(
                ValidationViolation(
                    rule="LOC_BUDGET_EXCEEDED",
                    file=".",
                    message=f"Generated bridge Python LOC ({total_loc}) exceeds budget ({max_loc}).",
                )
            )

        # 3. Check list_with_detail & write-tool safety contracts in spec.yaml / code
        features_file = bridge_dir / "flows" / "features.py"
        features_src = features_file.read_text(encoding="utf-8") if features_file.is_file() else ""
        for tspec in raw_spec.get("tool_specs") or []:
            if not isinstance(tspec, dict):
                continue
            if tspec.get("detail_identity_check") and features_src and "open_detail_verified" not in features_src:
                violations.append(
                    ValidationViolation(
                        rule="MISSING_DETAIL_IDENTITY_CHECK",
                        file="flows/features.py",
                        message=f"Tool '{tspec.get('name')}' requires open_detail_verified() identity verification.",
                    )
                )
            if tspec.get("mode") == "write" and features_src:
                fn_name = f"def {tspec.get('name')}_flow("
                if fn_name in features_src and "confirm: bool = False" not in features_src:
                    violations.append(
                        ValidationViolation(
                            rule="MISSING_WRITE_CONFIRM_GUARD",
                            file="flows/features.py",
                            message=f"Write tool '{tspec.get('name')}' must enforce `confirm: bool = False`.",
                        )
                    )

        # 4. Runtime MCP Flat-Schema Validation
        tools_validated = 0
        if check_mcp_schemas and not any(v.rule == "SYNTAX_ERROR" for v in violations):
            try:
                bridge = DiscoveredBridge(spec=spec, directory=bridge_dir, source="user_overlay")
                app_obj = _instantiate_bridge(bridge)
                mcp_srv = app_obj.mcp if hasattr(app_obj, "mcp") else app_obj
                tools = asyncio.run(mcp_srv.list_tools())
                tools_validated = len(tools)
                for tool in tools:
                    schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", {})
                    for issue in validate_flat_tool_schema(schema, tool_name=tool.name):
                        violations.append(
                            ValidationViolation(
                                rule="COMPLEX_MCP_SCHEMA",
                                file="bridge.py",
                                message=issue,
                            )
                        )
            except Exception as exc:
                violations.append(
                    ValidationViolation(
                        rule="MCP_LOAD_ERROR",
                        file="bridge.py",
                        message=f"Failed to load bridge into MCPServer: {exc}",
                    )
                )

        return ValidationReport(
            passed=len(violations) == 0,
            violations=violations,
            total_python_loc=total_loc,
            tools_validated=tools_validated,
        )

    def _check_ast(
        self,
        tree: ast.AST,
        *,
        rel: str,
        xml_rids: set[str],
        violations: list[ValidationViolation],
    ) -> None:
        for node in ast.walk(tree):
            # Rule A: Zero print() or stdout writes (MCP stdio transport hygiene)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                violations.append(
                    ValidationViolation(
                        rule="STDOUT_POLLUTION",
                        file=rel,
                        line=node.lineno,
                        message="Direct print() call forbidden in MCP server code; use logging (stderr).",
                    )
                )
            if isinstance(node, ast.Attribute) and node.attr == "stdout":
                violations.append(
                    ValidationViolation(
                        rule="STDOUT_POLLUTION",
                        file=rel,
                        line=node.lineno,
                        message="Direct sys.stdout reference forbidden in MCP server code.",
                    )
                )

            # Rule B: Forbidden Android 17 crash-prone d.info access
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "info"
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == "d"
            ):
                violations.append(
                    ValidationViolation(
                        rule="FORBIDDEN_D_INFO",
                        file=rel,
                        line=node.lineno,
                        message="Calling device.d.info crashes on Android 17; use rocky-core dumpsys methods.",
                    )
                )

            # Rule C: Reject com.android.systemui-only filtering
            if isinstance(node, ast.Compare):
                for side in (node.left, *node.comparators):
                    if isinstance(side, ast.Constant) and side.value == "com.android.systemui":
                        violations.append(
                            ValidationViolation(
                                rule="SYSTEMUI_ONLY_FILTER",
                                file=rel,
                                line=node.lineno,
                                message="Direct 'com.android.systemui' filtering misses Android 16 launcher taskbars; use app_nodes() / filter_non_system_nodes().",
                            )
                        )

                # Rule D: Reject hardcoded pixel viewport constants (>= 150) compared to bounds/width/height
                sides = [node.left, *node.comparators]
                if any(_is_bounds_expr(s) for s in sides):
                    for s in sides:
                        val = _numeric_const(s)
                        if val is not None and val >= 150:
                            violations.append(
                                ValidationViolation(
                                    rule="HARDCODED_PIXEL_BOUND",
                                    file=rel,
                                    line=node.lineno,
                                    message=(
                                        f"Hardcoded pixel bound ({int(val)}) compared to node bounds/size; "
                                        "use rocky_core.viewport.ViewportMetrics instead."
                                    ),
                                )
                            )

            # Rule E: Selector grounding inside Locator(resource_id="...") calls in selectors.py
            if (
                xml_rids
                and rel == "selectors.py"
                and isinstance(node, ast.Dict)
            ):
                for k, v in zip(node.keys, node.values):
                    if (
                        isinstance(k, ast.Constant)
                        and k.value == "resource_id"
                        and isinstance(v, ast.Constant)
                        and isinstance(v.value, str)
                        and v.value.lower() not in xml_rids
                    ):
                        violations.append(
                            ValidationViolation(
                                rule="HALLUCINATED_SELECTOR",
                                file=rel,
                                line=node.lineno,
                                message=f"selectors.py references resource_id {v.value!r} not found in captured XML fixtures.",
                            )
                        )
