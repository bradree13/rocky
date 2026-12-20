"""Stage 3: Safe read-only Android UI explorer, Destructive-Action Firewall, PHI redactor & AppGraph."""

from .crawler import ExplorerConfig, SafeAppExplorer
from .firewall import DestructiveActionFirewall, FirewallDecision, IntentClassifier
from .graph import AppGraph, NavEdge, ScreenHasher, ScreenNode, WriteBoundary
from .redactor import LocalPhiRedactor

__all__ = [
    "AppGraph",
    "DestructiveActionFirewall",
    "ExplorerConfig",
    "FirewallDecision",
    "IntentClassifier",
    "LocalPhiRedactor",
    "NavEdge",
    "SafeAppExplorer",
    "ScreenHasher",
    "ScreenNode",
    "WriteBoundary",
]
