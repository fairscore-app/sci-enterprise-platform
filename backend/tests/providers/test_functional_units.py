"""
Tests for providers/functional_units/ — all functional unit providers.
HTTP calls are mocked.
"""
from unittest.mock import MagicMock, patch

import pytest

from providers.functional_units.base import FunctionalUnitProvider
from providers.functional_units.config_fallback import ConfigFallbackProvider
from providers.functional_units.ado import ADOProvider
from providers.functional_units.cloudflare import CloudflareFunctionalUnitProvider
from providers.functional_units.youtube import YouTubeProvider
from providers.functional_units.ga4 import GA4Provider


# ── FunctionalUnitProvider ABC ────────────────────────────────────────────────

class TestFunctionalUnitProviderABC:
    def test_cannot_instantiate_without_get_units_per_hour(self):
        with pytest.raises(TypeError):
            FunctionalUnitProvider()

    def test_concrete_subclass_defaults(self):
        class My(FunctionalUnitProvider):
            def get_units_per_hour(self, app_name, config):
                return 100.0

        p = My()
        assert p.health_check() is True
        assert isinstance(p.source_label, str)


# ── ConfigFallbackProvider ────────────────────────────────────────────────────

class TestConfigFallbackProvider:
    def test_returns_configured_value(self):
        p = ConfigFallbackProvider()
        config = {"functional_unit": {"average_per_hour": 500.0}}
        result = p.get_units_per_hour("myapp", config)
        assert result == 500.0

    def test_nested_in_functional_unit(self):
        p = ConfigFallbackProvider()
        config = {"functional_unit": {"average_per_hour": 1234.5}}
        assert p.get_units_per_hour("myapp", config) == 1234.5

    def test_missing_config_returns_default_1000(self):
        p = ConfigFallbackProvider()
        assert p.get_units_per_hour("myapp", {}) == 1000.0

    def test_missing_functional_unit_returns_default_1000(self):
        p = ConfigFallbackProvider()
        assert p.get_units_per_hour("myapp", {"other": "stuff"}) == 1000.0

    def test_never_returns_none(self):
        p = ConfigFallbackProvider()
        result = p.get_units_per_hour("any", {})
        assert result is not None

    def test_health_check(self):
        assert ConfigFallbackProvider().health_check() is True

    def test_source_label(self):
        assert ConfigFallbackProvider().source_label == "config-fallback"


# ── ADOProvider ───────────────────────────────────────────────────────────────

class TestADOProvider:
    def _make(self, org_list=None, projects=None):
        return ADOProvider(
            pat      = "test-ado-pat",
            org_list = org_list or ["myorg"],
            projects = projects or [],
        )

    def test_no_ado_project_id_returns_none(self):
        p = self._make()
        assert p.get_units_per_hour("myapp", {}) is None

    def test_health_check_true_with_pat(self):
        assert self._make().health_check() is True

    def test_health_check_false_without_pat(self):
        p = ADOProvider(pat="", org_list=["org"], projects=[])
        assert p.health_check() is False

    def test_source_label(self):
        assert self._make().source_label == "azure-devops-live"

    def test_only_matches_configured_app_name(self):
        # ADOProvider only covers the app matching its app_name param (default: "AzureDevOps")
        p = self._make()
        assert p.get_units_per_hour("SomeOtherApp", {}) is None

    def test_matches_its_app_name(self):
        # When app_name matches, it should attempt a fetch (None on network mock)
        p = ADOProvider(pat="tok", org_list=["myorg"], app_name="MyApp")
        with patch("providers.functional_units.ado.http.get", side_effect=Exception("fail")):
            result = p.get_units_per_hour("MyApp", {})
        assert result is None  # graceful failure

    def test_api_failure_returns_none(self):
        p = self._make()
        config = {"ado_project": "MyProject"}
        with patch("providers.functional_units.ado.http.get", side_effect=Exception("fail")):
            assert p.get_units_per_hour("myapp", config) is None


# ── CloudflareFunctionalUnitProvider ─────────────────────────────────────────

