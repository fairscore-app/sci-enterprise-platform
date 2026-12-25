"""
providers/utilities/historical_timeshifting.py
===============================================
HistoricalTimeshiftingProvider — rolling 90-day time-shifting carbon saving calculator.

For non-continuous workloads (CI/CD, batch, scheduled) the live grid calculation
suppresses itself when daily variation is too low to find a meaningful shift window.
This provider fills that gap with a real historical average rather than a hardcoded guess.

Rolling cache strategy
----------------------
- First call for a given EIA respondent: fetches window_days (default 90) of hourly
  generation data, computes a carbon intensity per hour, finds the best 4-hour window
  vs the daily average for each day, and averages the daily savings percentages.
- Subsequent calls: fetches only the days elapsed since last computation, merges them
  into the stored daily data, drops days older than the window, recomputes the average.
  The work is proportional to elapsed time, never the full window again.
- Disk persistence: on startup the cache is loaded from CacheStore so incremental
  updates work correctly across container restarts.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import requests as http


# EIA Open Data API v2
_BASE = "https://api.eia.gov/v2/electricity/rto/fuel-type-data/data/"

# IPCC AR6 lifecycle median gCO2e/kWh — kept in sync with EIAGridIntensityProvider
_EMISSION_FACTORS: dict[str, float] = {
    "COL": 820,
    "GAS": 490,
    "OIL": 650,
    "NUC": 12,
    "WND": 11,
    "SUN": 45,
    "WAT": 24,
    "GEO": 38,
    "BIO": 230,
    "OTH": 300,
}

_NS = "hist_shifting"  # CacheStore namespace


class HistoricalTimeshiftingProvider:
    """
    Computes a rolling average time-shifting carbon saving % for a given EIA respondent.

    Usage
    -----
        provider = HistoricalTimeshiftingProvider(api_key="your-eia-key")
        result = provider.get_saving("ERCO")
        # {"savings_pct": 18.3, "day_count": 87}
    """

    def __init__(self, api_key: str, cache_store=None) -> None:
        self._key   = api_key
        self._store = cache_store
        # {respondent: {"daily_data": dict, "savings_pct": float, "day_count": int, "last_ts": float}}
        self._cache: dict[str, dict] = {}
        self._load_from_disk()

    def _load_from_disk(self) -> None:
        if not self._store:
            return
        namespace = self._store._data.get(_NS, {})
        for respondent, entry in namespace.items():
            try:
                self._cache[respondent] = entry
            except (KeyError, TypeError):
                pass
        if self._cache:
            print(
                f"[hist-shifting] loaded {len(self._cache)} respondent(s) from disk cache",
                flush=True,
            )

    def _save_to_disk(self, respondent: str, entry: dict) -> None:
        if self._store:
            self._store.set(_NS, respondent, entry)

    def is_cached(self, eia_respondent: str) -> bool:
        return eia_respondent in self._cache

    # ── public ────────────────────────────────────────────────────────────────

    def get_saving(
        self, eia_respondent: str, window_days: int = 90
    ) -> dict | None:
        """
        Return {"savings_pct": float, "day_count": int} for the given respondent,
        or None if the EIA key is not configured or no usable data was returned.
        """
        if not self._key or not eia_respondent:
            return None

        now    = time.time()
        cached = self._cache.get(eia_respondent)

        if cached:
            days_since = max(0, int((now - cached["last_ts"]) / 86400))
            if days_since == 0:
                return {"savings_pct": cached["savings_pct"], "day_count": cached["day_count"]}
            # Fetch only the new days (+ 1 day overlap for partial-day boundary)
            new_daily = self._fetch_daily_intensities(eia_respondent, days=days_since + 1)
            all_daily = {**cached["daily_data"], **new_daily}
        else:
            all_daily = self._fetch_daily_intensities(eia_respondent, days=window_days)

        if not all_daily:
            return None

        # Drop days outside the rolling window
        cutoff    = (datetime.now(timezone.utc) - timedelta(days=window_days)).strftime("%Y-%m-%d")
        all_daily = {k: v for k, v in all_daily.items() if k >= cutoff}

        result = self._compute_saving(all_daily)
        if result is None:
            return None

        entry = {
            "daily_data":  all_daily,
            "savings_pct": result["savings_pct"],
            "day_count":   result["day_count"],
            "last_ts":     now,
        }
        self._cache[eia_respondent] = entry
        self._save_to_disk(eia_respondent, entry)
        print(
            f"[hist-shifting] {eia_respondent}: "
            f"{result['savings_pct']}% avg over {result['day_count']} days",
            flush=True,
        )
        return result

    # ── private ───────────────────────────────────────────────────────────────

    def _fetch_daily_intensities(
        self, eia_respondent: str, days: int
    ) -> dict[str, list]:
        """
        Fetch hourly generation data for the last `days` days, paginating through
        the EIA API in 5 000-row chunks.

        Returns {date_str: [intensity_hr0, ..., intensity_hr23]} where missing
        hours are None.
        """
        end_dt    = datetime.now(timezone.utc)
        start_dt  = end_dt - timedelta(days=days)
        start_str = start_dt.strftime("%Y-%m-%dT%H")
        end_str   = end_dt.strftime("%Y-%m-%dT%H")

        by_period: dict[str, dict[str, float]] = {}
        offset    = 0
        page_size = 5000

        while True:
            try:
                r = http.get(
                    _BASE,
                    params={
                        "api_key":              self._key,
                        "frequency":            "hourly",
                        "data[]":               "value",
                        "facets[respondent][]": eia_respondent,
                        "start":                start_str,
                        "end":                  end_str,
                        "sort[0][column]":      "period",
                        "sort[0][direction]":   "asc",
                        "length":               page_size,
                        "offset":               offset,
                    },
                    timeout=30,
                )
                r.raise_for_status()
                rows = r.json().get("response", {}).get("data", [])
                if not rows:
                    break
                for row in rows:
                    period = row.get("period", "")
                    fuel   = row.get("fueltype", "OTH").upper()
                    try:
                        val = float(row.get("value") or 0)
                    except (TypeError, ValueError):
                        continue
                    _entry = by_period.setdefault(period, {})
                    _entry[fuel] = _entry.get(fuel, 0) + val
                if len(rows) < page_size:
                    break
                offset += page_size
            except Exception as exc:
                print(f"[hist-shifting] fetch error for {eia_respondent}: {exc}", flush=True)
                break

        # Convert generation mix per period → carbon intensity, grouped by date
        daily: dict[str, list] = {}
        for period, gen in by_period.items():
            total = sum(gen.values())
            if total <= 0:
                continue
            weighted = sum(
                mwh * _EMISSION_FACTORS.get(fuel, _EMISSION_FACTORS["OTH"])
                for fuel, mwh in gen.items()
            )
            try:
                date_str = period.split("T")[0]
                hour     = int(period.split("T")[1])
            except (IndexError, ValueError):
                continue
            if date_str not in daily:
                daily[date_str] = [None] * 24
            daily[date_str][hour] = weighted / total

        return daily

    @staticmethod
    def _compute_saving(daily: dict[str, list]) -> dict | None:
        """
        For each day find the best 4-hour window vs the daily average.
        Return the average saving % across all days with sufficient data.
        """
        savings: list[float] = []
        for hours in daily.values():
            valid = [h for h in hours if h is not None]
            if len(valid) < 20:
                continue
            avg = sum(valid) / len(valid)
            if avg <= 0:
                continue
            best_avg = min(
                (sum(valid[i:i + 4]) / 4 for i in range(len(valid) - 3)),
                default=avg,
            )
            savings.append((avg - best_avg) / avg * 100)

        if not savings:
            return None

        return {
            "savings_pct": round(sum(savings) / len(savings), 1),
            "day_count":   len(savings),
        }
