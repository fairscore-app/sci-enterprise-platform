"""
providers/base.py
=================
Re-exports all Abstract Base Classes and their return-shape contracts.

Each ABC is defined in its domain subfolder:
  grid/base.py      — GridIntensityProvider, GridIntensityResult, _static_intensity
  metrics/base.py   — MetricsProvider, MetricsResult
  replicas/base.py  — ReplicaProvider
  embodied/base.py  — EmbodiedCarbonProvider
  pricing/base.py   — CloudPricingProvider
  functional_units/base.py — FunctionalUnitProvider

This module re-exports everything so callers can do either:
  from providers.base import GridIntensityProvider
  from providers.grid import GridIntensityProvider
"""
from .grid.base     import GridIntensityProvider, GridIntensityResult, _static_intensity
from .metrics.base  import MetricsProvider, MetricsResult
from .replicas.base import ReplicaProvider
from .embodied.base import EmbodiedCarbonProvider
from .pricing.base  import CloudPricingProvider
from .functional_units.base import FunctionalUnitProvider

__all__ = [
    "GridIntensityProvider",
    "GridIntensityResult",
    "_static_intensity",
    "MetricsProvider",
    "MetricsResult",
    "ReplicaProvider",
    "EmbodiedCarbonProvider",
    "CloudPricingProvider",
    "FunctionalUnitProvider",
]
