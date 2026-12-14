"""
Tests for providers/__init__.py — build_providers() factory, config dataclasses,
and the top-level base.py re-export hub.
"""
import os
from unittest.mock import patch

import pytest

from providers import (
    build_providers,
    Providers,
    KubernetesConfig,
    GridConfig,
    # ABCs
    GridIntensityProvider,
    MetricsProvider,
    FunctionalUnitProvider,
    ReplicaProvider,
    EmbodiedCarbonProvider,
    CloudPricingProvider,
    # Concrete grid
    StaticFallbackProvider,
    ElectricityMapsProvider,
    WattTimeProvider,
    EIAGridIntensityProvider,
    # Concrete metrics
    NullMetricsProvider,
    CompositeMetricsProvider,
    PrometheusProvider,
    DigitalOceanMetricsProvider,
    # Concrete replicas
    NullReplicaProvider,
    KubernetesProvider,
    # Concrete functional units
    ConfigFallbackProvider,
    ADOProvider,
    YouTubeProvider,
    CloudflareFunctionalUnitProvider,
    GA4Provider,
    # Concrete embodied + pricing
    BoaviztaProvider,
    LiveCloudPricing,
)


# ── Re-export smoke tests ─────────────────────────────────────────────────────

class TestReExports:
    """Everything importable from providers/ and providers.base should work."""

    def test_all_abcs_importable_from_base(self):
        from providers.base import (
            GridIntensityProvider,
            MetricsProvider,
            ReplicaProvider,
            EmbodiedCarbonProvider,
            CloudPricingProvider,
            FunctionalUnitProvider,
            GridIntensityResult,
            MetricsResult,
            _static_intensity,
        )

    def test_grid_importable_from_subfolder(self):
        from providers.grid import (
            GridIntensityProvider,
            ElectricityMapsProvider,
            WattTimeProvider,
            EIAGridIntensityProvider,
            StaticFallbackProvider,
        )

    def test_metrics_importable_from_subfolder(self):
        from providers.metrics import (
            MetricsProvider,
            PrometheusProvider,
            NullMetricsProvider,
            CompositeMetricsProvider,
            DigitalOceanMetricsProvider,
        )

    def test_replicas_importable_from_subfolder(self):
        from providers.replicas import ReplicaProvider, KubernetesProvider, NullReplicaProvider

    def test_embodied_importable_from_subfolder(self):
        from providers.embodied import EmbodiedCarbonProvider, BoaviztaProvider

    def test_pricing_importable_from_subfolder(self):
        from providers.pricing import CloudPricingProvider, LiveCloudPricing

    def test_functional_units_importable_from_subfolder(self):
        from providers.functional_units import (
            FunctionalUnitProvider,
            ADOProvider,
            CloudflareFunctionalUnitProvider,
            ConfigFallbackProvider,
            GA4Provider,
            YouTubeProvider,
        )


# ── KubernetesConfig ──────────────────────────────────────────────────────────

class TestKubernetesConfig:
    def test_defaults(self):
        cfg = KubernetesConfig()
        assert cfg.kubectl_path == "kubectl"
        assert cfg.kubeconfig == ""
        assert cfg.pod_prefix == "ucp-metrics"
        assert cfg.pod_patterns == {}
        assert cfg.app_deployments == {}

    def test_from_env_reads_variables(self):
        env = {
            "KUBECTL_PATH":   "/usr/local/bin/kubectl",
            "KUBECONFIG":     "/home/user/.kube/config",
            "PROMETHEUS_POD": "my-prometheus",
            "APP_NAMESPACE":  "production",
        }
        with patch.dict(os.environ, env):
            cfg = KubernetesConfig.from_env()

        assert cfg.kubectl_path  == "/usr/local/bin/kubectl"
        assert cfg.kubeconfig    == "/home/user/.kube/config"
        assert cfg.pod_prefix    == "my-prometheus"
        assert cfg.app_namespace == "production"

    def test_from_env_defaults_when_vars_absent(self):
        with patch.dict(os.environ, {}, clear=True):
            cfg = KubernetesConfig.from_env()
        assert cfg.kubectl_path == "kubectl"
        assert cfg.kubeconfig == ""


