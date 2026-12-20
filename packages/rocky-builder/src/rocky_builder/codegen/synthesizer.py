"""Optional XML-grounded Cloud LLM flow synthesizer (receives strictly PHI-redacted XML only)."""

from __future__ import annotations

from typing import Protocol

from ..explorer.graph import AppGraph
from ..planner.spec import GeneratedToolSpec


class LlmClient(Protocol):
    """Pluggable cloud LLM interface (Gemini / Claude / OpenAI-compatible)."""

    def complete(self, *, system_prompt: str, user_prompt: str) -> str: ...


SYSTEM_PROMPT = """You are Rocky Bridge's Android MCP flow synthesizer.
Hard constraints (enforced by AST validator):
1. NEVER hardcode pixel viewport bounds (e.g., bounds[1] <= 1810, width >= 600). Use rocky_core.viewport.ViewportMetrics.
2. NEVER filter only `com.android.systemui`. Always use rocky_core.viewport.app_nodes() or filter_non_system_nodes().
3. NEVER call device.d.info, print(), or write to sys.stdout.
4. ONLY reference resource_ids present verbatim in the provided redacted XML fixtures.
5. Every list-to-detail tool MUST use rocky_core.pagination.open_detail_verified().
6. Every write tool MUST enforce `confirm: bool = False` server-side.
"""


class FlowSynthesizer:
    """Optionally refines generated flow modules using a cloud LLM grounded in redacted XML."""

    def __init__(self, client: LlmClient | None = None) -> None:
        self.client = client

    def build_grounding_prompt(
        self,
        *,
        graph: AppGraph,
        tool_spec: GeneratedToolSpec,
        redacted_xml_samples: list[str],
    ) -> str:
        joined = "\n\n---\n\n".join(sample[:6000] for sample in redacted_xml_samples[:2])
        return (
            f"App: {graph.app_label} ({graph.package_name}, ui_stack={graph.ui_stack})\n"
            f"Tool: {tool_spec.name} (mode={tool_spec.mode}, archetype={tool_spec.archetype})\n"
            f"Target screen: {tool_spec.target_screen}\n"
            f"Disclosure toggles: {tool_spec.disclosure_toggles}\n"
            f"Captured Redacted XML Fixtures:\n{joined}\n"
        )

    def synthesize_override(
        self,
        *,
        graph: AppGraph,
        tool_spec: GeneratedToolSpec,
        redacted_xml_samples: list[str],
    ) -> str | None:
        """Return optional LLM-synthesized Python code, or None when using deterministic templates."""
        if self.client is None:
            return None
        prompt = self.build_grounding_prompt(
            graph=graph,
            tool_spec=tool_spec,
            redacted_xml_samples=redacted_xml_samples,
        )
        return self.client.complete(system_prompt=SYSTEM_PROMPT, user_prompt=prompt)
