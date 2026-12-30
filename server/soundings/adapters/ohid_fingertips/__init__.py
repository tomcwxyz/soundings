"""Public health figures by council. The loader is also the read adapter."""

from soundings.adapters.ohid_fingertips.loader import FingertipsLoader

FingertipsAdapter = FingertipsLoader

__all__ = ["FingertipsAdapter", "FingertipsLoader"]
