"""
Tests for providers/embodied/ — BoaviztaProvider.
HTTP calls are mocked.
"""
from unittest.mock import MagicMock, patch

import pytest

from providers.embodied.base import EmbodiedCarbonProvider
from providers.embodied.boavizta import BoaviztaProvider


# ── EmbodiedCarbonProvider ABC ────────────────────────────────────────────────

class TestEmbodiedCarbonProviderABC:
    def test_cannot_instantiate_without_get_embodied_carbon(self):
        with pytest.raises(TypeError):
            EmbodiedCarbonProvider()

    def test_concrete_subclass_defaults(self):
        class My(EmbodiedCarbonProvider):
            def get_embodied_carbon(self, provider, instance_type, cpu_utilization_percent=50.0):
                return 1000.0

        p = My()
        assert p.health_check() is True
        assert isinstance(p.source_label, str)


# ── BoaviztaProvider ──────────────────────────────────────────────────────────

class TestBoaviztaProvider:
    def _make_resp(self, kg_value):
        m = MagicMock()
        m.ok = True
        m.json.return_value = {
            "impacts": {"gwp": {"embedded": {"value": kg_value}}}
        }
        return m

    def test_unsupported_provider_returns_none(self):
        p = BoaviztaProvider()
        assert p.get_embodied_carbon("DigitalOcean", "s-2vcpu-4gb") is None
        assert p.get_embodied_carbon("OnPrem", "vsphere-worker") is None

    def test_aws_vendor_mapping(self):
        p = BoaviztaProvider()
        with patch("providers.embodied.boavizta.requests.get", return_value=self._make_resp(0.5)) as mock_get:
            result = p.get_embodied_carbon("AWS", "c5.4xlarge")
        assert result == 500.0  # 0.5 kg → 500 g
        called_params = mock_get.call_args[1]["params"]
        assert called_params["provider"] == "aws"

    def test_azure_vendor_mapping(self):
        p = BoaviztaProvider()
        with patch("providers.embodied.boavizta.requests.get", return_value=self._make_resp(0.2)) as mock_get:
            p.get_embodied_carbon("Azure", "Standard_D4s_v3")
        called_params = mock_get.call_args[1]["params"]
        assert called_params["provider"] == "azure"

    def test_gcp_vendor_mapping(self):
        p = BoaviztaProvider()
        with patch("providers.embodied.boavizta.requests.get", return_value=self._make_resp(0.3)) as mock_get:
            p.get_embodied_carbon("GCP", "n2-standard-4")
            p.get_embodied_carbon("Google", "n2-standard-4")
        # Both GCP and Google should map to "gcp"
        for call in mock_get.call_args_list:
            assert call[1]["params"]["provider"] == "gcp"

    def test_kg_to_grams_conversion(self):
        p = BoaviztaProvider()
        with patch("providers.embodied.boavizta.requests.get", return_value=self._make_resp(1.0)):
            result = p.get_embodied_carbon("AWS", "m5.2xlarge")
        assert result == 1000.0

    def test_cpu_utilization_passed_through(self):
        p = BoaviztaProvider()
        with patch("providers.embodied.boavizta.requests.get", return_value=self._make_resp(0.5)) as mock_get:
            p.get_embodied_carbon("AWS", "m5.2xlarge", cpu_utilization_percent=75.0)
        called_params = mock_get.call_args[1]["params"]
        assert called_params["usage[time_workload]"] == 75.0

    def test_api_not_ok_returns_none(self):
        p = BoaviztaProvider()
        m = MagicMock()
        m.ok = False
        with patch("providers.embodied.boavizta.requests.get", return_value=m):
            assert p.get_embodied_carbon("AWS", "m5.2xlarge") is None

    def test_missing_gwp_value_returns_none(self):
        p = BoaviztaProvider()
        m = MagicMock()
        m.ok = True
        m.json.return_value = {"impacts": {}}
        with patch("providers.embodied.boavizta.requests.get", return_value=m):
            assert p.get_embodied_carbon("AWS", "m5.2xlarge") is None

    def test_network_exception_returns_none(self):
        p = BoaviztaProvider()
        with patch("providers.embodied.boavizta.requests.get", side_effect=Exception("timeout")):
            assert p.get_embodied_carbon("AWS", "m5.2xlarge") is None

    def test_source_label(self):
        assert BoaviztaProvider().source_label == "boavizta"

    def test_health_check(self):
        assert BoaviztaProvider().health_check() is True