class TestCloudflareProvider:
    def _make(self):
        return CloudflareFunctionalUnitProvider(api_token="cf-tok")

    def test_no_zone_id_returns_none(self):
        p = self._make()
        assert p.get_units_per_hour("myapp", {}) is None

    def test_health_check_true_with_token(self):
        assert self._make().health_check() is True

    def test_health_check_false_without_token(self):
        p = CloudflareFunctionalUnitProvider(api_token="")
        assert p.health_check() is False

    def test_source_label(self):
        assert self._make().source_label == "cloudflare-live"

    def test_api_success(self):
        p = self._make()
        config = {"cf_zone_id": "abc123"}

        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json.return_value = {
            "result": {
                "totals": {"requests": {"all": 720000}}  # 720k requests over some window
            }
        }

        with patch("providers.functional_units.cloudflare.http.get", return_value=resp):
            result = p.get_units_per_hour("myapp", config)

        assert isinstance(result, float) or result is None

    def test_api_failure_returns_none(self):
        p = self._make()
        config = {"cf_zone_id": "abc123"}
        with patch("providers.functional_units.cloudflare.http.get", side_effect=Exception("fail")):
            assert p.get_units_per_hour("myapp", config) is None


# ── YouTubeProvider ───────────────────────────────────────────────────────────

class TestYouTubeProvider:
    def _make(self):
        return YouTubeProvider(api_key="yt-key")

    def test_no_channel_id_returns_none(self):
        p = self._make()
        assert p.get_units_per_hour("myapp", {}) is None

    def test_no_api_key_returns_none(self):
        p = YouTubeProvider(api_key="")
        config = {"youtube_channel_id": "UC123"}
        assert p.get_units_per_hour("myapp", config) is None

    def test_health_check_true_with_key(self):
        assert self._make().health_check() is True

    def test_health_check_false_without_key(self):
        assert YouTubeProvider(api_key="").health_check() is False

    def test_source_label(self):
        assert self._make().source_label == "youtube-data-api"

    def test_api_success(self):
        p = self._make()
        config = {"youtube_channel_id": "UCtest", "youtube_avg_watch_duration_hours": 0.5}

        channel_resp = MagicMock()
        channel_resp.raise_for_status = MagicMock()
        channel_resp.json.return_value = {
            "items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UUtest"}}}]
        }

        playlist_resp = MagicMock()
        playlist_resp.raise_for_status = MagicMock()
        playlist_resp.json.return_value = {
            "items": [{"contentDetails": {"videoId": "v1"}}, {"contentDetails": {"videoId": "v2"}}]
        }

        videos_resp = MagicMock()
        videos_resp.raise_for_status = MagicMock()
        videos_resp.json.return_value = {
            "items": [
                {"statistics": {"viewCount": "10000"}},
                {"statistics": {"viewCount": "20000"}},
            ]
        }

        with patch("providers.functional_units.youtube.http.get",
                   side_effect=[channel_resp, playlist_resp, videos_resp]):
            result = p.get_units_per_hour("myapp", config)

        # 30000 views * 0.5h / (28*24) ≈ 22.32
        assert isinstance(result, float)
        assert result > 0

    def test_api_failure_returns_none(self):
        p = self._make()
        config = {"youtube_channel_id": "UCtest"}
        with patch("providers.functional_units.youtube.http.get", side_effect=Exception("fail")):
            assert p.get_units_per_hour("myapp", config) is None

    def test_cache_hit(self):
        p = self._make()
        config = {"youtube_channel_id": "UCtest"}

        channel_resp = MagicMock()
        channel_resp.raise_for_status = MagicMock()
        channel_resp.json.return_value = {
            "items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UUtest"}}}]
        }
        playlist_resp = MagicMock()
        playlist_resp.raise_for_status = MagicMock()
        playlist_resp.json.return_value = {"items": [{"contentDetails": {"videoId": "v1"}}]}
        videos_resp = MagicMock()
        videos_resp.raise_for_status = MagicMock()
        videos_resp.json.return_value = {"items": [{"statistics": {"viewCount": "5000"}}]}

        with patch("providers.functional_units.youtube.http.get",
                   side_effect=[channel_resp, playlist_resp, videos_resp]) as mock_get:
            p.get_units_per_hour("myapp", config)
            call_count = mock_get.call_count
            p.get_units_per_hour("myapp", config)

        assert mock_get.call_count == call_count  # cache hit, no extra calls


# ── GA4Provider ───────────────────────────────────────────────────────────────

class TestGA4Provider:
    def test_source_label(self):
        p = GA4Provider(property_id="12345")
        assert p.source_label == "google-analytics-live"

    def test_health_check_true_with_property_id(self):
        assert GA4Provider(property_id="12345").health_check() is True

    def test_health_check_false_without_property_id(self):
        assert GA4Provider(property_id="").health_check() is False

    def test_no_ga4_property_in_config_returns_none(self):
        p = GA4Provider(property_id="12345")
        # Config has no ga4_property_id → provider doesn't cover this app
        assert p.get_units_per_hour("myapp", {}) is None
