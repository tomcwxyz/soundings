"""ONS police recorded crime by council. The loader is also the read adapter."""

from soundings.adapters.ons_crime.loader import OnsCrimeLoader

OnsCrimeAdapter = OnsCrimeLoader

__all__ = ["OnsCrimeAdapter", "OnsCrimeLoader"]
