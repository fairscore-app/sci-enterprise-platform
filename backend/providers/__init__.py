"""
providers/__init__.py
=====================
Public surface of the providers package.

Usage
-----
    from providers import build_providers, Providers

    p = build_providers()          # configured from environment variables
    grid_result = p.grid.get_intensity(zone, wt_region, fallback)

Swapping a provider (e.g. in tests)
------------------------------------
    from providers import build_providers
    from providers.grid import StaticFallbackProvider

    p = build_providers()
    p.grid = StaticFallbackProvider()   # no network calls

Adding a new provider
----------------------
  1. Create a module in the appropriate subfolder (grid/, metrics/,
     functional_units/, replicas/, embodied/, pricing/).
  2. Subclass the matching ABC from that subfolder's base.py.
  3. Register it in build_providers() below.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

# ── ABCs ──────────────────────────────────────────────────────────────────────
from .grid.base     import GridIntensityProvider, GridIntensityResult
from .metrics.base  import MetricsProvider
from .replicas.base import ReplicaProvider
from .embodied.base import EmbodiedCarbonProvider
from .pricing.base  import CloudPricingProvider
from .functional_units.base import FunctionalUnitProvider

# ── Grid ──────────────────────────────────────────────────────────────────────
from .grid import (
    ElectricityMapsProvider,
    EIAGridIntensityProvider,
    WattTimeProvider,
    StaticFallbackProvider,
)

# ── Metrics ───────────────────────────────────────────────────────────────────
from .metrics import (
    PrometheusProvider,
    NullMetricsProvider,
    CompositeMetricsProvider,
    DigitalOceanMetricsProvider,
)

# ── Functional units ──────────────────────────────────────────────────────────
from .functional_units import (
    ADOProvider,
    CloudflareFunctionalUnitProvider,
    ConfigFallbackProvider,
    GA4Provider,
    YouTubeProvider,
)

# ── Replicas ──────────────────────────────────────────────────────────────────
from .replicas import KubernetesProvider, NullReplicaProvider

# ── Embodied carbon ───────────────────────────────────────────────────────────
from .embodied import BoaviztaProvider

# ── Pricing ───────────────────────────────────────────────────────────────────
from .pricing import LiveCloudPricing

# ── Utilities ─────────────────────────────────────────────────────────────────
from .utilities import CacheStore, HistoricalTimeshiftingProvider

__all__ = [
    # ABCs
    "GridIntensityProvider",
    "GridIntensityResult",
    "MetricsProvider",
    "FunctionalUnitProvider",
    "ReplicaProvider",
    "EmbodiedCarbonProvider",
    "CloudPricingProvider",
    # Grid
    "ElectricityMapsProvider",
    "EIAGridIntensityProvider",
    "WattTimeProvider",
    "StaticFallbackProvider",
    # Metrics
    "PrometheusProvider",
    "NullMetricsProvider",
    "DigitalOceanMetricsProvider",
    "CompositeMetricsProvider",
    # Functional units
    "GA4Provider",
    "ADOProvider",
    "ConfigFallbackProvider",
    "CloudflareFunctionalUnitProvider",
    "YouTubeProvider",
    # Replicas
    "KubernetesProvider",
    "NullReplicaProvider",
    # Embodied carbon
    "BoaviztaProvider",
    # Pricing
    "LiveCloudPricing",
    # Utilities
    "CacheStore",
    "HistoricalTimeshiftingProvider",
    # Config dataclasses
    "KubernetesConfig",
    "GridConfig",
    # Factory
    "Providers",
    "build_providers",
]


# ── Config dataclasses ────────────────────────────────────────────────────────

@dataclass
class KubernetesConfig:
    """
    Configuration for Kubernetes-backed providers (Prometheus metrics +
    replica counts via kubectl).

    Use from_env() to populate from environment variables, or construct
    directly in tests with explicit values.
    """
    kubectl_path:    str            = "kubectl"
    kubeconfig:      str            = ""
    pod_prefix:      str            = "ucp-metrics"
    pod_patterns:    dict[str, str] = field(default_factory=dict)
    app_deployments: dict[str, str] = field(default_factory=dict)
    app_namespace:   str            = "your-namespace"

    @classmethod
    def from_env(cls) -> KubernetesConfig:
        return cls(
            kubectl_path  = os.getenv("KUBECTL_PATH",   "kubectl"),
            kubeconfig    = os.getenv("KUBECONFIG",     ""),
            pod_prefix    = os.getenv("PROMETHEUS_POD", "ucp-metrics"),
            app_namespace = os.getenv("APP_NAMESPACE",  "your-namespace"),
        )


@dataclass
class GridConfig:
    """
    Configuration for grid carbon intensity providers.

    provider selects the active live source:
      "electricitymaps" — requires em_token
      "watttime"        — requires wt_user + wt_pass
      "eia"             — requires eia_key (US grids only)
      "static"          — no credentials needed (always uses fallback_gco2)
    """
    provider: str = "electricitymaps"
    em_token: str = ""
    wt_user:  str = ""
    wt_pass:  str = ""
    eia_key:  str = ""

    @classmethod
    def from_env(cls) -> GridConfig:
        return cls(
            provider = os.getenv("GRID_PROVIDER", "electricitymaps").lower(),
            em_token = os.getenv("ELECTRICITY_MAPS_TOKEN", ""),
            wt_user  = os.getenv("WATTTIME_USER",          ""),
            wt_pass  = os.getenv("WATTTIME_PASS",          ""),
            eia_key  = os.getenv("EIA_API_KEY",            ""),
        )


# ── Providers container ───────────────────────────────────────────────────────

@dataclass
class Providers:
    """
    Container for all active provider instances.

    The SCI engine receives a Providers instance and calls each interface
    method without caring which concrete implementation is behind it.

    To swap an implementation at runtime (e.g. in tests):
        p = build_providers()
        p.grid = StaticFallbackProvider()
    """
    grid:             GridIntensityProvider
    metrics:          MetricsProvider
    functional_units: list[FunctionalUnitProvider]
    replicas:         ReplicaProvider
    eia:              EIAGridIntensityProvider       | None = None
    em:               ElectricityMapsProvider       | None = None
    wt:               WattTimeProvider              | None = None
    hist_shifting:    HistoricalTimeshiftingProvider | None = None


# ── Factory ───────────────────────────────────────────────────────────────────

def build_providers(
    *,
    kubernetes:      KubernetesConfig | None = None,
    grid:            GridConfig        | None = None,
    ga4_property_id: str | None = None,
    ado_pat:         str | None = None,
    ado_org_list:    list[str]  | None = None,
    ado_projects:    list[str]  | None = None,
    cf_api_token:    str | None = None,
    do_api_token:    str | None = None,
    youtube_api_key: str | None = None,
    apps_configs:    dict[str, dict] | None = None,
) -> Providers:
    """
    Build a Providers instance. All parameters fall back to environment
    variables when not supplied, so calling build_providers() with no
    arguments is valid in production.

    Parameters
    ----------
    kubernetes : KubernetesConfig, optional
        kubectl / Prometheus / replica settings. Reads from env if omitted.
    grid : GridConfig, optional
        Grid intensity provider selection and credentials. Reads from env if omitted.
    apps_configs : dict[app_name, config_dict], optional
        Per-app config loaded at startup — required by DO and Cloudflare providers.
    """

    k8s  = kubernetes or KubernetesConfig.from_env()
    gcfg = grid       or GridConfig.from_env()

    ga4_property_id = ga4_property_id or os.getenv("GA4_PROPERTY_ID",  "")
    ado_pat         = ado_pat         or os.getenv("ADO_PAT",           "")
    cf_api_token    = cf_api_token    or os.getenv("CF_API_TOKEN",      "")
    do_api_token    = do_api_token    or os.getenv("DO_API_TOKEN",      "")
    youtube_api_key = youtube_api_key or os.getenv("YOUTUBE_API_KEY",   "")

    if ado_org_list is None:
        raw          = os.getenv("ADO_ORGS", "")
        ado_org_list = [o.strip() for o in raw.split(",") if o.strip()] \
                       or ([os.getenv("ADO_ORG", "")] if os.getenv("ADO_ORG") else [])
    if ado_projects is None:
        raw          = os.getenv("ADO_PROJECTS", "")
        ado_projects = [p.strip() for p in raw.split(",") if p.strip()]

    # ── grid ──────────────────────────────────────────────────────────────────
    if gcfg.provider == "watttime" and gcfg.wt_user and gcfg.wt_pass:
        active_grid: GridIntensityProvider = WattTimeProvider(gcfg.wt_user, gcfg.wt_pass)
    elif gcfg.provider == "electricitymaps" and gcfg.em_token:
        active_grid = ElectricityMapsProvider(gcfg.em_token)
    else:
        active_grid = StaticFallbackProvider()

    # ── metrics ───────────────────────────────────────────────────────────────
    metrics_stack: list[MetricsProvider] = []
    if k8s.kubeconfig and k8s.pod_patterns:
        metrics_stack.append(PrometheusProvider(
            kubectl_path  = k8s.kubectl_path,
            kubeconfig    = k8s.kubeconfig,
            pod_prefix    = k8s.pod_prefix,
            pod_patterns  = k8s.pod_patterns,
            app_namespace = k8s.app_namespace,
        ))
    if do_api_token and apps_configs:
        metrics_stack.append(DigitalOceanMetricsProvider(
            api_token    = do_api_token,
            apps_configs = apps_configs,
        ))
    metrics: MetricsProvider = (
        CompositeMetricsProvider(metrics_stack) if metrics_stack else NullMetricsProvider()
    )

    # ── functional units ──────────────────────────────────────────────────────
    fu_list: list[FunctionalUnitProvider] = []
    if ado_pat and ado_org_list:
        fu_list.append(ADOProvider(pat=ado_pat, org_list=ado_org_list, projects=ado_projects))
    if cf_api_token:
        fu_list.append(CloudflareFunctionalUnitProvider(api_token=cf_api_token))
    if youtube_api_key:
        fu_list.append(YouTubeProvider(api_key=youtube_api_key))
    if ga4_property_id:
        fu_list.append(GA4Provider(property_id=ga4_property_id))
    fu_list.append(ConfigFallbackProvider())   # always last — never returns None

    # ── replicas ──────────────────────────────────────────────────────────────
    if k8s.kubeconfig and k8s.app_deployments:
        replicas: ReplicaProvider = KubernetesProvider(
            kubectl_path = k8s.kubectl_path,
            kubeconfig   = k8s.kubeconfig,
            deployments  = k8s.app_deployments,
            namespace    = k8s.app_namespace,
        )
    else:
        replicas = NullReplicaProvider()

    cache_store   = CacheStore("/app/cache/provider_cache.json") if gcfg.eia_key else None
    eia           = EIAGridIntensityProvider(api_key=gcfg.eia_key, cache_store=cache_store) if gcfg.eia_key else None
    em            = ElectricityMapsProvider(gcfg.em_token)         if gcfg.em_token else None
    wt            = WattTimeProvider(gcfg.wt_user, gcfg.wt_pass)  if (gcfg.wt_user and gcfg.wt_pass) else None
    hist_shifting = HistoricalTimeshiftingProvider(api_key=gcfg.eia_key, cache_store=cache_store) if gcfg.eia_key else None

    return Providers(
        grid             = active_grid,
        metrics          = metrics,
        functional_units = fu_list,
        replicas         = replicas,
        eia              = eia,
        em               = em,
        wt               = wt,
        hist_shifting    = hist_shifting,
    )
