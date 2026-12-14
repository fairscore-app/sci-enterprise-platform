"""
Tests for providers/metrics/ — all metrics providers.
Subprocess and HTTP calls are mocked.
"""
from unittest.mock import MagicMock, patch

import pytest

from providers.metrics.base import MetricsProvider, MetricsResult
from providers.metrics.null import NullMetricsProvider
from providers.metrics.composite import CompositeMetricsProvider
from providers.metrics.digitalocean import DigitalOceanMetricsProvider


# ── MetricsProvider ABC ───────────────────────────────────────────────────────

class TestMetricsProviderABC:
    def test_cannot_instantiate_without_get_metrics(self):
        with pytest.raises(TypeError):
            MetricsProvider()

    def test_concrete_subclass_ok(self):
        class My(MetricsProvider):
            def get_metrics(self, app_name):
                return None

        p = My()
        assert p.health_check() is True
        assert isinstance(p.source_label, str)


# ── NullMetricsProvider ───────────────────────────────────────────────────────

class TestNullMetricsProvider:
    def test_always_returns_none(self):
        p = NullMetricsProvider()
        assert p.get_metrics("any-app") is None

    def test_source_label(self):
        assert NullMetricsProvider().source_label == "static-config"

    def test_health_check(self):
        assert NullMetricsProvider().health_check() is True


# ── CompositeMetricsProvider ──────────────────────────────────────────────────

class TestCompositeMetricsProvider:
    def _metrics(self, cpu=50.0, mem=60.0, net=0.001, source="test"):
        return {
            "cpu_utilization_percent":    cpu,
            "memory_utilization_percent": mem,
            "network_egress_gbps":        net,
            "source":                     source,
            "timestamp":                  "2026-01-01T00:00:00+00:00",
        }

    def test_first_non_none_wins(self):
        a = MagicMock(spec=MetricsProvider)
        b = MagicMock(spec=MetricsProvider)
        a.get_metrics.return_value = self._metrics(source="a")
        b.get_metrics.return_value = self._metrics(source="b")

        result = CompositeMetricsProvider([a, b]).get_metrics("app")
        assert result["source"] == "a"
        b.get_metrics.assert_not_called()

    def test_skips_none_providers(self):
        a = MagicMock(spec=MetricsProvider)
        b = MagicMock(spec=MetricsProvider)
        a.get_metrics.return_value = None
        b.get_metrics.return_value = self._metrics(source="b")

        result = CompositeMetricsProvider([a, b]).get_metrics("app")
        assert result["source"] == "b"

    def test_all_none_returns_none(self):
        a = MagicMock(spec=MetricsProvider)
        a.get_metrics.return_value = None
        assert CompositeMetricsProvider([a]).get_metrics("app") is None

    def test_empty_list_returns_none(self):
        assert CompositeMetricsProvider([]).get_metrics("app") is None

    def test_source_label(self):
        assert CompositeMetricsProvider([]).source_label == "composite"


# ── DigitalOceanMetricsProvider ───────────────────────────────────────────────

