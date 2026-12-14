"""
Tests for providers/grid/ — all grid carbon intensity providers.
All HTTP calls are mocked; no network required.
"""
import time
from unittest.mock import MagicMock, patch

import pytest

from providers.grid.base import _static_intensity, GridIntensityProvider, GridIntensityResult
from providers.grid.static_fallback import StaticFallbackProvider
from providers.grid.electricity_maps import ElectricityMapsProvider
from providers.grid.watttime import WattTimeProvider
from providers.grid.eia import EIAGridIntensityProvider


# ── _static_intensity ─────────────────────────────────────────────────────────

class TestStaticIntensity:
    def test_returns_required_keys(self):
        result = _static_intensity(200.0, "DE")
        assert result["intensity_gco2_kwh"] == 200.0
        assert result["source"] == "static-fallback"
        assert result["region"] == "DE"

    def test_none_region_becomes_unknown(self):
        result = _static_intensity(100.0, None)
        assert result["region"] == "unknown"

    def test_zero_intensity(self):
        result = _static_intensity(0.0, "FI")
        assert result["intensity_gco2_kwh"] == 0.0


# ── GridIntensityProvider ABC ─────────────────────────────────────────────────

class TestGridIntensityProviderABC:
    def test_cannot_instantiate_without_get_intensity(self):
        with pytest.raises(TypeError):
            GridIntensityProvider()

    def test_concrete_subclass_ok(self):
        class MyProvider(GridIntensityProvider):
            def get_intensity(self, em_zone, watttime_region, fallback_gco2):
                return _static_intensity(fallback_gco2, em_zone)

        p = MyProvider()
        assert p.health_check() is True
        assert isinstance(p.source_label, str)

    def test_get_intensity_cached_default_returns_static(self):
        class MyProvider(GridIntensityProvider):
            def get_intensity(self, em_zone, watttime_region, fallback_gco2):
                return _static_intensity(fallback_gco2, em_zone)

        p = MyProvider()
        result = p.get_intensity_cached("DE", None, 300.0)
        assert result["source"] == "static-fallback"
        assert result["intensity_gco2_kwh"] == 300.0


# ── StaticFallbackProvider ────────────────────────────────────────────────────

class TestStaticFallbackProvider:
    def test_returns_fallback_value(self):
        p = StaticFallbackProvider()
        result = p.get_intensity("DE", None, 250.0)
        assert result["intensity_gco2_kwh"] == 250.0
        assert result["source"] == "static-fallback"

    def test_prefers_em_zone_for_region(self):
        p = StaticFallbackProvider()
        result = p.get_intensity("DE", "CAISO_NP15", 250.0)
        assert result["region"] == "DE"

    def test_falls_back_to_watttime_region(self):
        p = StaticFallbackProvider()
        result = p.get_intensity(None, "CAISO_NP15", 250.0)
        assert result["region"] == "CAISO_NP15"

    def test_health_check_always_true(self):
        assert StaticFallbackProvider().health_check() is True

    def test_source_label(self):
        assert StaticFallbackProvider().source_label == "static-fallback"


# ── ElectricityMapsProvider ───────────────────────────────────────────────────

class TestElectricityMapsProvider:
    def _make(self, token="test-token"):
        return ElectricityMapsProvider(token=token)

    def test_no_token_returns_static(self):
        p = ElectricityMapsProvider(token="")
        result = p.get_intensity("DE", None, 300.0)
        assert result["source"] == "static-fallback"

    def test_no_zone_returns_static(self):
        p = self._make()
        result = p.get_intensity(None, None, 300.0)
        assert result["source"] == "static-fallback"

    def test_successful_api_call(self):
        p = self._make()
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = {"carbonIntensity": 142, "isEstimated": False}

        with patch("providers.grid.electricity_maps.http.get", return_value=mock_resp):
            result = p.get_intensity("DE", None, 300.0)

        assert result["intensity_gco2_kwh"] == 142.0
        assert result["source"] == "electricity-maps"
        assert result["region"] == "DE"
        assert result["is_estimated"] is False

    def test_api_error_falls_back(self):
        p = self._make()
        with patch("providers.grid.electricity_maps.http.get", side_effect=Exception("timeout")):
            result = p.get_intensity("DE", None, 300.0)
        assert result["source"] == "static-fallback"
        assert result["intensity_gco2_kwh"] == 300.0

    def test_cache_hit_skips_second_call(self):
        p = self._make()
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = {"carbonIntensity": 100}

        with patch("providers.grid.electricity_maps.http.get", return_value=mock_resp) as mock_get:
            p.get_intensity("DE", None, 300.0)
            p.get_intensity("DE", None, 300.0)

        assert mock_get.call_count == 1  # second call served from cache

    def test_health_check_true_on_200(self):
        p = self._make()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        with patch("providers.grid.electricity_maps.http.get", return_value=mock_resp):
            assert p.health_check() is True

    def test_health_check_false_on_error(self):
        p = self._make()
        with patch("providers.grid.electricity_maps.http.get", side_effect=Exception("fail")):
            assert p.health_check() is False

    def test_health_check_cached(self):
        p = self._make()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        with patch("providers.grid.electricity_maps.http.get", return_value=mock_resp) as mock_get:
            p.health_check()
            p.health_check()
        assert mock_get.call_count == 1  # cached within TTL

    def test_none_carbon_intensity_falls_back(self):
        p = self._make()
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = {"carbonIntensity": None}
        with patch("providers.grid.electricity_maps.http.get", return_value=mock_resp):
            result = p.get_intensity("DE", None, 300.0)
        assert result["source"] == "static-fallback"


