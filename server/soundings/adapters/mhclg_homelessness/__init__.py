"""Homelessness rates by council. The loader is also the read adapter."""

from soundings.adapters.mhclg_homelessness.loader import HomelessnessLoader

HomelessnessAdapter = HomelessnessLoader

__all__ = ["HomelessnessAdapter", "HomelessnessLoader"]
