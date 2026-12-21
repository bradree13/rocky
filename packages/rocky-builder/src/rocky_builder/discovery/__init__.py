"""Stage 2: Autonomous Safe App Discovery (3-bucket firewall, bounded BFS explorer, cataloger)."""

from .cataloger import build_feature_catalog, render_catalog_markdown
from .explorer import SafeAppExplorer
from .firewall import ActionBucket, DiscoveryFirewall, FirewallDecision
from .models import (
    AppGraph,
    ApprovedFeature,
    BoundaryAction,
    CapabilityBucket,
    DiscoveredEdge,
    DiscoveredElement,
    DiscoveredScreen,
    DiscoveryGuidance,
    FeatureCandidate,
    FeatureCatalog,
    FeaturePlan,
    RuntimeTier,
)

__all__ = [
    "ActionBucket",
    "AppGraph",
    "ApprovedFeature",
    "BoundaryAction",
    "CapabilityBucket",
    "DiscoveredEdge",
    "DiscoveredElement",
    "DiscoveredScreen",
    "DiscoveryGuidance",
    "DiscoveryFirewall",
    "FeatureCandidate",
    "FeatureCatalog",
    "FeaturePlan",
    "FirewallDecision",
    "RuntimeTier",
    "SafeAppExplorer",
    "build_feature_catalog",
    "render_catalog_markdown",
]