# ── WattTimeProvider ──────────────────────────────────────────────────────────

class TestWattTimeProvider:
    def _make(self):
        return WattTimeProvider(username="user", password="pass")

    def _mock_login(self, mock_get, token="wt-tok"):
        login_resp = MagicMock()
        login_resp.raise_for_status = MagicMock()
        login_resp.json.return_value = {"token": token}
        return login_resp

    def test_no_region_returns_static(self):
        p = self._make()
        result = p.get_intensity("DE", None, 300.0)
        assert result["source"] == "static-fallback"

    def test_login_failure_falls_back(self):
        p = self._make()
        with patch("providers.grid.watttime.http.get", side_effect=Exception("no network")):
            result = p.get_intensity(None, "CAISO_NP15", 300.0)
        assert result["source"] == "static-fallback"

    def test_successful_forecast(self):
        p = self._make()
        login_resp = self._mock_login(None)
        forecast_resp = MagicMock()
        forecast_resp.raise_for_status = MagicMock()
        forecast_resp.json.return_value = {"data": [{"value": 800}]}

        with patch("providers.grid.watttime.http.get", side_effect=[login_resp, forecast_resp]):
            result = p.get_intensity(None, "CAISO_NP15", 300.0)

        expected_intensity = round(800 * 0.453592 / 1000.0, 2)
        assert result["intensity_gco2_kwh"] == expected_intensity
        assert result["source"] == "watttime-v3"
        assert result["moer_raw_lb_mwh"] == 800

    def test_empty_data_falls_back(self):
        p = self._make()
        login_resp = self._mock_login(None)
        forecast_resp = MagicMock()
        forecast_resp.raise_for_status = MagicMock()
        forecast_resp.json.return_value = {"data": []}

        with patch("providers.grid.watttime.http.get", side_effect=[login_resp, forecast_resp]):
            result = p.get_intensity(None, "CAISO_NP15", 300.0)
        assert result["source"] == "static-fallback"

    def test_cache_hit(self):
        p = self._make()
        login_resp = self._mock_login(None)
        forecast_resp = MagicMock()
        forecast_resp.raise_for_status = MagicMock()
        forecast_resp.json.return_value = {"data": [{"value": 500}]}

        with patch("providers.grid.watttime.http.get", side_effect=[login_resp, forecast_resp]) as mock_get:
            p.get_intensity(None, "CAISO_NP15", 300.0)
            first_call_count = mock_get.call_count
            p.get_intensity(None, "CAISO_NP15", 300.0)

        assert mock_get.call_count == first_call_count  # no additional calls

    def test_health_check_true_when_login_succeeds(self):
        p = self._make()
        login_resp = MagicMock()
        login_resp.raise_for_status = MagicMock()
        login_resp.json.return_value = {"token": "tok"}
        with patch("providers.grid.watttime.http.get", return_value=login_resp):
            assert p.health_check() is True

    def test_health_check_false_when_login_fails(self):
        p = WattTimeProvider(username="", password="")
        assert p.health_check() is False

    def test_token_reuse_within_ttl(self):
        p = self._make()
        login_resp = MagicMock()
        login_resp.raise_for_status = MagicMock()
        login_resp.json.return_value = {"token": "tok"}

        with patch("providers.grid.watttime.http.get", side_effect=[
            login_resp,
            MagicMock(**{"raise_for_status": MagicMock(), "json.return_value": {"data": [{"value": 400}]}}),
            MagicMock(**{"raise_for_status": MagicMock(), "json.return_value": {"data": [{"value": 400}]}}),
        ]) as mock_get:
            p._login()
            p._login()
        # Second _login() must not have called http.get again (token still fresh)
        assert mock_get.call_count == 1


