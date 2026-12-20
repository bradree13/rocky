"""Stage 4: Workflow feature proposer, interactive selector, and declarative spec compiler."""

from .proposer import FeatureProposal, propose_features
from .selector_ui import select_features_interactive
from .spec import GeneratedScreenSpec, GeneratedToolSpec, compile_bridge_spec

__all__ = [
    "FeatureProposal",
    "GeneratedScreenSpec",
    "GeneratedToolSpec",
    "compile_bridge_spec",
    "propose_features",
    "select_features_interactive",
]
