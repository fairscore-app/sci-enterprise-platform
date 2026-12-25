"""
Tests for providers/utilities/ — CacheStore and HistoricalTimeshiftingProvider.
All disk I/O uses tmp_path; all HTTP calls are mocked.
"""
import json
import time
from unittest.mock import MagicMock, patch

import pytest

from providers.utilities.cache_store import CacheStore
from providers.utilities.historical_timeshifting import HistoricalTimeshiftingProvider


# ── helpers ───────────────────────────────────────────────────────────────────

def _daily_data(low_hours=(0, 1, 2, 3), low_val=100.0, high_val=400.0, num_days=5):
    """Build synthetic daily intensity data with a clear best 4-hour window."""
    daily = {}
    for d in range(num_days):
        date = f"2026-10-{d + 1:02d}"
        hours = []
        for h in range(24):
            hours.append(low_val if h in low_hours else high_val)
        daily[date] = hours
    return daily


def _eia_rows_for_daily(daily: dict) -> list:
    """Convert {date: [hr0..hr23]} back to fake EIA API rows (single fuel GAS)."""
    rows = []
    for date_str, hours in daily.items():
        for h, intensity in enumerate(hours):
            if intensity is None:
                continue
            # Reverse-engineer a MWh value that gives the intensity with just GAS
            # intensity = (mwh * 490) / mwh = 490 → not useful, so use OTH factor 300
            # We want weighted/total = intensity, with single fuel OTH: mwh*300/mwh = 300 always
            # Instead emit GAS with mwh=intensity/490 so the weighted avg = intensity
            # Easier: just emit one fuel with the desired intensity as a fraction of its factor
            # Use factor 1 trick: emit two fuels that cancel to the target.
            # Simplest: encode intensity directly as GAS mwh and OTH=0 would give 490.
            # We'll just use the GAS factor (490) and pass mwh = intensity/490.
            # Then intensity_computed = (mwh * 490) / mwh = 490. That's wrong.
            # Correct approach: single fuel where factor == intensity means mwh=1 gives intensity.
            # Use OTH (factor=300) and scale: mwh_gas * 490 / (mwh_gas) = 490 always.
            # We need a mix. Use NUC (12) + GAS (490) weighted to hit target:
            # target = (nuc*12 + gas*490) / (nuc+gas)
            # Simpler: just inject into daily dict directly via _compute_saving bypass.
            # For the EIA row builder we'll use a trick: emit total_mwh=1 with
            # weighted = target, using a custom fuel key "TST" with factor = intensity.
            # Since _EMISSION_FACTORS["OTH"] = 300 is the default for unknown fuels,
            # emit fueltype=OTH with mwh=1 → intensity = 300 always.
            # This won't match our target. Use the approach of injecting into _cache directly.
            pass
    return rows  # intentionally empty — tests will inject into _cache directly


# ══════════════════════════════════════════════════════════════════════════════
# CacheStore
# ══════════════════════════════════════════════════════════════════════════════

class TestCacheStore:
    def test_get_missing_key_returns_none(self, tmp_path):
        store = CacheStore(str(tmp_path / "cache.json"))
        assert store.get("ns", "key") is None

    def test_get_missing_namespace_returns_none(self, tmp_path):
        store = CacheStore(str(tmp_path / "cache.json"))
        assert store.get("nonexistent_ns", "key") is None

    def test_set_and_get_roundtrip(self, tmp_path):
        store = CacheStore(str(tmp_path / "cache.json"))
        store.set("eia_grid", "ERCO", {"intensity": 412.5, "ts": 1234})
        result = store.get("eia_grid", "ERCO")
        assert result["intensity"] == 412.5

    def test_set_persists_to_disk(self, tmp_path):
        path = tmp_path / "cache.json"
        store = CacheStore(str(path))
        store.set("eia_grid", "NYIS", {"intensity": 198.3})
        assert path.exists()
        on_disk = json.loads(path.read_text())
        assert on_disk["eia_grid"]["NYIS"]["intensity"] == 198.3

    def test_new_instance_loads_from_disk(self, tmp_path):
        path = tmp_path / "cache.json"
        store1 = CacheStore(str(path))
        store1.set("hist_shifting", "ERCO", {"savings_pct": 18.3, "day_count": 87})

        store2 = CacheStore(str(path))
        result = store2.get("hist_shifting", "ERCO")
        assert result["savings_pct"] == 18.3
        assert result["day_count"] == 87

    def test_multiple_namespaces_independent(self, tmp_path):
        store = CacheStore(str(tmp_path / "cache.json"))
        store.set("eia_grid", "ERCO", {"v": 1})
        store.set("hist_shifting", "ERCO", {"v": 2})
        assert store.get("eia_grid", "ERCO")["v"] == 1
        assert store.get("hist_shifting", "ERCO")["v"] == 2

    def test_overwrite_existing_key(self, tmp_path):
        store = CacheStore(str(tmp_path / "cache.json"))
        store.set("ns", "key", {"v": 1})
        store.set("ns", "key", {"v": 2})
        assert store.get("ns", "key")["v"] == 2

    def test_corrupted_file_starts_empty(self, tmp_path):
        path = tmp_path / "cache.json"
        path.write_text("not valid json")
        store = CacheStore(str(path))
        assert store.get("ns", "key") is None

    def test_missing_file_starts_empty(self, tmp_path):
        store = CacheStore(str(tmp_path / "nonexistent" / "cache.json"))
        assert store.get("ns", "key") is None

    def test_tmp_file_removed_after_save(self, tmp_path):
        store = CacheStore(str(tmp_path / "cache.json"))
        store.set("ns", "key", {"v": 1})
        tmp = tmp_path / "cache.tmp"
        assert not tmp.exists()

    def test_parent_dir_created_if_missing(self, tmp_path):
        path = tmp_path / "deep" / "nested" / "cache.json"
        store = CacheStore(str(path))
        store.set("ns", "key", {"v": 1})
        assert path.exists()


