"""
providers/grid/static_fallback.py
==================================
StaticFallbackProvider — always returns the region's static fallback value.
No network calls. Used when no live provider is configured.
"""
from __future__ import annotations

from .base import GridIntensityProvider, GridIntensityResult, _static_intensity as _static


class StaticFallbackProvider(GridIntensityProvider):
    """Always returns the region's static fallback value. No network calls."""

    @property
    def source_label(self) -> str:
        return "static-fallback"

    def get_intensity(
        self,
        em_zone: str | None,
        watttime_region: str | None,
        fallback_gco2: float,
    ) -> GridIntensityResult:
        return _static(fallback_gco2, em_zone or watttime_region)
