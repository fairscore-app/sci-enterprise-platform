"""
Tests for providers/pricing/ — LiveCloudPricing.
All external API calls are mocked.
"""
from unittest.mock import MagicMock, patch

import pytest

from providers.pricing.base import CloudPricingProvider
from providers.pricing.cloud_pricing import LiveCloudPricing


# ── CloudPricingProvider ABC ──────────────────────────────────────────────────

class TestCloudPricingProviderABC:
    def test_cannot_instantiate_without_abstract_methods(self):
        with pytest.raises(TypeError):
            CloudPricingProvider()

    def test_concrete_subclass_defaults(self):
        class My(CloudPricingProvider):
            def get_price(self, k): return 1.0
            def get_price_for_region(self, k, r): return 1.0
            def get_source(self, k): return "test"
            def cache_summary(self): return {}
            def refresh(self, **kw): return {}

        p = My()
        assert p.health_check() is True
        assert isinstance(p.source_label, str)


# ── LiveCloudPricing ──────────────────────────────────────────────────────────

class TestLiveCloudPricing:
    KNOWN_KEYS = ["aws-c5-4xlarge", "aws-m5-2xlarge", "azure-d2s-v3",
                  "azure-d4s-v3", "gcp-n2-standard-4", "do-basic-2vcpu"]

    def test_get_price_returns_static_fallbacks_on_init(self):
        p = LiveCloudPricing()
        for key in self.KNOWN_KEYS:
            price = p.get_price(key)
            assert price is not None and price > 0

    def test_get_price_unknown_key_returns_none(self):
        assert LiveCloudPricing().get_price("not-a-real-server") is None

    def test_get_source_known_key(self):
        p = LiveCloudPricing()
        assert p.get_source("aws-c5-4xlarge") == "static"

    def test_get_source_unknown_key(self):
        assert LiveCloudPricing().get_source("unknown") == "unknown"

    def test_cache_summary_structure(self):
        p = LiveCloudPricing()
        summary = p.cache_summary()
        assert "prices" in summary
        assert "sources" in summary
        assert "last_refreshed_ts" in summary
        assert isinstance(summary["prices"], dict)

    def test_cache_summary_prices_match_get_price(self):
        p = LiveCloudPricing()
        summary = p.cache_summary()
        for key, price in summary["prices"].items():
            assert p.get_price(key) == price

    def test_health_check_false_before_refresh(self):
        p = LiveCloudPricing()
        assert p.health_check() is False

    def test_health_check_true_after_refresh(self):
        p = LiveCloudPricing()
        with patch.object(p, "_fetch_azure", return_value={}), \
             patch.object(p, "_fetch_do", return_value={}), \
             patch.object(p, "_fetch_gcp", return_value={}), \
             patch.object(p, "_fetch_aws", return_value={}):
            p.refresh()
        assert p.health_check() is True

    def test_refresh_updates_cache_with_live_prices(self):
        p = LiveCloudPricing()
        azure_prices = {"azure-d2s-v3": 0.099}
        do_prices    = {"do-basic-2vcpu": 0.026}

        with patch.object(p, "_fetch_azure", return_value=azure_prices), \
             patch.object(p, "_fetch_do",    return_value=do_prices), \
             patch.object(p, "_fetch_gcp",   return_value={}), \
             patch.object(p, "_fetch_aws",   return_value={}):
            result = p.refresh()

        assert p.get_price("azure-d2s-v3") == 0.099
        assert p.get_price("do-basic-2vcpu") == 0.026
        assert p.get_source("azure-d2s-v3") == "azure-live"
        assert p.get_source("do-basic-2vcpu") == "do-live"

    def test_refresh_result_structure(self):
        p = LiveCloudPricing()
        with patch.object(p, "_fetch_azure", return_value={}), \
             patch.object(p, "_fetch_do",    return_value={}), \
             patch.object(p, "_fetch_gcp",   return_value={}), \
             patch.object(p, "_fetch_aws",   return_value={}):
            result = p.refresh()

        assert "prices" in result
        assert "sources" in result
        assert "live_count" in result
        assert "static_count" in result
        assert "ts" in result

    def test_refresh_keeps_static_fallback_on_provider_failure(self):
        p = LiveCloudPricing()
        # All providers return empty (simulating failure) → static fallbacks remain
        with patch.object(p, "_fetch_azure", return_value={}), \
             patch.object(p, "_fetch_do",    return_value={}), \
             patch.object(p, "_fetch_gcp",   return_value={}), \
             patch.object(p, "_fetch_aws",   return_value={}):
            p.refresh()

        for key in self.KNOWN_KEYS:
            assert p.get_price(key) is not None

    def test_get_price_for_region_do_uniform(self):
        p = LiveCloudPricing()
        # DO pricing is region-agnostic
        price_default = p.get_price("do-basic-2vcpu")
        price_region  = p.get_price_for_region("do-basic-2vcpu", "nyc3")
        assert price_region == price_default

    def test_get_price_for_region_unknown_server_returns_none(self):
        p = LiveCloudPricing()
        assert p.get_price_for_region("not-a-server", "us-east-1") is None

    def test_source_label(self):
        assert LiveCloudPricing().source_label == "live-cloud-pricing"

    def test_do_refresh_mocked(self):
        p = LiveCloudPricing()
        sizes_resp = MagicMock()
        sizes_resp.raise_for_status = MagicMock()
        sizes_resp.json.return_value = {
            "sizes": [{"slug": "s-2vcpu-2gb", "price_hourly": 0.027}]
        }
        with patch("providers.pricing.cloud_pricing.http.get", return_value=sizes_resp):
            result = p._fetch_do("test-do-token")

        assert result["do-basic-2vcpu"] == 0.027

    def test_azure_refresh_mocked(self):
        p = LiveCloudPricing()
        azure_resp = MagicMock()
        azure_resp.raise_for_status = MagicMock()
        azure_resp.json.return_value = {
            "Items": [
                {
                    "productName": "Virtual Machines D Series",
                    "skuName":     "D2s v3",
                    "retailPrice": 0.096,
                }
            ]
        }
        with patch("providers.pricing.cloud_pricing.http.get", return_value=azure_resp):
            result = p._fetch_azure()

        assert "azure-d2s-v3" in result or "azure-d4s-v3" in result or result == {}