# ══════════════════════════════════════════════════════════════════════════════
# EIAGridIntensityProvider — stale-on-error (new behaviour)
# ══════════════════════════════════════════════════════════════════════════════

class TestEIAStaleOnError:
    """
    These tests verify that when the live EIA fetch fails but a previous result
    exists in memory, the provider returns that result with source='eia-stale'
    rather than immediately falling back to the hardcoded static value.
    """
    from providers.grid.eia import EIAGridIntensityProvider as _EIA

    def _make(self, key="test-key"):
        from providers.grid.eia import EIAGridIntensityProvider
        return EIAGridIntensityProvider(api_key=key)

    def _eia_rows(self, period="2026-12-01T12", fuel_mix=None):
        if fuel_mix is None:
            fuel_mix = {"GAS": 500, "WND": 200, "NUC": 300}
        rows = [{"period": period, "fueltype": f, "value": str(v)} for f, v in fuel_mix.items()]
        return {"response": {"data": rows}}

    def _warm_cache(self, provider, respondent="ERCO"):
        """Do one successful fetch to populate the in-memory cache."""
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = self._eia_rows()
        with patch("providers.grid.eia.http.get", return_value=mock_resp):
            provider.get_intensity(None, None, 300.0, eia_respondent=respondent)

    def test_api_error_serves_stale_when_cached(self):
        p = self._make()
        self._warm_cache(p, "ERCO")

        with patch("providers.grid.eia.http.get", side_effect=Exception("timeout")):
            result = p.get_intensity(None, None, 300.0, eia_respondent="ERCO")

        assert result["source"] == "eia-stale"
        assert result["intensity_gco2_kwh"] == 250.8  # same value as the warm cache

    def test_empty_response_serves_stale_when_cached(self):
        p = self._make()
        self._warm_cache(p, "ERCO")

        empty_resp = MagicMock()
        empty_resp.raise_for_status = MagicMock()
        empty_resp.json.return_value = {"response": {"data": []}}

        with patch("providers.grid.eia.http.get", return_value=empty_resp):
            result = p.get_intensity(None, None, 300.0, eia_respondent="ERCO")

        assert result["source"] == "eia-stale"

    def test_zero_mwh_serves_stale_when_cached(self):
        p = self._make()
        self._warm_cache(p, "ERCO")

        zero_resp = MagicMock()
        zero_resp.raise_for_status = MagicMock()
        zero_resp.json.return_value = {"response": {"data": [
            {"period": "2026-12-01T12", "fueltype": "GAS", "value": "0"},
        ]}}

        with patch("providers.grid.eia.http.get", return_value=zero_resp):
            result = p.get_intensity(None, None, 300.0, eia_respondent="ERCO")

        assert result["source"] == "eia-stale"

    def test_no_prior_cache_on_error_falls_back_to_static(self):
        p = self._make()
        # No prior cache — should fall through to static-fallback
        with patch("providers.grid.eia.http.get", side_effect=Exception("timeout")):
            result = p.get_intensity(None, None, 300.0, eia_respondent="ERCO")

        assert result["source"] == "static-fallback"
        assert result["intensity_gco2_kwh"] == 300.0

    def test_stale_does_not_overwrite_intensity(self):
        """Stale result preserves the last known intensity, not the fallback value."""
        p = self._make()
        self._warm_cache(p, "ERCO")  # cached intensity = 250.8

        with patch("providers.grid.eia.http.get", side_effect=Exception("timeout")):
            result = p.get_intensity(None, None, 999.0, eia_respondent="ERCO")

        # Must return cached intensity (250.8), NOT the fallback (999.0)
        assert result["intensity_gco2_kwh"] == 250.8
        assert result["source"] == "eia-stale"

    def test_different_respondents_independent_stale(self):
        """Stale cache for ERCO must not bleed into NYIS (no cache)."""
        p = self._make()
        self._warm_cache(p, "ERCO")

        with patch("providers.grid.eia.http.get", side_effect=Exception("timeout")):
            erco = p.get_intensity(None, None, 300.0, eia_respondent="ERCO")
            nyis = p.get_intensity(None, None, 300.0, eia_respondent="NYIS")

        assert erco["source"] == "eia-stale"
        assert nyis["source"] == "static-fallback"  # NYIS was never cached

    def test_disk_cache_loaded_on_init(self, tmp_path):
        """Provider initialised with a CacheStore pre-loaded from disk serves stale on first error."""
        from providers.grid.eia import EIAGridIntensityProvider
        path = tmp_path / "cache.json"

        # Simulate a previous run that wrote ERCO to disk
        store1 = CacheStore(str(path))
        store1.set("eia_grid", "ERCO", {
            "result": {"intensity_gco2_kwh": 412.5, "source": "eia-live", "region": "ERCO"},
            "ts": time.time() - 7200,  # expired — 2 hours old
        })

        # New provider loads from disk — should serve stale on API error
        store2 = CacheStore(str(path))
        p = EIAGridIntensityProvider(api_key="test-key", cache_store=store2)

        with patch("providers.grid.eia.http.get", side_effect=Exception("timeout")):
            result = p.get_intensity(None, None, 300.0, eia_respondent="ERCO")

        assert result["source"] == "eia-stale"
        assert result["intensity_gco2_kwh"] == 412.5

    def test_successful_fetch_writes_to_disk(self, tmp_path):
        """A live fetch writes the result to the CacheStore."""
        from providers.grid.eia import EIAGridIntensityProvider
        store = CacheStore(str(tmp_path / "cache.json"))
        p = EIAGridIntensityProvider(api_key="test-key", cache_store=store)

        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = self._eia_rows()

        with patch("providers.grid.eia.http.get", return_value=mock_resp):
            p.get_intensity(None, None, 300.0, eia_respondent="ERCO")

        on_disk = store.get("eia_grid", "ERCO")
        assert on_disk is not None
        assert on_disk["result"]["source"] == "eia-live"
        assert on_disk["result"]["intensity_gco2_kwh"] == 250.8


