"""Static AST, Security, Hygiene, and MCP Flat-Schema Validator for generated Rocky Bridges."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from unittest.mock import MagicMock

from pydantic import BaseModel, Field
from rocky_core.library_loader import load_bridge_module
from rocky_core.mcp_app import validate_flat_tool_schema

from ..discovery.models import FeaturePlan

EMAIL_LEAK_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@(?!example\.(?:com|test|org|net)\b)[a-zA-Z0-9.-]+\.[A-Za-z]{2,}\b")
SYSTEM_PKG_RE = re.compile(r"com\.android\.(?:systemui|launcher3)|com\.google\.android\.apps\.nexuslauncher")


class ValidationIssue(BaseModel):
    code: str
    severity: str = "error"  # "error" | "warning"
    file: str
    line: int | None = None
    message: str


class ValidationReport(BaseModel):
    ok: bool
    bridge_dir: str
    total_loc: int = 0
    registered_tools: list[str] = Field(default_factory=list)
    issues: list[ValidationIssue] = Field(default_factory=list)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "error"]


def _is_int_literal(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool)


class StaticBridgeValidator:
    """Validates a generated bridge directory against all Rocky Bridge production invariants."""

    def __init__(self, *, max_loc: int = 1200) -> None:
        self.max_loc = max_loc

    def validate(self, bridge_dir: Path) -> ValidationReport:
        issues: list[ValidationIssue] = []
        py_files = sorted(
            p for p in bridge_dir.rglob("*.py") if "tests" not in p.relative_to(bridge_dir).parts
        )
        total_loc = 0

        for py_file in py_files:
            rel = str(py_file.relative_to(bridge_dir))
            src = py_file.read_text(encoding="utf-8")
            total_loc += len(src.splitlines())

            # 1. Syntax check
            try:
                tree = ast.parse(src, filename=rel)
            except SyntaxError as exc:
                issues.append(
                    ValidationIssue(
                        code="SYNTAX_ERROR",
                        file=rel,
                        line=exc.lineno,
                        message=f"Python syntax error: {exc.msg}",
                    )
                )
                continue

            # 2. AST checks: no stdout print(), no hardcoded pixel tap_xy/click/swipe
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    func_name = ""
                    if isinstance(node.func, ast.Name):
                        func_name = node.func.id
                    elif isinstance(node.func, ast.Attribute):
                        func_name = node.func.attr

                    # Rule: NO_STDOUT_PRINT (MCP stdio transport hygiene)
                    if func_name == "print":
                        has_stderr_kw = any(
                            kw.arg == "file" and "stderr" in ast.unparse(kw.value)
                            for kw in node.keywords
                        )
                        if not has_stderr_kw:
                            issues.append(
                                ValidationIssue(
                                    code="STDOUT_PRINT_FORBIDDEN",
                                    file=rel,
                                    line=getattr(node, "lineno", None),
                                    message="Bare print() corrupts MCP stdio JSON-RPC stream; use logger (stderr).",
                                )
                            )

                    # Rule: NO_HARDCODED_PIXELS
                    if func_name in ("tap_xy", "click"):
                        if len(node.args) >= 2 and _is_int_literal(node.args[0]) and _is_int_literal(node.args[1]):
                            issues.append(
                                ValidationIssue(
                                    code="HARDCODED_PIXELS",
                                    file=rel,
                                    line=getattr(node, "lineno", None),
                                    message=f"Hardcoded pixel coordinates in {func_name}() break cross-resolution tablets.",
                                )
                            )
                    if func_name == "swipe":
                        int_args = sum(1 for a in node.args[:4] if _is_int_literal(a))
                        if int_args >= 4:
                            issues.append(
                                ValidationIssue(
                                    code="HARDCODED_PIXELS",
                                    file=rel,
                                    line=getattr(node, "lineno", None),
                                    message="Hardcoded pixel swipe() coordinates; use ViewportMetrics or rocky_core.navigation.scroll_down().",
                                )
                            )

            # 3. No systemui / launcher hardcoding in bridge code
            if SYSTEM_PKG_RE.search(src):
                issues.append(
                    ValidationIssue(
                        code="SYSTEMUI_TARGETING",
                        file=rel,
                        message="Bridge code references Android systemui/launcher package directly; use rocky_core.viewport filters.",
                    )
                )

            # 4. No leaked personal emails
            if EMAIL_LEAK_RE.search(src):
                issues.append(
                    ValidationIssue(
                        code="LEAKED_PII",
                        file=rel,
                        message="Non-example email address detected in generated bridge source.",
                    )
                )

        # 5. LOC budget
        if total_loc > self.max_loc:
            issues.append(
                ValidationIssue(
                    code="LOC_BUDGET_EXCEEDED",
                    severity="warning",
                    file="bridge.py",
                    message=f"Bridge Python LOC ({total_loc}) exceeds thin-bridge target ({self.max_loc}).",
                )
            )

        # 6. Dynamic load + Flat MCP Schema check + ZERO Forbidden Tools check!
        registered_tools: list[str] = []
        forbidden_ids: set[str] = set()
        spec_md = bridge_dir / "spec.md"
        if spec_md.is_file():
            try:
                plan = FeaturePlan.load_markdown(spec_md)
                forbidden_ids = {f.feature_id for f in plan.forbidden_features}
            except Exception as exc:
                issues.append(
                    ValidationIssue(
                        code="INVALID_SPEC_MD",
                        file="spec.md",
                        message=f"Could not parse spec.md: {exc}",
                    )
                )

        if not any(i.code == "SYNTAX_ERROR" for i in issues) and (bridge_dir / "bridge.py").is_file():
            try:
                mod = load_bridge_module(bridge_dir)
                fake_dev = MagicMock()
                fake_dev.serial = "MOCK_SERIAL"
                fake_dev.resolved_serial.return_value = "MOCK_SERIAL"
                mcp_app = mod.create_bridge_app(device=fake_dev)

                # Inspect registered MCP tools via MCP 2.x `_tool_manager` or `list_tools()`
                tools_dict = {}
                tm = getattr(mcp_app.mcp, "_tool_manager", None)
                if tm is not None and hasattr(tm, "_tools"):
                    tools_dict = dict(tm._tools)
                has_tier2_file = (bridge_dir / "flows" / "tier2_gated.py").is_file()
                if has_tier2_file:
                    bridge_src = (bridge_dir / "bridge.py").read_text(encoding="utf-8")
                    if "ApprovalEngine" not in bridge_src or "approve_pending_action" not in tools_dict:
                        issues.append(
                            ValidationIssue(
                                code="TIER2_GATE_MISSING",
                                file="bridge.py",
                                message=(
                                    "Tier 2 bridge MUST enforce rocky_core.approval.ApprovalEngine and "
                                    "expose approve_pending_action server-side."
                                ),
                            )
                        )
                for tname, tobj in tools_dict.items():
                    registered_tools.append(tname)
                    if tname in forbidden_ids:
                        issues.append(
                            ValidationIssue(
                                code="FORBIDDEN_TOOL_EXPOSED",
                                file="bridge.py",
                                message=f"Forbidden feature '{tname}' MUST NOT be exposed as an MCP tool!",
                            )
                        )
                    schema = getattr(tobj, "parameters", None) or getattr(tobj, "input_schema", None)
                    if isinstance(schema, dict):
                        for err_msg in validate_flat_tool_schema(schema, tool_name=tname):
                            issues.append(
                                ValidationIssue(
                                    code="NON_FLAT_MCP_SCHEMA",
                                    file="bridge.py",
                                    message=err_msg,
                                )
                            )
            except Exception as exc:
                issues.append(
                    ValidationIssue(
                        code="BRIDGE_IMPORT_FAILED",
                        file="bridge.py",
                        message=f"Failed to load bridge app with mock device: {exc}",
                    )
                )

        ok = not any(i.severity == "error" for i in issues)
        return ValidationReport(
            ok=ok,
            bridge_dir=str(bridge_dir),
            total_loc=total_loc,
            registered_tools=sorted(registered_tools),
            issues=issues,
        )
