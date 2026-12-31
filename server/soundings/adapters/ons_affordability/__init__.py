"""ONS housing affordability ratios. The loader is also the read adapter."""

from soundings.adapters.ons_affordability.loader import OnsAffordabilityLoader

OnsAffordabilityAdapter = OnsAffordabilityLoader

__all__ = ["OnsAffordabilityAdapter", "OnsAffordabilityLoader"]