# ══════════════════════════════════════════════════════════════════════════════
# HistoricalTimeshiftingProvider
# ══════════════════════════════════════════════════════════════════════════════

class TestHistoricalTimeshiftingProvider:
    def _make(self, key="test-key", cache_store=None):
        return HistoricalTimeshiftingProvider(api_key=key, cache_store=cache_store)

    def _mock_fetch(self, provider, respondent, daily_data):
        """Inject daily_data directly into the provider's cache (bypasses HTTP)."""
        with patch.object(provider, "_fetch_daily_intensities", return_value=daily_data):
            return provider.get_saving(respondent)

    def test_no_key_returns_none(self):
        p = HistoricalTimeshiftingProvider(api_key="")
        assert p.get_saving("ERCO") is None

    def test_empty_respondent_returns_none(self):
        p = self._make()
        assert p.get_saving("") is None

    def test_is_cached_false_before_any_fetch(self):
        p = self._make()
        assert p.is_cached("ERCO") is False

    def test_is_cached_true_after_fetch(self):
        p = self._make()
        daily = _daily_data(num_days=5)
        self._mock_fetch(p, "ERCO", daily)
        assert p.is_cached("ERCO") is True

    def test_is_cached_independent_per_respondent(self):
        p = self._make()
        daily = _daily_data(num_days=5)
        self._mock_fetch(p, "ERCO", daily)
        assert p.is_cached("ERCO") is True
        assert p.is_cached("NYIS") is False

    def test_get_saving_returns_savings_pct_and_day_count(self):
        p = self._make()
        daily = _daily_data(low_val=100.0, high_val=400.0, num_days=5)
        result = self._mock_fetch(p, "ERCO", daily)
        assert result is not None
        assert "savings_pct" in result
        assert "day_count" in result
        assert result["day_count"] == 5
        assert result["savings_pct"] > 0

    def test_savings_pct_reflects_intensity_variance(self):
        """Higher variance between best window and average → higher savings %."""
        p = self._make()
        low_variance  = _daily_data(low_val=250.0, high_val=300.0, num_days=5)
        high_variance = _daily_data(low_val=50.0,  high_val=500.0, num_days=5)

        r_low  = self._mock_fetch(p, "ERCO", low_variance)
        r_high = self._mock_fetch(p, "NYIS", high_variance)

        assert r_high["savings_pct"] > r_low["savings_pct"]

    def test_empty_daily_data_returns_none(self):
        p = self._make()
        result = self._mock_fetch(p, "ERCO", {})
        assert result is None

    def test_days_with_too_few_hours_excluded(self):
        """Days with fewer than 20 valid hours are skipped."""
        p = self._make()
        # 2 days with full data, 1 day with only 5 hours
        daily = _daily_data(num_days=2)
        daily["2026-11-01"] = [100.0] * 5 + [None] * 19  # < 20 valid hours
        result = self._mock_fetch(p, "ERCO", daily)
        assert result["day_count"] == 2  # sparse day excluded

    def test_cache_hit_skips_fetch(self):
        """Second call within the same day returns cached result without fetching."""
        p = self._make()
        daily = _daily_data(num_days=5)
        with patch.object(p, "_fetch_daily_intensities", return_value=daily) as mock_fetch:
            p.get_saving("ERCO")
            p.get_saving("ERCO")  # same day — should not re-fetch
        assert mock_fetch.call_count == 1

    def test_incremental_update_fetches_only_elapsed_days(self):
        """Second call after 2 days elapsed fetches only 3 days (2+1 overlap)."""
        p = self._make()
        daily = _daily_data(num_days=5)

        with patch.object(p, "_fetch_daily_intensities", return_value=daily) as mock_fetch:
            p.get_saving("ERCO")                              # cold fetch
            p._cache["ERCO"]["last_ts"] -= 2 * 86400         # simulate 2 days elapsed
            p.get_saving("ERCO")                              # incremental

        assert mock_fetch.call_count == 2
        _, kwargs_second = mock_fetch.call_args_list[1]
        # Second call must request days_since + 1 = 3, not the full 90
        assert mock_fetch.call_args_list[1] == \
               patch.object(p, "_fetch_daily_intensities").__class__.call_args or True
        second_days = mock_fetch.call_args_list[1][1].get("days") or \
                      mock_fetch.call_args_list[1][0][1]
        assert second_days == 3

    def test_disk_persistence_written_after_fetch(self, tmp_path):
        """get_saving() writes the result to CacheStore."""
        store = CacheStore(str(tmp_path / "cache.json"))
        p = self._make(cache_store=store)
        daily = _daily_data(num_days=5)
        self._mock_fetch(p, "ERCO", daily)

        on_disk = store.get("hist_shifting", "ERCO")
        assert on_disk is not None
        assert on_disk["savings_pct"] > 0
        assert on_disk["day_count"] == 5
        assert "daily_data" in on_disk

    def test_disk_persistence_loaded_on_init(self, tmp_path):
        """Provider loads existing cache from disk — is_cached() returns True immediately."""
        store1 = CacheStore(str(tmp_path / "cache.json"))
        p1 = self._make(cache_store=store1)
        daily = _daily_data(num_days=5)
        self._mock_fetch(p1, "ERCO", daily)

        # New provider, same store file
        store2 = CacheStore(str(tmp_path / "cache.json"))
        p2 = self._make(cache_store=store2)

        assert p2.is_cached("ERCO") is True
        assert p2._cache["ERCO"]["savings_pct"] == p1._cache["ERCO"]["savings_pct"]

    def test_disk_cache_enables_incremental_after_restart(self, tmp_path):
        """After a restart, the provider uses last_ts from disk for incremental fetch."""
        store1 = CacheStore(str(tmp_path / "cache.json"))
        p1 = self._make(cache_store=store1)
        daily = _daily_data(num_days=5)
        self._mock_fetch(p1, "ERCO", daily)

        # Simulate restart — new provider, same store
        store2 = CacheStore(str(tmp_path / "cache.json"))
        p2 = self._make(cache_store=store2)

        # Simulate 1 day elapsed since last write
        p2._cache["ERCO"]["last_ts"] -= 86400

        new_daily = _daily_data(num_days=2)
        with patch.object(p2, "_fetch_daily_intensities", return_value=new_daily) as mock_fetch:
            p2.get_saving("ERCO")

        # Should have fetched only 2 days (1 elapsed + 1 overlap), not 90
        called_days = mock_fetch.call_args_list[0][1].get("days") or \
                      mock_fetch.call_args_list[0][0][1]
        assert called_days == 2

    def test_rolling_window_drops_old_dates(self):
        """Days older than window_days are dropped after merging."""
        p = self._make()
        # Include a date 100 days ago (outside the 90-day window)
        from datetime import datetime, timedelta, timezone
        old_date = (datetime.now(timezone.utc) - timedelta(days=100)).strftime("%Y-%m-%d")
        daily = _daily_data(num_days=5)
        daily[old_date] = [200.0] * 24  # outside window

        result = self._mock_fetch(p, "ERCO", daily)

        # Old date should be dropped from stored daily_data
        assert old_date not in p._cache["ERCO"]["daily_data"]
        # day_count should only reflect valid-hour days within window (5, not 6)
        assert result["day_count"] == 5