class TestDigitalOceanMetricsProvider:
    def _make(self, token="do-tok", apps=None):
        apps = apps or {"myapp": {"do_droplet_id": "12345"}}
        return DigitalOceanMetricsProvider(api_token=token, apps_configs=apps)

    def _cpu_response(self, idle_values=None):
        """Build a fake DO CPU monitoring API response."""
        if idle_values is None:
            idle_values = [(1000.0, 800.0), (1060.0, 848.0)]  # ~20% CPU (idle went from 800→848 out of 60s total)
        # We'll use a simpler approach: return raw series data
        return {
            "data": {
                "result": [
                    {
                        "metric": {"mode": "idle"},
                        "values": [[v[0], str(v[1])] for v in idle_values],
                    },
                    {
                        "metric": {"mode": "user"},
                        "values": [[v[0], str(v[1] * 0.1)] for v in idle_values],
                    },
                ]
            }
        }

    def test_no_token_returns_none(self):
        p = DigitalOceanMetricsProvider(api_token="", apps_configs={"myapp": {"do_droplet_id": "1"}})
        assert p.get_metrics("myapp") is None

    def test_no_droplet_id_returns_none(self):
        p = self._make(apps={"myapp": {}})
        assert p.get_metrics("myapp") is None

    def test_unknown_app_returns_none(self):
        p = self._make()
        assert p.get_metrics("unknown-app") is None

    def test_health_check_true_with_token(self):
        assert self._make().health_check() is True

    def test_health_check_false_without_token(self):
        p = DigitalOceanMetricsProvider(api_token="", apps_configs={})
        assert p.health_check() is False

    def test_source_label(self):
        assert self._make().source_label == "digitalocean-live"

    def test_api_failure_returns_none(self):
        p = self._make()
        with patch("providers.metrics.digitalocean.http.get", side_effect=Exception("network error")):
            assert p.get_metrics("myapp") is None

    def test_successful_metrics(self):
        p = self._make()

        # Timestamps: t=1000 and t=1060 (60s window)
        # idle: 800 → 850 (delta=50), user: 100 → 110 (delta=10)
        # total_delta = 60, idle_delta = 50 → cpu = (1 - 50/60) * 100 ≈ 16.67%
        cpu_data = {
            "data": {
                "result": [
                    {"metric": {"mode": "idle"}, "values": [[1000.0, "800"], [1060.0, "850"]]},
                    {"metric": {"mode": "user"}, "values": [[1000.0, "100"], [1060.0, "110"]]},
                ]
            }
        }
        mem_total = {"data": {"result": [{"values": [[1000.0, "8589934592"]]}]}}   # 8 GB
        mem_avail = {"data": {"result": [{"values": [[1000.0, "4294967296"]]}]}}   # 4 GB → 50% used
        bw_data   = {"data": {"result": [{"values": [[1000.0, "1000000"]]}]}}       # 1 Mbps
        droplet   = {"droplet": {"vcpus": 2, "memory": 4096}}                      # 2 vCPU, 4 GB
        sizes     = {"sizes": [{"slug": "s-2vcpu-2gb", "price_hourly": 0.025}]}

        responses = [cpu_data, droplet, bw_data, mem_total, mem_avail]

        def mock_get(url, **kwargs):
            m = MagicMock()
            m.raise_for_status = MagicMock()
            if "cpu" in url:
                m.json.return_value = cpu_data
            elif "droplets" in url:
                m.json.return_value = droplet
            elif "bandwidth" in url:
                m.json.return_value = bw_data
            elif "memory_total" in url:
                m.json.return_value = mem_total
            elif "memory_available" in url:
                m.json.return_value = mem_avail
            else:
                m.json.return_value = {}
            return m

        with patch("providers.metrics.digitalocean.http.get", side_effect=mock_get):
            result = p.get_metrics("myapp")

        assert result is not None
        assert 0 <= result["cpu_utilization_percent"] <= 100
        assert 0 <= result["memory_utilization_percent"] <= 100
        assert result["source"] == "digitalocean-live"
        assert "timestamp" in result

    def test_cache_hit(self):
        p = self._make()

        def mock_get(url, **kwargs):
            m = MagicMock()
            m.raise_for_status = MagicMock()
            if "cpu" in url:
                m.json.return_value = {
                    "data": {"result": [
                        {"metric": {"mode": "idle"}, "values": [[1000.0, "800"], [1060.0, "850"]]},
                        {"metric": {"mode": "user"}, "values": [[1000.0, "100"], [1060.0, "110"]]},
                    ]}
                }
            elif "droplets" in url:
                m.json.return_value = {"droplet": {"vcpus": 2, "memory": 4096}}
            elif "bandwidth" in url:
                m.json.return_value = {"data": {"result": []}}
            elif "memory_total" in url:
                m.json.return_value = {"data": {"result": [{"values": [[1000.0, "8000000000"]]}]}}
            elif "memory_available" in url:
                m.json.return_value = {"data": {"result": [{"values": [[1000.0, "4000000000"]]}]}}
            return m

        with patch("providers.metrics.digitalocean.http.get", side_effect=mock_get) as mock:
            p.get_metrics("myapp")
            call_count_first = mock.call_count
            p.get_metrics("myapp")

        assert mock.call_count == call_count_first  # no additional calls on cache hit
