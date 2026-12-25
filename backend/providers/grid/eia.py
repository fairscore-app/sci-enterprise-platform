"""
providers/grid/eia.py
=====================
EIAGridIntensityProvider — live US grid carbon intensity from the EIA Open Data API v2.

Uses the hourly electricity generation mix by fuel type for a given EIA balancing
authority (e.g. "NYIS" for NYISO) and computes a weighted-average carbon intensity
using IPCC/EPA emission factors.

Free API key: https://www.eia.gov/opendata/register.php
Regions opt in via ``eia_respondent`` in grid-regions.json.
"""
from __future__ import annotations

import time
import requests as http

from .base import GridIntensityProvider, GridIntensityResult, _static_intensity as _static

_HEALTH_CHECK_TTL = 300
_NS = "eia_grid"  # CacheStore namespace


class EIAGridIntensityProvider(GridIntensityProvider):
    _BASE = "https://api.eia.gov/v2/electricity/rto/fuel-type-data/data/"

    # gCO2e per kWh — IPCC AR6 lifecycle median values (rounded)
    _EMISSION_FACTORS: dict[str, float] = {
        "COL": 820,   # coal
        "GAS": 490,   # natural gas (combined cycle)
        "OIL": 650,   # petroleum
        "NUC": 12,    # nuclear
        "WND": 11,    # wind
        "SUN": 45,    # utility solar PV
        "WAT": 24,    # hydropower
        "GEO": 38,    # geothermal
        "BIO": 230,   # biomass / wood
        "OTH": 300,   # other (conservative average)
    }

    def __init__(self, api_key: str, cache_ttl: int = 3600, cache_store=None) -> None:
        self._key        = api_key
        self._cache_ttl  = cache_ttl
        self._store      = cache_store
        self._cache: dict[str, tuple[GridIntensityResult, float]] = {}
        self._health_ok: bool | None = None
        self._health_ts: float = 0.0
        self._load_from_disk()

    def _load_from_disk(self) -> None:
        if not self._store:
            return
        namespace = self._store._data.get(_NS, {})
        for key, entry in namespace.items():
            try:
                self._cache[key] = (entry["result"], entry["ts"])
            except (KeyError, TypeError):
                pass

    def _save_to_disk(self, key: str, result: GridIntensityResult, ts: float) -> None:
        if self._store:
            self._store.set(_NS, key, {"result": dict(result), "ts": ts})

    def _stale_or_static(self, eia_respondent: str, fallback_gco2: float) -> GridIntensityResult:
        if eia_respondent in self._cache:
            result, _ = self._cache[eia_respondent]
            print(f"[eia] serving stale cache for {eia_respondent}", flush=True)
            return {**result, "source": "eia-stale"}
        return _static(fallback_gco2, eia_respondent)

    @property
    def source_label(self) -> str:
        return "eia"

    def get_intensity(
        self,
        em_zone: str | None,
        watttime_region: str | None,
        fallback_gco2: float,
        eia_respondent: str | None = None,
    ) -> GridIntensityResult:
        if not eia_respondent or not self._key:
            return _static(fallback_gco2, em_zone or eia_respondent)

        if eia_respondent in self._cache:
            result, ts = self._cache[eia_respondent]
            if time.time() - ts < self._cache_ttl:
                return result

        try:
            r = http.get(
                self._BASE,
                params={
                    "api_key":              self._key,
                    "frequency":            "hourly",
                    "data[]":               "value",
                    "facets[respondent][]": eia_respondent,
                    "sort[0][column]":      "period",
                    "sort[0][direction]":   "desc",
                    "length":               50,
                },
                timeout=10,
            )
            r.raise_for_status()
            rows = r.json().get("response", {}).get("data", [])

            if not rows:
                print(f"[eia] no data for respondent={eia_respondent}", flush=True)
                return self._stale_or_static(eia_respondent, fallback_gco2)

            latest_period = rows[0]["period"]
            gen_by_fuel: dict[str, float] = {}
            for row in rows:
                if row["period"] != latest_period:
                    break
                fuel = row.get("fueltype", "OTH").upper()
                try:
                    gen_by_fuel[fuel] = gen_by_fuel.get(fuel, 0) + float(row["value"] or 0)
                except (TypeError, ValueError):
                    pass

            total_mwh = sum(gen_by_fuel.values())
            if total_mwh <= 0:
                return self._stale_or_static(eia_respondent, fallback_gco2)

            weighted = sum(
                mwh * self._EMISSION_FACTORS.get(fuel, self._EMISSION_FACTORS["OTH"])
                for fuel, mwh in gen_by_fuel.items()
            )
            intensity = round(weighted / total_mwh, 2)

            result: GridIntensityResult = {
                "intensity_gco2_kwh": intensity,
                "source":             "eia-live",
                "region":             eia_respondent,
            }
            ts = time.time()
            self._cache[eia_respondent] = (result, ts)
            self._save_to_disk(eia_respondent, result, ts)
            print(
                f"[eia] {eia_respondent} period={latest_period} "
                f"mix={dict(sorted(gen_by_fuel.items()))} → {intensity} gCO2/kWh",
                flush=True,
            )
            return result

        except Exception as exc:
            print(f"[eia] API error for {eia_respondent}: {exc}", flush=True)
            return self._stale_or_static(eia_respondent, fallback_gco2)

    def get_intensity_cached(self, em_zone, watttime_region, fallback_gco2, eia_respondent=None):
        if eia_respondent and eia_respondent in self._cache:
            result, ts = self._cache[eia_respondent]
            if time.time() - ts < self._cache_ttl:
                return result
        return _static(fallback_gco2, eia_respondent or em_zone)

    def get_hourly_intensity(self, eia_respondent: str, days: int = 7) -> list[dict]:
        """Return a typical 24-point hourly profile averaged over the last N days."""
        if not self._key or not eia_respondent:
            return []
        cache_key = f"__h24_{eia_respondent}"
        if cache_key in self._cache:
            cached_result, ts = self._cache[cache_key]
            if time.time() - ts < 3600:
                return cached_result  # type: ignore[return-value]
        try:
            r = http.get(
                self._BASE,
                params={
                    "api_key":              self._key,
                    "frequency":            "hourly",
                    "data[]":               "value",
                    "facets[respondent][]": eia_respondent,
                    "sort[0][column]":      "period",
                    "sort[0][direction]":   "desc",
                    "length":               days * 24 * 15,
                },
                timeout=20,
            )
            r.raise_for_status()
            rows = r.json().get("response", {}).get("data", [])
            by_period: dict[str, dict[str, float]] = {}
            for row in rows:
                period = row.get("period", "")
                fuel   = row.get("fueltype", "OTH").upper()
                try:
                    val = float(row.get("value") or 0)
                except (TypeError, ValueError):
                    continue
                if period not in by_period:
                    by_period[period] = {}
                by_period[period][fuel] = by_period[period].get(fuel, 0) + val
            by_hour: dict[int, list[float]] = {}
            for period, gen in by_period.items():
                total = sum(gen.values())
                if total <= 0:
                    continue
                weighted = sum(
                    mwh * self._EMISSION_FACTORS.get(fuel, self._EMISSION_FACTORS["OTH"])
                    for fuel, mwh in gen.items()
                )
                try:
                    hour = int(period.split("T")[1])
                except (IndexError, ValueError):
                    continue
                by_hour.setdefault(hour, []).append(weighted / total)
            result: list[dict] = []
            for hour in range(24):
                samples = by_hour.get(hour, [])
                if samples:
                    result.append({
                        "hour": hour,
                        "intensity_gco2_kwh": round(sum(samples) / len(samples), 2),
                        "period": f"{days}d-avg-{hour:02d}",
                    })
            print(
                f"[eia] hourly profile {eia_respondent}: {len(result)} hours averaged over "
                f"{len(by_period)} periods from {days}d",
                flush=True,
            )
            self._cache[cache_key] = (result, time.time())  # type: ignore[assignment]
            return result
        except Exception as exc:
            print(f"[eia] hourly error for {eia_respondent}: {exc}", flush=True)
            return []

    def health_check(self) -> bool:
        # EIA is a free API — presence of a key is sufficient.
        return bool(self._key)
