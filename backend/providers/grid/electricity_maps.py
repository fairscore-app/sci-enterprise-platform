"""
providers/grid/electricity_maps.py
===================================
ElectricityMapsProvider — live carbon intensity from api.electricitymap.org.
"""
from __future__ import annotations

import time
import requests as http

from .base import GridIntensityProvider, GridIntensityResult, _static_intensity as _static

_CACHE_TTL        = 900   # 15 min
_HEALTH_CHECK_TTL = 300   # 5 min


class ElectricityMapsProvider(GridIntensityProvider):
    """Fetches live carbon intensity from the Electricity Maps v3 API."""

    def __init__(self, token: str, base_url: str = "https://api.electricitymap.org") -> None:
        self._token    = token
        self._base_url = base_url
        self._cache: dict[str, tuple[dict, float]] = {}
        self._health_ok: bool | None = None
        self._health_ts: float = 0.0

    def get_intensity(
        self,
        em_zone: str | None,
        watttime_region: str | None,
        fallback_gco2: float,
    ) -> GridIntensityResult:
        if not em_zone or not self._token:
            return _static(fallback_gco2, em_zone)

        if em_zone in self._cache:
            result, ts = self._cache[em_zone]
            if time.time() - ts < _CACHE_TTL:
                return result

        try:
            r = http.get(
                f"{self._base_url}/v3/carbon-intensity/latest",
                headers={"auth-token": self._token},
                params={"zone": em_zone},
                timeout=8,
            )
            r.raise_for_status()
            data = r.json()
            ci = data.get("carbonIntensity")
            if ci is not None:
                result = {
                    "intensity_gco2_kwh": round(float(ci), 2),
                    "source":             "electricity-maps",
                    "region":             em_zone,
                    "is_estimated":       data.get("isEstimated", False),
                }
                self._cache[em_zone] = (result, time.time())
                return result
        except Exception as exc:
            print(f"[electricity-maps] API error for {em_zone}: {exc}", flush=True)

        return _static(fallback_gco2, em_zone)

    def get_intensity_cached(self, em_zone, watttime_region, fallback_gco2, eia_respondent=None):
        if em_zone and em_zone in self._cache:
            result, ts = self._cache[em_zone]
            if time.time() - ts < _CACHE_TTL:
                return result
        return _static(fallback_gco2, em_zone or eia_respondent)

    def health_check(self) -> bool:
        if time.time() - self._health_ts < _HEALTH_CHECK_TTL and self._health_ok is not None:
            return self._health_ok
        try:
            r = http.get(
                f"{self._base_url}/v3/carbon-intensity/latest",
                headers={"auth-token": self._token},
                params={"zone": "DE"},
                timeout=5,
            )
            self._health_ok = r.status_code == 200
        except Exception:
            self._health_ok = False
        self._health_ts = time.time()
        return self._health_ok