# ── EIAGridIntensityProvider ──────────────────────────────────────────────────

class TestEIAGridIntensityProvider:
    def _make(self, key="test-eia-key"):
        return EIAGridIntensityProvider(api_key=key)

    def _eia_rows(self, period="2026-12-01T12", fuel_mix=None):
        """Build a fake EIA API response with the given generation mix."""
        if fuel_mix is None:
            fuel_mix = {"GAS": 500, "WND": 200, "NUC": 300}
        rows = [{"period": period, "fueltype": f, "value": str(v)} for f, v in fuel_mix.items()]
        return {"response": {"data": rows}}

    def test_no_key_returns_static(self):
        p = EIAGridIntensityProvider(api_key="")
        result = p.get_intensity("US-NY", None, 300.0, eia_respondent="NYIS")
        assert result["source"] == "static-fallback"

    def test_no_respondent_returns_static(self):
        p = self._make()
        result = p.get_intensity("US-NY", None, 300.0, eia_respondent=None)
        assert result["source"] == "static-fallback"

    def test_weighted_average_calculation(self):
        p = self._make()
        # GAS=500 MWh @ 490 gCO2/kWh, WND=200 @ 11, NUC=300 @ 12
        # total = 1000, weighted = 500*490 + 200*11 + 300*12 = 245000 + 2200 + 3600 = 250800
        # intensity = 250800 / 1000 = 250.8
        fuel_mix = {"GAS": 500, "WND": 200, "NUC": 300}
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = self._eia_rows(fuel_mix=fuel_mix)

        with patch("providers.grid.eia.http.get", return_value=mock_resp):
            result = p.get_intensity(None, None, 300.0, eia_respondent="NYIS")

        assert result["source"] == "eia-live"
        assert result["region"] == "NYIS"
        assert result["intensity_gco2_kwh"] == 250.8

    def test_empty_response_falls_back(self):
        p = self._make()
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = {"response": {"data": []}}

        with patch("providers.grid.eia.http.get", return_value=mock_resp):
            result = p.get_intensity(None, None, 300.0, eia_respondent="NYIS")
        assert result["source"] == "static-fallback"

    def test_api_error_falls_back(self):
        p = self._make()
        with patch("providers.grid.eia.http.get", side_effect=Exception("timeout")):
            result = p.get_intensity(None, None, 300.0, eia_respondent="NYIS")
        assert result["source"] == "static-fallback"

    def test_cache_hit(self):
        p = self._make()
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = self._eia_rows()

        with patch("providers.grid.eia.http.get", return_value=mock_resp) as mock_get:
            p.get_intensity(None, None, 300.0, eia_respondent="NYIS")
            p.get_intensity(None, None, 300.0, eia_respondent="NYIS")
        assert mock_get.call_count == 1

    def test_health_check_true_with_key(self):
        assert self._make().health_check() is True

    def test_health_check_false_without_key(self):
        assert EIAGridIntensityProvider(api_key="").health_check() is False

    def test_source_label(self):
        assert self._make().source_label == "eia"

    def test_get_hourly_intensity_returns_24_entries(self):
        p = self._make()
        # Build 24 hours of data
        rows = []
        for h in range(24):
            period = f"2026-12-01T{h:02d}"
            rows.extend([
                {"period": period, "fueltype": "GAS", "value": "100"},
                {"period": period, "fueltype": "WND", "value": "50"},
            ])
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = {"response": {"data": rows}}

        with patch("providers.grid.eia.http.get", return_value=mock_resp):
            result = p.get_hourly_intensity("NYIS", days=1)

        assert len(result) == 24
        assert all("hour" in r and "intensity_gco2_kwh" in r for r in result)

    def test_get_hourly_no_key_returns_empty(self):
        p = EIAGridIntensityProvider(api_key="")
        assert p.get_hourly_intensity("NYIS") == []

    def test_get_intensity_cached_uses_cache(self):
        p = self._make()
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = self._eia_rows()

        with patch("providers.grid.eia.http.get", return_value=mock_resp):
            p.get_intensity(None, None, 300.0, eia_respondent="NYIS")
            cached = p.get_intensity_cached(None, None, 300.0, eia_respondent="NYIS")

        assert cached["source"] == "eia-live"

    def test_zero_total_mwh_falls_back(self):
        p = self._make()
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        # All zero values
        mock_resp.json.return_value = {"response": {"data": [
            {"period": "2026-12-01T12", "fueltype": "GAS", "value": "0"},
        ]}}
        with patch("providers.grid.eia.http.get", return_value=mock_resp):
            result = p.get_intensity(None, None, 300.0, eia_respondent="NYIS")
        assert result["source"] == "static-fallback"
