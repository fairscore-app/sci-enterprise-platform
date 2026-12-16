"""
providers/grid/base.py
======================
GridIntensityProvider ABC and its return-shape contract.
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from typing import NotRequired, TypedDict


class GridIntensityResult(TypedDict):
    """
    Guaranteed fields every GridIntensityProvider implementation must return.
    Optional fields are present only when the provider supplies them.
    """
    intensity_gco2_kwh: float               # gCO2 per kWh, always present
    source:             str                 # "electricity-maps" | "watttime-v3" | "static-fallback"
    region:             str                 # zone / region identifier used for the lookup
    is_estimated:       NotRequired[bool]   # ElectricityMaps marginal-vs-average flag
    moer_raw_lb_mwh:    NotRequired[float]  # WattTime raw value before unit conversion


def _static_intensity(fallback_gco2: float, region: str | None) -> GridIntensityResult:
    """Return a static-fallback GridIntensityResult. Used by providers and tests."""
    return {
        "intensity_gco2_kwh": fallback_gco2,
        "source":             "static-fallback",
        "region":             region or "unknown",
    }


class GridIntensityProvider(ABC):
    """
    Provides live (or static fallback) grid carbon intensity for a region.

    Implementors must return a GridIntensityResult — the three required keys
    (intensity_gco2_kwh, source, region) must always be present.
    """

    @abstractmethod
    def get_intensity(
        self,
        em_zone: str | None,
        watttime_region: str | None,
        fallback_gco2: float,
    ) -> GridIntensityResult: ...

    def get_intensity_cached(
        self,
        em_zone: str | None,
        watttime_region: str | None,
        fallback_gco2: float,
        eia_respondent: str | None = None,
    ) -> GridIntensityResult:
        """Return cached intensity if available, static fallback otherwise.
        Never makes an API call — safe to call during hot request paths.
        Override in providers that maintain a cache.
        """
        return _static_intensity(fallback_gco2, em_zone or eia_respondent or watttime_region)

    def health_check(self) -> bool:
        """Verify credentials and connectivity. Override in live providers."""
        return True

    @property
    def source_label(self) -> str:
        return self.__class__.__name__