# ── GridConfig ────────────────────────────────────────────────────────────────

class TestGridConfig:
    def test_defaults(self):
        cfg = GridConfig()
        assert cfg.provider == "electricitymaps"
        assert cfg.em_token == ""
        assert cfg.eia_key  == ""

    def test_from_env_reads_variables(self):
        env = {
            "GRID_PROVIDER":           "eia",
            "ELECTRICITY_MAPS_TOKEN":  "em-tok",
            "WATTTIME_USER":           "wtuser",
            "WATTTIME_PASS":           "wtpass",
            "EIA_API_KEY":             "eia-key",
        }
        with patch.dict(os.environ, env):
            cfg = GridConfig.from_env()

        assert cfg.provider == "eia"
        assert cfg.em_token == "em-tok"
        assert cfg.wt_user  == "wtuser"
        assert cfg.wt_pass  == "wtpass"
        assert cfg.eia_key  == "eia-key"

    def test_from_env_defaults_when_vars_absent(self):
        with patch.dict(os.environ, {}, clear=True):
            cfg = GridConfig.from_env()
        assert cfg.provider == "electricitymaps"
        assert cfg.em_token == ""
        assert cfg.eia_key  == ""


# ── build_providers() ─────────────────────────────────────────────────────────

class TestBuildProviders:
    def _build(self, **kwargs):
        return build_providers(**kwargs)

    def test_returns_providers_instance(self):
        p = self._build()
        assert isinstance(p, Providers)

    def test_all_fields_present(self):
        p = self._build()
        assert p.grid is not None
        assert p.metrics is not None
        assert isinstance(p.functional_units, list)
        assert p.replicas is not None

    # Grid selection

    def test_no_credentials_gives_static_fallback(self):
        p = self._build(grid=GridConfig(provider="static"))
        assert isinstance(p.grid, StaticFallbackProvider)

    def test_em_token_gives_electricity_maps(self):
        p = self._build(grid=GridConfig(provider="electricitymaps", em_token="tok"))
        assert isinstance(p.grid, ElectricityMapsProvider)

    def test_watttime_credentials_give_watttime(self):
        p = self._build(grid=GridConfig(provider="watttime", wt_user="u", wt_pass="p"))
        assert isinstance(p.grid, WattTimeProvider)

    def test_eia_key_populates_eia_field(self):
        p = self._build(grid=GridConfig(eia_key="key"))
        assert isinstance(p.eia, EIAGridIntensityProvider)

    def test_no_eia_key_gives_none_eia(self):
        p = self._build(grid=GridConfig(eia_key=""))
        assert p.eia is None

    def test_em_token_populates_em_field(self):
        p = self._build(grid=GridConfig(em_token="tok"))
        assert isinstance(p.em, ElectricityMapsProvider)

    def test_no_em_token_gives_none_em(self):
        p = self._build(grid=GridConfig(em_token=""))
        assert p.em is None

    def test_wt_credentials_populate_wt_field(self):
        p = self._build(grid=GridConfig(wt_user="u", wt_pass="p"))
        assert isinstance(p.wt, WattTimeProvider)

    def test_missing_wt_creds_gives_none_wt(self):
        p = self._build(grid=GridConfig(wt_user="", wt_pass=""))
        assert p.wt is None

    # Metrics

    def test_no_k8s_config_gives_null_metrics(self):
        p = self._build(kubernetes=KubernetesConfig(kubeconfig=""))
        assert isinstance(p.metrics, NullMetricsProvider)

    def test_do_token_adds_do_metrics(self):
        p = self._build(do_api_token="do-tok", apps_configs={"app": {}})
        # With only DO token (no k8s), metrics is a composite wrapping DO, or just DO
        assert isinstance(p.metrics, (CompositeMetricsProvider, DigitalOceanMetricsProvider))

    # Functional units

    def test_config_fallback_always_last(self):
        p = self._build()
        assert isinstance(p.functional_units[-1], ConfigFallbackProvider)

    def test_config_fallback_only_when_no_creds(self):
        # Clear every credential env var so the factory sees no live providers
        clean_env = {
            "GA4_PROPERTY_ID": "", "ADO_PAT": "", "ADO_ORG": "", "ADO_ORGS": "",
            "CF_API_TOKEN": "", "DO_API_TOKEN": "", "YOUTUBE_API_KEY": "",
        }
        with patch.dict(os.environ, clean_env):
            p = build_providers(
                ga4_property_id = "",
                ado_pat         = "",
                ado_org_list    = [],
                cf_api_token    = "",
                do_api_token    = "",
                youtube_api_key = "",
            )
        assert len(p.functional_units) == 1
        assert isinstance(p.functional_units[0], ConfigFallbackProvider)

    def test_ado_provider_added_with_creds(self):
        p = self._build(ado_pat="pat", ado_org_list=["myorg"])
        types = [type(fu) for fu in p.functional_units]
        assert ADOProvider in types

    def test_youtube_provider_added_with_key(self):
        p = self._build(youtube_api_key="yt-key")
        types = [type(fu) for fu in p.functional_units]
        assert YouTubeProvider in types

    def test_cloudflare_provider_added_with_token(self):
        p = self._build(cf_api_token="cf-tok")
        types = [type(fu) for fu in p.functional_units]
        assert CloudflareFunctionalUnitProvider in types

    def test_ga4_provider_added_with_property_id(self):
        p = self._build(ga4_property_id="12345")
        types = [type(fu) for fu in p.functional_units]
        assert GA4Provider in types

    def test_all_functional_unit_providers_ordered(self):
        p = self._build(
            ado_pat        = "pat",
            ado_org_list   = ["org"],
            cf_api_token   = "cf-tok",
            youtube_api_key= "yt-key",
            ga4_property_id= "ga4-id",
        )
        types = [type(fu) for fu in p.functional_units]
        # ADO, CF, YouTube, GA4, ConfigFallback — in that priority order
        assert types.index(ADOProvider)                    < types.index(ConfigFallbackProvider)
        assert types.index(CloudflareFunctionalUnitProvider) < types.index(ConfigFallbackProvider)
        assert types.index(YouTubeProvider)                < types.index(ConfigFallbackProvider)
        assert types.index(GA4Provider)                    < types.index(ConfigFallbackProvider)

    # Replicas

    def test_no_k8s_config_gives_null_replicas(self):
        p = self._build(kubernetes=KubernetesConfig(kubeconfig=""))
        assert isinstance(p.replicas, NullReplicaProvider)

    def test_k8s_config_with_deployments_gives_k8s_provider(self):
        k8s = KubernetesConfig(
            kubeconfig      = "~/.kube/config",
            app_deployments = {"myapp": "myapp-deploy"},
        )
        p = self._build(kubernetes=k8s)
        assert isinstance(p.replicas, KubernetesProvider)

    # ABCs respected

    def test_grid_is_grid_intensity_provider(self):
        p = self._build()
        assert isinstance(p.grid, GridIntensityProvider)

    def test_metrics_is_metrics_provider(self):
        p = self._build()
        assert isinstance(p.metrics, MetricsProvider)

    def test_replicas_is_replica_provider(self):
        p = self._build()
        assert isinstance(p.replicas, ReplicaProvider)

    def test_all_functional_units_are_fu_providers(self):
        p = self._build(ado_pat="pat", ado_org_list=["org"])
        for fu in p.functional_units:
            assert isinstance(fu, FunctionalUnitProvider)
