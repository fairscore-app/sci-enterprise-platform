"""
Enterprise Multi-Application SCI Platform Backend
================================================
Calculates SCI scores for multiple applications with different hardware configs,
provides optimization recommendations (hardware changes, region relocation, time-shifting).

Architecture:
  - Loads server specs from JSON (real AWS/Azure/GCP instance types)
  - Loads app configs + hourly metrics from CSV
  - Calculates full SCI pipeline for each app
  - WattTime v3 multi-region carbon intensity
  - Optimization engine: brute-force all region+server combinations
  - Recommendations: carbon threshold, cost-carbon tradeoff, time-shifting
"""

from __future__ import annotations

import json
import os
import csv
import traceback
import subprocess
import math
import re
import threading as _threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, Response, jsonify, request
from flask_cors import CORS
from flask_limiter import Limiter
import requests as http

import jwt

from providers import (
    Providers, build_providers, KubernetesConfig, GridConfig,
    ADOProvider, GA4Provider,
    CloudflareFunctionalUnitProvider, YouTubeProvider,
)
from providers.embodied import BoaviztaProvider
from providers.pricing import LiveCloudPricing
from sci_core import compute_sci_pipeline
from cri_engine import CRIConfig, compute_r_score as _cri_r_score, compute_min_servers as _cri_min_servers

_boavizta = BoaviztaProvider()
_pricing  = LiveCloudPricing()

# ── app ───────────────────────────────────────────────────────────────────────
app  = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1 * 1024 * 1024  # 1 MB POST body cap
CORS(app)

def _rate_limit_key() -> str:
    cf_ip = request.headers.get("cf-connecting-ip")
    if cf_ip:
        return f"ip:{cf_ip}"
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return f"ip:{forwarded.split(',')[0].strip()}"
    return f"ip:{request.remote_addr or 'unknown'}"

_RATE_DEFAULT    = os.environ.get("RATE_LIMIT_DEFAULT",    "60 per minute")
_RATE_CUSTOM_SCI = os.environ.get("RATE_LIMIT_CUSTOM_SCI", "20 per minute")
_RATE_LANG_OPT   = os.environ.get("RATE_LIMIT_LANG_OPT",   "5 per minute")
_RATE_COMPARE    = os.environ.get("RATE_LIMIT_COMPARE",     "10 per minute")
_RATE_ADMIN      = os.environ.get("RATE_LIMIT_ADMIN",       "5 per minute")

limiter = Limiter(
    _rate_limit_key,
    app=app,
    default_limits=[_RATE_DEFAULT],
    storage_uri="memory://",
)

# ── paths ─────────────────────────────────────────────────────────────────────
# Try Docker path first, fall back to relative path for local dev
_docker_data = Path("/app/data")
_local_data = Path(__file__).parent.parent / "data"
DATA_DIR = _docker_data if _docker_data.exists() else _local_data

SERVERS_DIR     = DATA_DIR / "servers"
NETWORK_DIR     = DATA_DIR / "network"
APPS_DIR        = DATA_DIR / "apps"
REGIONS_FILE    = DATA_DIR / "regions" / "grid-regions.json"

# ── WattTime v3 ───────────────────────────────────────────────────────────────
WT_USER         = os.getenv("WATTTIME_USER", "")
WT_PASS         = os.getenv("WATTTIME_PASS", "")
WT_BASE         = "https://api.watttime.org"
_WT_TOKEN       = None
_WT_TOKEN_TS    = 0.0
_WT_TOKEN_TTL   = 1800



# ── Electricity Maps v3 ──────────────────────────────────────────────────────
EM_TOKEN        = os.getenv("ELECTRICITY_MAPS_TOKEN", "")
EM_BASE         = "https://api.electricitymap.org"

# ── Grid provider selection ──────────────────────────────────────────────────
# GRID_PROVIDER=electricitymaps | watttime  (falls back to static-fallback if API fails)
GRID_PROVIDER   = os.getenv("GRID_PROVIDER", "static").lower()

# GA4_PROPERTY_ID kept for startup logging; actual cache lives in GA4Provider instance
GA4_PROPERTY_ID = os.getenv("GA4_PROPERTY_ID", "")

# ── Grid intensity providers ───────────────────────────────────────────────────
# EIA — free US grid data; set eia_respondent in grid-regions.json per region
EIA_API_KEY = os.getenv("EIA_API_KEY", "")
# Electricity Maps — global live data (paid)
EM_TOKEN    = os.getenv("ELECTRICITY_MAPS_TOKEN", "")
# WattTime — marginal carbon intensity (paid)
WT_USER     = os.getenv("WATTTIME_USER", "")
WT_PASS     = os.getenv("WATTTIME_PASS", "")

# ── Cloudflare Analytics ──────────────────────────────────────────────────────
# CF_API_TOKEN: API token with Zone Analytics Read scope
# Zone ID per app goes in the app's config.json as cf_zone_id (not a secret)
CF_API_TOKEN = os.getenv("CF_API_TOKEN", "")

# ── DigitalOcean Monitoring ───────────────────────────────────────────────────
# DO_API_TOKEN: personal access token with read scope
# Droplet ID per app goes in the app's config.json as do_droplet_id (not a secret)
DO_API_TOKEN    = os.getenv("DO_API_TOKEN",    "")
YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY", "")

# ── Cloudflare Turnstile (bot protection) ─────────────────────────────────────
CLOUDFLARE_TURNSTILE_SITE_KEY = os.getenv("CLOUDFLARE_TURNSTILE_SITE_KEY", "")
CLOUDFLARE_TURNSTILE_SECRET   = os.getenv("CLOUDFLARE_TURNSTILE_SECRET", "")

# ── Live cloud pricing ────────────────────────────────────────────────────────
# GCP_BILLING_API_KEY: read-only key for Cloud Billing API (free, no expiry)
# AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY: IAM user with pricing:GetProducts only
# ADMIN_UUID / JWT_SECRET: protect POST /api/admin/reload-prices
GCP_BILLING_API_KEY  = os.getenv("GCP_BILLING_API_KEY", "")
AWS_ACCESS_KEY_ID    = os.getenv("AWS_ACCESS_KEY_ID", "")
AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", "")
ADMIN_UUID           = os.getenv("ADMIN_UUID", "")
JWT_SECRET           = os.getenv("JWT_SECRET", "")

# ── Azure DevOps CI/CD ────────────────────────────────────────────────────────
# ADO_ORGS:       comma-separated collection/org names
#                 e.g. "OrgOne,OrgTwo"
# ADO_ORG:        legacy single-org fallback (used when ADO_ORGS is not set)
# ADO_PAT:        Personal Access Token — full access or scopes:
#                 Build (Read), Release (Read), Project and Team (Read), Agent Pools (Read)
#                 Generate at https://dev.azure.com/{org}/_usersSettings/tokens
# ADO_PROJECTS:   comma-separated project names (default: auto-discover per org)
ADO_PAT      = os.getenv("ADO_PAT", "")
ADO_ORG      = os.getenv("ADO_ORG", "")   # legacy single-org
_ado_orgs_raw = os.getenv("ADO_ORGS", "")
ADO_ORG_LIST: list[str] = (
    [o.strip() for o in _ado_orgs_raw.split(",") if o.strip()]
    or ([ADO_ORG] if ADO_ORG else [])
)
ADO_PROJECTS = [p.strip() for p in os.getenv("ADO_PROJECTS", "").split(",") if p.strip()]

# ── Mirantis / Prometheus (kubectl exec) ─────────────────────────────────────
KUBECTL_PATH        = os.getenv("KUBECTL_PATH", "kubectl")
KUBECTL_KUBECONFIG  = os.getenv("KUBECONFIG", "")
PROMETHEUS_POD      = os.getenv("PROMETHEUS_POD", "ucp-metrics")   # prefix or full name
PROMETHEUS_CONTAINER = "ucp-metrics-prometheus"
PROMETHEUS_NS       = "kube-system"
PROMETHEUS_URL      = "https://localhost:9090"
PROMETHEUS_CERT     = "/node_certs/cert.pem"
PROMETHEUS_KEY      = "/node_certs/key.pem"
PROMETHEUS_CA       = "/node_certs/ca.pem"

# Log Prometheus config at startup so it appears in docker logs
print(f"[prometheus] KUBECTL_PATH={KUBECTL_PATH}", flush=True)
print(f"[prometheus] KUBECONFIG={'SET → ' + KUBECTL_KUBECONFIG if KUBECTL_KUBECONFIG else 'NOT SET — live metrics disabled'}", flush=True)
print(f"[prometheus] PROMETHEUS_POD={PROMETHEUS_POD}", flush=True)
print(f"[grid] GRID_PROVIDER={GRID_PROVIDER}", flush=True)

# Maps dashboard app names → Kubernetes pod name prefix in your namespace.
# Set each value to the pod name prefix as shown by: kubectl get pods -n <namespace>
APP_POD_PATTERNS: dict[str, str] = {
    "CustomerSign":    "customersign-prod",
    "CustomerApp":     "customerapp-prod",
    "CustomerLeads":   "customerleads-prod",
    "CustomerService": "customerservice-prod",
    "CustomerTask":    "customertask-prod",
}
# Maps app names → Kubernetes deployment name (for live replica count).
# Set each value to the deployment name as shown by: kubectl get deployments -n <namespace>
APP_DEPLOYMENTS: dict[str, str] = {
    "CustomerSign":    "customersign-prod-deployment",
    "CustomerApp":     "customerapp-prod-deployment",
    "CustomerLeads":   "customerleads-prod-deployment",
    "CustomerService": "customerservice-prod-deployment",
    "CustomerTask":    "customertask-prod-deployment",
}
APP_NAMESPACE = "your-namespace"

# ── in-memory cache ───────────────────────────────────────────────────────────
_servers_cache = {}
_apps_cache = {}
_regions_cache = []
_network_cache = {}

# ── provider instances (built after data load so APP_POD_PATTERNS are ready) ──
_providers: Providers | None = None


def _get_providers() -> Providers:
    """Return the module-level Providers instance, building it on first call."""
    global _providers
    if _providers is None:
        apps_configs = {name: data["config"] for name, data in _apps_cache.items()}
        _providers = build_providers(
            kubernetes = KubernetesConfig(
                pod_patterns    = APP_POD_PATTERNS,
                app_deployments = APP_DEPLOYMENTS,
                app_namespace   = APP_NAMESPACE,
            ),
            grid = GridConfig(
                provider = GRID_PROVIDER,
                em_token = EM_TOKEN,
                wt_user  = WT_USER,
                wt_pass  = WT_PASS,
                eia_key  = EIA_API_KEY,
            ),
            cf_api_token    = CF_API_TOKEN,
            do_api_token    = DO_API_TOKEN,
            youtube_api_key = YOUTUBE_API_KEY,
            apps_configs    = apps_configs,
        )
    return _providers

# ══════════════════════════════════════════════════════════════════════════════
#  DATA LOADING
# ══════════════════════════════════════════════════════════════════════════════

def load_all_data():
    """Load servers, apps, regions, network on startup."""
    global _servers_cache, _apps_cache, _regions_cache, _network_cache

    print(f"Loading data from: {DATA_DIR}")
    print(f"Data directory exists: {DATA_DIR.exists()}")

    if not DATA_DIR.exists():
        print(f"ERROR: Data directory not found at {DATA_DIR}")
        print(f"Current working directory: {Path.cwd()}")
        print(f"__file__ location: {Path(__file__).parent}")
        return

    # ── servers ──
    print(f"Loading servers from {SERVERS_DIR}...")
    if not SERVERS_DIR.exists():
        print("WARNING: Servers directory not found")
    else:
        for f in SERVERS_DIR.glob("*.json"):
            with open(f) as fp:
                data = json.load(fp)
                # Cache by both instance_type AND filename (without .json)
                instance_type = data.get("instance_type") or data.get("name")
                filename_key = f.stem  # e.g., "aws-m5-2xlarge"

                _servers_cache[instance_type] = data
                if filename_key != instance_type:
                    _servers_cache[filename_key] = data  # Also cache by filename

                print(f"  Loaded server: {instance_type} (also as {filename_key})")

    # ── apps ──
    print(f"Loading apps from {APPS_DIR}...")
    if not APPS_DIR.exists():
        print("WARNING: Apps directory not found")
    else:
        for app_dir in APPS_DIR.iterdir():
            if not app_dir.is_dir():
                continue
            app_name = app_dir.name
            config_file = app_dir / "config.json"
            metrics_file = app_dir / "metrics-hourly.csv"

            if not config_file.exists():
                print(f"  Skipping {app_name} - no config.json")
                continue

            with open(config_file) as fp:
                config = json.load(fp)

            metrics = []
            if metrics_file.exists():
                with open(metrics_file) as fp:
                    reader = csv.DictReader(fp)
                    metrics = list(reader)

            _apps_cache[app_name] = {"config": config, "metrics": metrics}
            print(f"  Loaded app: {app_name} ({len(metrics)} hourly metrics)")

    # ── regions ──
    print(f"Loading regions from {REGIONS_FILE}...")
    if REGIONS_FILE.exists():
        with open(REGIONS_FILE) as fp:
            data = json.load(fp)
            _regions_cache = data.get("regions", [])
            print(f"  Loaded {len(_regions_cache)} regions")
    else:
        print("WARNING: Regions file not found")

    # ── network ──
    net_file = NETWORK_DIR / "common-network-devices.json"
    print(f"Loading network from {net_file}...")
    if net_file.exists():
        with open(net_file) as fp:
            _network_cache = json.load(fp)
            print("  Loaded network infrastructure data")
    else:
        print("WARNING: Network file not found")

    print("\n=== DATA LOAD SUMMARY ===")
    print(f"Servers: {len(_servers_cache)}")
    print(f"Apps: {len(_apps_cache)}")
    print(f"Regions: {len(_regions_cache)}")
    print(f"Network: {'loaded' if _network_cache else 'missing'}")
    print("=========================\n")


# ══════════════════════════════════════════════════════════════════════════════
#  HELPERS
# ══════════════════════════════════════════════════════════════════════════════



def _exec_prometheus_query(promql: str) -> dict | None:
    """Run a PromQL query via kubectl exec + curl inside the ucp-metrics pod. Returns parsed JSON or None."""
    try:
        result = subprocess.run(
            [KUBECTL_PATH, "--kubeconfig", KUBECTL_KUBECONFIG,
             "exec", "-n", PROMETHEUS_NS, PROMETHEUS_POD,
             "-c", PROMETHEUS_CONTAINER, "--",
             "curl", "-s", "--cert", PROMETHEUS_CERT,
             "--key", PROMETHEUS_KEY, "--cacert", PROMETHEUS_CA,
             f"{PROMETHEUS_URL}/api/v1/query", "--data-urlencode", f"query={promql}"],
            capture_output=True, text=True, timeout=15
        )
        if result.returncode != 0 or not result.stdout.strip():
            return None
        data = json.loads(result.stdout)
        return data if data.get("status") == "success" and data.get("data", {}).get("result") else None
    except Exception:
        return None

# ══════════════════════════════════════════════════════════════════════════════
#  PROVIDER DELEGATION WRAPPERS
#  These thin functions keep existing call-sites in routes / diagnostics
#  working while delegating all real logic to the providers package.
# ══════════════════════════════════════════════════════════════════════════════

def _fetch_grid(em_zone: str | None, fallback_gco2: float,
                watttime_region: str | None = None,
                eia_respondent: str | None = None,
                eia_fallback_respondent: str | None = None,
                grid_source: str = "static") -> dict:
    """
    Fetch grid carbon intensity for a region.

    grid_source values:
      "static"          — always return the hardcoded fallback value
      "eia"             — EIA live data for US regions, static elsewhere
      "electricitymaps" — Electricity Maps live data, static on failure
      "watttime"        — WattTime live data, static on failure
    """
    _fallback = {"intensity_gco2_kwh": fallback_gco2, "source": "static-fallback",
                 "region": em_zone or "unknown"}
    p = _get_providers()

    if grid_source == "eia":
        if p.eia and (eia_respondent or eia_fallback_respondent):
            respondent = eia_respondent or eia_fallback_respondent
            result = p.eia.get_intensity(em_zone, watttime_region, fallback_gco2,
                                         eia_respondent=respondent)
            if result["source"] != "static-fallback":
                if eia_fallback_respondent and not eia_respondent:
                    result = {**result, "source": f"eia-nearest ({respondent})"}
                return result
        return _fallback

    if grid_source == "electricitymaps":
        if p.em:
            return p.em.get_intensity(em_zone, watttime_region, fallback_gco2)
        return _fallback

    if grid_source == "watttime":
        if p.wt:
            return p.wt.get_intensity(em_zone, watttime_region, fallback_gco2)
        return _fallback

    # "static" — no network call
    return _fallback


def get_live_metrics_for_app(app_name: str) -> dict | None:
    return _get_providers().metrics.get_metrics(app_name)


def _get_live_replica_count(app_name: str) -> int | None:
    return _get_providers().replicas.get_replica_count(app_name)


def _fetch_ga_views_per_hour(app_name: str) -> float | None:
    p = _get_providers()
    config = (_apps_cache.get(app_name) or {}).get("config", {})
    for fu in p.functional_units:
        if isinstance(fu, GA4Provider):
            return fu.get_units_per_hour(app_name, config)
    return None


def _fetch_cf_views_per_hour(app_name: str) -> float | None:
    p = _get_providers()
    config = (_apps_cache.get(app_name) or {}).get("config", {})
    for fu in p.functional_units:
        if isinstance(fu, CloudflareFunctionalUnitProvider):
            return fu.get_units_per_hour(app_name, config)
    return None


def _fetch_ado_runs_per_hour() -> float | None:
    p = _get_providers()
    for fu in p.functional_units:
        if isinstance(fu, ADOProvider):
            return fu.get_units_per_hour("AzureDevOps", {})
    return None


def _fetch_ado_details() -> dict | None:
    p = _get_providers()
    for fu in p.functional_units:
        if isinstance(fu, ADOProvider):
            return fu.get_details()
    return None


def _fetch_youtube_hours_per_hour(app_name: str) -> float | None:
    p = _get_providers()
    config = (_apps_cache.get(app_name) or {}).get("config", {})
    for fu in p.functional_units:
        if isinstance(fu, YouTubeProvider):
            return fu.get_units_per_hour(app_name, config)
    return None


# ── Scope 3 downstream (streaming apps) ──────────────────────────────────────

# Simplified country → Electricity Maps zone for the most common viewer countries.
# Full-precision lookup would use EM's zone-by-coordinates endpoint.
_COUNTRY_EM_ZONE: dict[str, str] = {
    "US": "US-MISO", "GB": "GB", "DE": "DE", "FR": "FR", "ES": "ES",
    "IT": "IT", "NL": "NL", "BE": "BE", "PL": "PL", "SE": "SE",
    "NO": "NO", "DK": "DK", "FI": "FI", "AT": "AT", "CH": "CH",
    "PT": "PT", "IE": "IE", "GR": "GR", "CZ": "CZ", "HU": "HU",
    "RO": "RO", "SK": "SK", "BG": "BG", "HR": "HR", "SI": "SI",
    "CA": "CA-ON", "AU": "AU-NSW", "NZ": "NZ", "JP": "JP-TK",
    "KR": "KR", "SG": "SG", "IN": "IN-SO", "CN": "CN",
    "BR": "BR-CS", "MX": "MX-CE", "ZA": "ZA", "NG": "NG",
    "EG": "EG", "IL": "IL", "SA": "SA",
}

# kWh consumed per streaming-hour by user device + home network (Scope 3 downstream).
# Source: IEA "Energy Efficiency of Streaming" 2023; excludes CDN/server (already in SCI).
_SCOPE3_KWH_PER_STREAMING_HOUR = 0.06


def _geolocate_ip(ip: str) -> dict | None:
    """
    Returns {country_code, lat, lon} from ip-api.com (free, no key, 45 req/min).
    Returns None for private/loopback IPs or on failure.
    """
    import ipaddress
    try:
        addr = ipaddress.ip_address(ip)
        if addr.is_private or addr.is_loopback:
            return None
    except ValueError:
        return None
    try:
        r = http.get(
            f"http://ip-api.com/json/{ip}",
            params={"fields": "status,countryCode,lat,lon"},
            timeout=3,
        )
        data = r.json()
        if data.get("status") != "success":
            return None
        return {"country_code": data["countryCode"], "lat": data["lat"], "lon": data["lon"]}
    except Exception:
        return None


def _calc_scope3_downstream(app_config: dict, fu_count: float, client_ip: str) -> dict | None:
    """
    Estimate Scope 3 downstream carbon for streaming-hour apps.
    Uses the client IP to find the viewer's grid zone.
    Returns a dict with scope3 fields, or None if app is not a streaming app.
    """
    if app_config.get("functional_unit", {}).get("type") != "streaming-hour":
        return None

    geo = _geolocate_ip(client_ip) if client_ip else None
    country_code = geo["country_code"] if geo else "US"
    em_zone = _COUNTRY_EM_ZONE.get(country_code, country_code)

    # Use cached/static grid intensity — no live API call for scope3
    p = _get_providers()
    region_data = next((r for r in _regions_cache if r.get("name") == em_zone), {})
    fallback_gco2 = region_data.get("fallback_intensity_gco2_kwh", 350.0)
    user_grid = p.grid.get_intensity_cached(
        em_zone=em_zone,
        watttime_region=None,
        fallback_gco2=fallback_gco2,
    )

    total_kwh = fu_count * _SCOPE3_KWH_PER_STREAMING_HOUR
    scope3_gco2e = total_kwh * user_grid["intensity_gco2_kwh"] / 1000  # g → kg

    return {
        "scope3_downstream_gco2e":    round(scope3_gco2e, 4),
        "scope3_user_country":         country_code,
        "scope3_user_em_zone":         em_zone,
        "scope3_user_grid_gco2_kwh":   user_grid["intensity_gco2_kwh"],
        "scope3_kwh_per_streaming_hour": _SCOPE3_KWH_PER_STREAMING_HOUR,
        "scope3_total_kwh":            round(total_kwh, 4),
    }


# ══════════════════════════════════════════════════════════════════════════════
#  SCI CALCULATION
# ══════════════════════════════════════════════════════════════════════════════

def calculate_sci_for_app(app_name: str, duration_hours: float = 1.0,
                          use_live_metrics: bool = False,
                          grid_source: str = "static") -> dict:
    """
    Calculate SCI for one app using its config + current metrics.
    When use_live_metrics=True, fetches real-time CPU/memory/network from
    Mirantis Prometheus via kubectl exec, falling back to static config values.
    Returns: {sci, carbon_operational, carbon_embodied, energy, ...}
    """
    if app_name not in _apps_cache:
        raise ValueError(f"App {app_name} not found")

    app_data = _apps_cache[app_name]
    config = app_data["config"]

    # ── live metrics override ─────────────────────────────────────────────────
    live = None
    if use_live_metrics:
        live = get_live_metrics_for_app(app_name)

    metrics_source = live["source"] if live else "static-config"

    # ── extract config ────────────────────────────────────────────────────────
    server_type = config["server_config"]["server_type"]
    region_name = config["server_config"]["region"]

    # Live replica count from Kubernetes API (falls back to static config)
    live_replicas = _get_live_replica_count(app_name) if use_live_metrics else None
    server_count  = live_replicas if live_replicas is not None else config["server_config"]["count"]
    replicas_source = "kubernetes-live" if live_replicas is not None else "static-config"

    if server_type not in _servers_cache:
        raise ValueError(f"Server {server_type} not found")

    server = _servers_cache[server_type]

    # ── average usage (live overrides static when available) ──────────────────
    avg_cpu    = live["cpu_utilization_percent"]    if live else config["average_usage"]["cpu_utilization_percent"]
    avg_mem    = live["memory_utilization_percent"] if live else config["average_usage"]["memory_utilization_percent"]
    _net_gbps  = live["network_egress_gbps"]        if live else config["average_usage"].get("network_egress_gbps", 0)

    # Live server count override (e.g. from DO droplet API, Kubernetes replicas)
    if live and live.get("server_count") is not None:
        server_count = live["server_count"]
        replicas_source = live["source"]

    # ── server specs — live overrides static when provider supplies them ───────
    vcpus_alloc = live.get("vcpus",     server["specifications"]["vcpus"])     if live else server["specifications"]["vcpus"]
    mem_gb      = live.get("memory_gb", server["specifications"]["memory_gb"]) if live else server["specifications"]["memory_gb"]
    vcpus_total = server["specifications"]["vcpus_total"]
    tdp = server["specifications"]["cpu_tdp_watts"]
    pue = server["pue"]["value"]

    # ── embodied carbon ───────────────────────────────────────────────────────
    emb_total = server["embodied_carbon"]["allocated_share_gco2e"]
    lifespan_s = server["lifespan"]["seconds"]

    # ── grid intensity ────────────────────────────────────────────────────────
    region_info = next((r for r in _regions_cache if r["name"] == region_name), None)
    if not region_info:
        # fallback
        grid = {"intensity_gco2_kwh": 400, "source": "default", "region": region_name}
    else:
        grid = _fetch_grid(
                em_zone=region_info.get("electricity_maps_zone"),
                fallback_gco2=region_info["fallback_intensity_gco2_kwh"],
                watttime_region=region_info.get("watttime_region"),
                eia_respondent=region_info.get("eia_respondent"),
                eia_fallback_respondent=region_info.get("eia_fallback_respondent"),
                grid_source=grid_source,
            )

    intensity = grid["intensity_gco2_kwh"]

    # ══════════════════════════════════════════════════════════════════════════
    #  SCI PIPELINE
    # ══════════════════════════════════════════════════════════════════════════

    # 15. SCI — use live functional unit count when available
    #     Priority: ADO → Cloudflare → GA4 → config-estimate
    ga_views_per_hour      = _fetch_ga_views_per_hour(app_name) if use_live_metrics else None
    cf_views_per_hour      = _fetch_cf_views_per_hour(app_name) if use_live_metrics else None
    youtube_hours_per_hour = _fetch_youtube_hours_per_hour(app_name) if use_live_metrics else None
    ado_runs_per_hour      = (
        _fetch_ado_runs_per_hour()
        if use_live_metrics and app_name == "AzureDevOps"
        else None
    )

    if ado_runs_per_hour is not None:
        fu_count = ado_runs_per_hour * duration_hours
        fu_source = "azure-devops-live"
    elif cf_views_per_hour is not None:
        fu_count = cf_views_per_hour * duration_hours
        fu_source = "cloudflare-live"
    elif youtube_hours_per_hour is not None:
        fu_count = youtube_hours_per_hour * duration_hours
        fu_source = "youtube-data-api"
    elif ga_views_per_hour is not None:
        fu_count = ga_views_per_hour * duration_hours
        fu_source = "google-analytics-live"
    else:
        fu_count = config["functional_unit"].get("average_per_hour", 1000) * duration_hours
        fu_source = "config-estimate"
    _pipe = compute_sci_pipeline(
        avg_cpu=avg_cpu, avg_mem=avg_mem, net_gbps=_net_gbps,
        tdp=tdp, vcpus_alloc=vcpus_alloc, vcpus_total=vcpus_total,
        mem_gb=mem_gb, pue=pue, intensity=intensity,
        server_count=server_count, duration_hours=duration_hours,
        fu_count=fu_count, emb_total=emb_total, lifespan_s=lifespan_s,
    )
    sci              = _pipe["sci"]
    carbon_total     = _pipe["carbon_gco2e"]
    carbon_op_total  = _pipe["carbon_operational_gco2e"]
    carbon_emb_total = _pipe["carbon_embodied_gco2e"]
    energy_total     = _pipe["total_energy_kwh"]

    # ── cost estimate ─────────────────────────────────────────────────────────
    cost_per_hr = server.get("cost_per_hour_usd")
    if cost_per_hr:
        cost_total = cost_per_hr * server_count * duration_hours
    else:
        cost_total = None

    return {
        "app_name": config.get("app_name", app_name),
        "sci": round(sci, 8),
        "functional_unit": config["functional_unit"]["type"],
        "functional_unit_count": fu_count,
        "functional_unit_source": fu_source,
        "carbon_gco2e": round(carbon_total, 4),
        "carbon_operational_gco2e": round(carbon_op_total, 4),
        "carbon_embodied_gco2e": round(carbon_emb_total, 4),
        "total_energy_kwh": round(energy_total, 6),
        "grid_intensity_gco2_kwh": intensity,
        "grid_source": grid["source"],
        "region": region_name,
        "server_type": server_type,
        "server_count": server_count,
        "cost_usd": round(cost_total, 2) if cost_total else None,
        "metrics_source": metrics_source,
        "replicas_source": replicas_source,
        "cpu_utilization_percent": avg_cpu,
        "memory_utilization_percent": avg_mem,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "baseline": config.get("baseline"),
    }


# ── CA-CRI helpers ───────────────────────────────────────────────────────────

# Boavizta-calibrated embodied carbon per server category.
# (TE = total lifecycle kg CO₂e, EL = expected lifespan years)
# Sources: Boavizta hardware database v2, Dell/HP published lifecycle assessments.
_BOAVIZTA_EMBODIED: dict[str, tuple[float, int]] = {
    "cloud":       (100, 3),  # Cloud VMs — pro-rated share of host hardware
    "vsphere":     (120, 4),  # VMware vSphere VMs — pro-rated share
    "hyperv":      (120, 4),  # Hyper-V VMs
    "build-node":  (120, 4),  # Build agent VM (vSphere-class)
    "rack-1u":     (500, 4),  # Physical 1U rack server (1-socket)
    "rack-2u":     (800, 4),  # Physical 2U rack server (2-socket, e.g. R740)
    "workstation": (450, 4),  # Tower / workstation
}


def _get_boavizta_embodied(server_type: str) -> tuple[float, int, str]:
    """Return (total_embodied_kg_co2e, expected_lifespan_years, category_label)."""
    st = server_type.lower()
    if any(x in st for x in ("do-", "droplet", "aws-", "azure-", "gcp-")):
        return (*_BOAVIZTA_EMBODIED["cloud"], "cloud-vm")
    if "build-node" in st or "build_node" in st:
        return (*_BOAVIZTA_EMBODIED["build-node"], "build-node-vm")
    if any(x in st for x in ("vsphere", "vmware")):
        return (*_BOAVIZTA_EMBODIED["vsphere"], "vsphere-vm")
    if any(x in st for x in ("hyperv", "hyper-v")):
        return (*_BOAVIZTA_EMBODIED["hyperv"], "hyperv-vm")
    if "1u" in st:
        return (*_BOAVIZTA_EMBODIED["rack-1u"], "rack-1u")
    if any(x in st for x in ("2u", "r740", "r640", "r630")):
        return (*_BOAVIZTA_EMBODIED["rack-2u"], "rack-2u")
    if any(x in st for x in ("workstation", "tower")):
        return (*_BOAVIZTA_EMBODIED["workstation"], "workstation")
    return (300, 4, "default")




def _synthetic_hourly_cpu(
    workload_pattern: str,
    peak_start_hr: int,
    peak_end_hr: int,
    avg_cpu_pct: float,
) -> list[float]:
    """
    24-point synthetic CPU % profile based on workload pattern and peak hours.
    Peak hours run at avg_cpu × peak_mult; off-peak at avg_cpu × offpeak_mult.
    """
    _MULTS: dict[str, tuple[float, float]] = {
        "ci_build":   (1.4, 0.07),
        "burst":      (1.4, 0.10),
        "continuous": (1.1, 0.90),
        "scheduled":  (0.5, 0.05),
        "on_demand":  (1.5, 0.15),
    }
    pk_m, op_m = _MULTS.get(workload_pattern, (1.2, 0.20))
    profile = []
    for hr in range(24):
        if peak_end_hr > peak_start_hr:
            is_peak = peak_start_hr <= hr < peak_end_hr
        else:
            is_peak = hr >= peak_start_hr or hr < peak_end_hr
        profile.append(round(min(100.0, avg_cpu_pct * (pk_m if is_peak else op_m)), 1))
    return profile


# ══════════════════════════════════════════════════════════════════════════════
#  COMPLIANCE — region zone map + rules
# ══════════════════════════════════════════════════════════════════════════════

_REGION_ZONES: dict[str, str] = {
    # United States
    "us-east-1":"us","us-east-2":"us","us-west-1":"us","us-west-2":"us",
    "eastus":"us","eastus2":"us","westus":"us","westus2":"us","westus3":"us",
    "southcentralus":"us","northcentralus":"us",
    "us-central1":"us","us-east1":"us","us-east4":"us",
    "us-west1":"us","us-west2":"us","us-west3":"us",
    "do-nyc1":"us","do-nyc3":"us","do-sfo3":"us",
    "on-prem-dc":"us","CAISO_NORTH":"us",
    # EU / EEA (incl. Switzerland, Norway)
    "eu-west-1":"eu","eu-west-3":"eu","eu-central-1":"eu","eu-central-2":"eu",
    "eu-north-1":"eu","eu-south-1":"eu",
    "northeurope":"eu","westeurope":"eu","francecentral":"eu",
    "germanywestcentral":"eu","swedencentral":"eu","switzerlandnorth":"eu","norwayeast":"eu",
    "europe-west1":"eu","europe-west3":"eu","europe-west4":"eu",
    "europe-west6":"eu","europe-north1":"eu","europe-southwest1":"eu",
    "do-ams3":"eu","do-fra1":"eu",
    # United Kingdom
    "eu-west-2":"uk","uksouth":"uk","ukwest":"uk","europe-west2":"uk","do-lon1":"uk",
    # Canada
    "ca-central-1":"ca","ca-west-1":"ca","canadacentral":"ca","canadaeast":"ca",
    "northamerica-northeast1":"ca","northamerica-northeast2":"ca","do-tor1":"ca",
    # Asia-Pacific
    "ap-northeast-1":"ap","ap-northeast-2":"ap","ap-northeast-3":"ap",
    "ap-south-1":"ap","ap-south-2":"ap",
    "ap-southeast-1":"ap","ap-southeast-2":"ap","ap-southeast-3":"ap","ap-east-1":"ap",
    "japaneast":"ap","japanwest":"ap","koreacentral":"ap",
    "centralindia":"ap","southindia":"ap","australiaeast":"ap","australiasoutheast":"ap",
    "asia-northeast1":"ap","asia-northeast2":"ap","asia-northeast3":"ap",
    "asia-south1":"ap","asia-south2":"ap",
    "asia-southeast1":"ap","asia-southeast2":"ap",
    "asia-east1":"ap","asia-east2":"ap",
    "australia-southeast1":"ap","australia-southeast2":"ap",
    "do-blr1":"ap","do-sgp1":"ap","do-syd1":"ap",
    # South America
    "sa-east-1":"sa","brazilsouth":"sa","southamerica-east1":"sa","southamerica-west1":"sa",
    # Middle East
    "me-south-1":"me","me-central-1":"me","uaenorth":"me","me-west1":"me",
    # Africa
    "af-south-1":"af","southafricanorth":"af","africa-south1":"af",
    # Israel
    "il-central-1":"il",
}

# zones that satisfy each compliance requirement
COMPLIANCE_ZONE_RULES: dict[str, set[str]] = {
    "gdpr-eu":           {"eu", "uk"},
    "data-residency-eu": {"eu", "uk"},
    "data-residency-us": {"us"},
    "data-residency-uk": {"uk"},
    "data-residency-ca": {"ca"},
    "hipaa":             {"us"},
    "pci-dss":           {"us", "eu", "uk", "ca", "ap", "sa", "me", "af", "il"},
}


# ══════════════════════════════════════════════════════════════════════════════
#  OPTIMIZATION ENGINE
# ══════════════════════════════════════════════════════════════════════════════

def generate_optimization_recommendations(app_name: str, current_sci: dict) -> list[dict]:
    """
    Generate recommendations:
      1. Move to different region (lower carbon intensity)
      2. Change server type (right-sizing)
      3. Time-shift batch workloads
    Works for both stored apps and custom/on-prem apps — all needed values
    are read from current_sci so _apps_cache is not required.
    """
    recommendations = []

    current_region = current_sci.get("region", "")
    current_server = current_sci.get("server_type", "")
    current_carbon = current_sci["carbon_gco2e"]
    current_cost   = current_sci.get("cost_usd")
    app_compliance = (_apps_cache.get(app_name) or {}).get("config", {}).get("compliance", [])

    # ────────────────────────────────────────────────────────────────────────
    #  1. REGION RELOCATION
    # ────────────────────────────────────────────────────────────────────────
    for region in _regions_cache:
        if region["name"] == current_region:
            continue

        # check if server type is available in this region
        server_obj = _servers_cache.get(current_server)
        if not server_obj:
            continue

        avail_regions = server_obj.get("regions_available", [])
        if region["name"] not in avail_regions:
            continue

        # use cached live intensity for destination — never blocks on API call
        # cache is populated by current-region lookups; static fallback if not yet cached
        _p = _get_providers()
        _dest_fallback = region["fallback_intensity_gco2_kwh"]
        _dest_respondent = region.get("eia_respondent")
        _dest_zone = region.get("em_zone")
        if _p.eia and _dest_respondent:
            dest_grid = _p.eia.get_intensity_cached(
                _dest_zone, region.get("watttime_region"), _dest_fallback,
                eia_respondent=_dest_respondent,
            )
            # Lazily pre-warm hist_shifting for this destination zone in the background
            if _p.hist_shifting and not _p.hist_shifting.is_cached(_dest_respondent):
                def _warm(r=_dest_respondent, hs=_p.hist_shifting):
                    try:
                        hs.get_saving(r)
                    except Exception as _e:
                        print(f"[startup] lazy hist-shifting {r}: {_e}", flush=True)
                _threading.Thread(target=_warm, daemon=True).start()
        elif _p.em and _dest_zone:
            dest_grid = _p.em.get_intensity_cached(
                _dest_zone, region.get("watttime_region"), _dest_fallback,
            )
        else:
            dest_grid = {"intensity_gco2_kwh": _dest_fallback, "source": "static-fallback"}
        new_intensity = dest_grid["intensity_gco2_kwh"]
        old_intensity = current_sci["grid_intensity_gco2_kwh"]

        if new_intensity >= old_intensity:
            continue  # no improvement

        # recalculate operational carbon
        energy = current_sci["total_energy_kwh"]
        new_carbon_op = energy * new_intensity
        new_carbon_total = new_carbon_op + current_sci["carbon_embodied_gco2e"]

        carbon_reduction_pct = ((current_carbon - new_carbon_total) / current_carbon) * 100

        if carbon_reduction_pct < 5:  # threshold
            continue

        # cost delta — look up price in destination region vs current region
        cur_price  = _pricing.get_price(current_server)
        dest_price = _pricing.get_price_for_region(current_server, region["name"])
        cost_delta: dict = {}
        if cur_price and dest_price:
            server_count_rr = current_sci.get("server_count", 1)
            monthly_delta = (dest_price - cur_price) * server_count_rr * 730
            cost_delta = {
                "cost_savings_per_month_usd": round(-monthly_delta, 2),
                "cost_savings_per_year_usd":  round(-monthly_delta * 12, 2),
                "cost_delta_direction": "cheaper" if monthly_delta < 0 else ("same" if monthly_delta == 0 else "more_expensive"),
            }

        dest_zone = _REGION_ZONES.get(region["name"])
        compliance_warnings = [
            req for req in app_compliance
            if dest_zone not in COMPLIANCE_ZONE_RULES.get(req, set())
        ]

        recommendations.append({
            "type": "region_relocation",
            "priority": "high" if carbon_reduction_pct > 20 else "medium",
            "title": f"Move to {region['location']}",
            "current_region": current_region,
            "recommended_region": region["name"],
            "carbon_reduction_gco2e": round(current_carbon - new_carbon_total, 2),
            "carbon_reduction_percent": round(carbon_reduction_pct, 1),
            "new_grid_intensity": new_intensity,
            "renewable_percent": region["renewable_percent"],
            "notes": region.get("notes", ""),
            "compliance_warnings": compliance_warnings,
            **cost_delta,
        })

    # ────────────────────────────────────────────────────────────────────────
    #  2. SERVER RIGHT-SIZING
    # ────────────────────────────────────────────────────────────────────────
    current_cpu = current_sci.get("cpu_utilization_percent", 100)

    # if CPU < 40%, recommend downsize
    if current_cpu < 40:
        # find smaller server from same provider
        provider = _servers_cache[current_server]["provider"]
        for server_name, server_obj in _servers_cache.items():
            if server_obj["provider"] != provider:
                continue
            if server_name == current_server:
                continue

            # check if smaller
            if server_obj["specifications"]["vcpus"] >= _servers_cache[current_server]["specifications"]["vcpus"]:
                continue

            # rough estimate: proportional carbon reduction
            vcpu_ratio = server_obj["specifications"]["vcpus"] / _servers_cache[current_server]["specifications"]["vcpus"]
            estimated_carbon = current_carbon * vcpu_ratio * 0.85  # assume 15% efficiency gain

            carbon_reduction = current_carbon - estimated_carbon
            carbon_reduction_pct = (carbon_reduction / current_carbon) * 100

            if carbon_reduction_pct < 10:
                continue

            # Use live pricing cache; fall back to static JSON value
            cur_cost_per_hr = (
                _pricing.get_price(current_server)
                or _servers_cache[current_server].get("cost_per_hour_usd")
            )
            new_cost_per_hr = (
                _pricing.get_price(server_name)
                or server_obj.get("cost_per_hour_usd")
            )

            cost_ratio = 1.0
            cost_reduction_pct = 0.0
            savings_per_month = None
            if cur_cost_per_hr and new_cost_per_hr:
                cost_ratio = new_cost_per_hr / cur_cost_per_hr
                cost_reduction_pct = (1 - cost_ratio) * 100
                server_count_rs = current_sci.get("server_count", 1)
                savings_per_month = (cur_cost_per_hr - new_cost_per_hr) * server_count_rs * 730

            recommendations.append({
                "type": "server_rightsizing",
                "priority": "medium",
                "title": f"Downsize to {server_obj['name']}",
                "current_server": current_server,
                "recommended_server": server_name,
                "carbon_reduction_gco2e": round(carbon_reduction, 2),
                "carbon_reduction_percent": round(carbon_reduction_pct, 1),
                "cost_reduction_percent": round(cost_reduction_pct, 1) if (cur_cost_per_hr and new_cost_per_hr) else None,
                "cost_savings_per_month_usd": round(savings_per_month, 2) if savings_per_month is not None else None,
                "cost_savings_per_year_usd": round(savings_per_month * 12, 2) if savings_per_month is not None else None,
                "cpu_utilization_current": current_cpu,
                "notes": "Low CPU utilization indicates over-provisioning",
            })
            break  # only recommend one downsize

    # ────────────────────────────────────────────────────────────────────────
    #  2b. REPLICA SCALE-DOWN
    #  When live CPU < 10% and more than 1 replica is running, the extra pods
    #  are burning embodied + operational carbon with no real benefit.
    # ────────────────────────────────────────────────────────────────────────
    current_replicas = current_sci.get("server_count", 1)
    cpu_live         = current_sci.get("cpu_utilization_percent", 100)
    metrics_are_live = current_sci.get("replicas_source") == "kubernetes-live"

    if current_replicas > 1 and cpu_live < 10 and metrics_are_live:
        # Scale to 1 when near-idle (<2%), otherwise proportional minimum
        if cpu_live < 2:
            recommended_replicas = 1
        else:
            # keep enough replicas to handle 30% headroom at realistic load
            recommended_replicas = max(1, round(current_replicas * (cpu_live / 30)))
            recommended_replicas = min(recommended_replicas, current_replicas - 1)

        carbon_per_replica = current_carbon / current_replicas
        new_carbon         = carbon_per_replica * recommended_replicas
        carbon_reduction   = current_carbon - new_carbon
        carbon_reduction_pct = (carbon_reduction / current_carbon) * 100

        deployment = APP_DEPLOYMENTS.get(app_name, f"{app_name.lower()}-deployment")
        kubectl_cmd = (
            f"kubectl scale deployment {deployment} "
            f"--replicas={recommended_replicas} -n {APP_NAMESPACE}"
        )

        recommendations.append({
            "type": "replica_scaledown",
            "priority": "high",
            "title": f"Scale down: {current_replicas} → {recommended_replicas} replica{'s' if recommended_replicas != 1 else ''}",
            "current_replicas": current_replicas,
            "recommended_replicas": recommended_replicas,
            "carbon_reduction_gco2e": round(carbon_reduction, 2),
            "carbon_reduction_percent": round(carbon_reduction_pct, 1),
            "cpu_utilization_current": cpu_live,
            "kubectl_command": kubectl_cmd,
            "notes": (
                f"CPU is {cpu_live:.1f}% across {current_replicas} replicas — "
                f"well below the threshold to justify this count. "
                f"Scaling to {recommended_replicas} saves proportional embodied + operational carbon."
            ),
            **({
                "cost_savings_per_month_usd": round(current_cost / current_replicas * (current_replicas - recommended_replicas) * 730, 2),
                "cost_savings_per_year_usd":  round(current_cost / current_replicas * (current_replicas - recommended_replicas) * 730 * 12, 2),
            } if current_cost else {}),
        })

    # ────────────────────────────────────────────────────────────────────────
    #  3. CLOUD MIGRATION — On-Premises → All cloud providers
    #  Uses geographically equivalent regions (same area as on-prem) so we
    #  compare apples-to-apples: same location, right-sized CPU, all 4
    #  providers shown. Sorted by best carbon + cost combination.
    # ────────────────────────────────────────────────────────────────────────

    # Geographic equivalents: on-prem region → nearest cloud region per provider
    _CLOUD_EQUIV: dict[str, dict[str, str]] = {
        "on-prem-dc": {   # Texas / ERCOT
            "AWS":          "us-east-1",
            "Azure":        "southcentralus",
            "GCP":          "us-central1",
            "DigitalOcean": "do-nyc1",
        }
    }
    current_server_obj = _servers_cache.get(current_server, {})
    if current_server_obj.get("provider") == "On-Premises":
        old_pue = current_server_obj["pue"]["value"]
        total_energy = current_sci["total_energy_kwh"]
        server_count = current_sci.get("server_count", 1)
        it_energy_total = total_energy / old_pue  # strip on-prem PUE
        dur_s = 3600
        current_vcpus = current_server_obj["specifications"]["vcpus"]
        # Effective vCPU need: account for actual CPU utilisation (min 30%)
        current_cpu_pct = current_sci.get("cpu_utilization_percent", 100)
        effective_vcpus = max(2, current_vcpus * max(current_cpu_pct / 100, 0.30))

        equiv_regions = _CLOUD_EQUIV.get(current_region, {})
        region_map = {r["name"]: r for r in _regions_cache}
        migration_options: list[dict] = []

        for target_provider in ["AWS", "Azure", "GCP", "DigitalOcean"]:
            # Right-sized server: smallest that covers the effective vCPU need
            provider_servers = [
                (k, v) for k, v in _servers_cache.items()
                if v.get("provider") == target_provider
            ]
            if not provider_servers:
                continue

            fitting = [
                (k, v) for k, v in provider_servers
                if v["specifications"]["vcpus"] >= effective_vcpus
            ]
            if fitting:
                fitting.sort(key=lambda x: x[1]["specifications"]["vcpus"])
                cloud_server_key, cloud_server = fitting[0]
            else:
                provider_servers.sort(key=lambda x: x[1]["specifications"]["vcpus"], reverse=True)
                cloud_server_key, cloud_server = provider_servers[0]

            # Geographically equivalent region (same area as on-prem) — not globally best carbon
            target_region_name = equiv_regions.get(target_provider)
            cloud_region: dict = {}
            if target_region_name and target_region_name in cloud_server.get("regions_available", []):
                cloud_region = region_map.get(target_region_name, {})
            if not cloud_region:
                for rname in cloud_server.get("regions_available", []):
                    if rname in region_map:
                        cloud_region = region_map[rname]
                        break
            if not cloud_region:
                continue

            new_pue = cloud_server["pue"]["value"]
            cloud_intensity = cloud_region["fallback_intensity_gco2_kwh"]
            new_total_energy = it_energy_total * new_pue

            new_carbon_op_total = new_total_energy * cloud_intensity
            cloud_lifespan_s = cloud_server["lifespan"]["seconds"]
            cloud_emb = cloud_server["embodied_carbon"]["allocated_share_gco2e"]
            new_carbon_emb_total = (cloud_emb * (dur_s / cloud_lifespan_s)) * server_count

            new_carbon_total = new_carbon_op_total + new_carbon_emb_total
            carbon_delta = current_carbon - new_carbon_total  # positive = improvement
            carbon_delta_pct = (carbon_delta / current_carbon) * 100 if current_carbon else 0
            carbon_improves = carbon_delta_pct > 0

            pue_saving_pct = round((1 - new_pue / old_pue) * 100, 1)
            cost_per_hr = (
                _pricing.get_price(cloud_server_key)
                or cloud_server.get("cost_per_hour_usd", 0)
            )
            monthly_cost = round(cost_per_hr * server_count * 730, 2)

            migration_options.append({
                "_sort": (-carbon_delta_pct, monthly_cost),
                "type": "cloud_migration",
                "cloud_provider": target_provider,
                "title": f"Migrate to {target_provider} — {cloud_region['location']}",
                "current_server": current_server,
                "current_region": current_region,
                "recommended_server": cloud_server_key,
                "recommended_region": cloud_region["name"],
                "recommended_region_location": cloud_region["location"],
                "carbon_delta_gco2e": round(carbon_delta, 2),
                "carbon_delta_percent": round(carbon_delta_pct, 1),
                "carbon_improves": carbon_improves,
                "new_carbon_gco2e": round(new_carbon_total, 4),
                "pue_current": old_pue,
                "pue_cloud": new_pue,
                "pue_saving_percent": pue_saving_pct,
                "grid_intensity_gco2_kwh": cloud_intensity,
                "renewable_percent": cloud_region["renewable_percent"],
                "monthly_cost_usd": monthly_cost,
                "cost_per_hour_usd": round(cost_per_hr, 4),
                "cost_model": "OpEx (pay-per-use) vs CapEx (owned hardware)",
                "notes": (
                    f"{cloud_region['name']} — {cloud_intensity} gCO₂/kWh, "
                    f"{cloud_region['renewable_percent']}% renewable, PUE {new_pue}. "
                    + (f"Carbon {'reduces' if carbon_improves else 'increases'} "
                       f"{abs(round(carbon_delta_pct, 1))}% vs on-prem.")
                ),
            })

        # Only show options that actually reduce carbon — no point recommending a dirtier cloud
        migration_options = [o for o in migration_options if o["carbon_improves"]]
        migration_options.sort(key=lambda x: x["_sort"])
        for idx, opt in enumerate(migration_options):
            opt["recommended"] = (idx == 0)
            opt["priority"] = "high" if idx == 0 else "medium"
            del opt["_sort"]
            recommendations.append(opt)

    # ────────────────────────────────────────────────────────────────────────
    #  4. TIME-SHIFTING (for scheduled / batch / CI workloads)
    # ────────────────────────────────────────────────────────────────────────
    app_config = (_apps_cache.get(app_name) or {}).get("config", {})

    # Support simple top-level string OR legacy nested workload_pattern object
    _wp = app_config.get("workload_pattern")
    if isinstance(_wp, dict):
        _wtype = _wp.get("type", "").lower()
        if any(x in _wtype for x in ("ci", "build", "burst")):
            _wp = "ci_build"
        elif any(x in _wtype for x in ("batch", "scheduled", "nightly")):
            _wp = "scheduled"
        elif "demand" in _wtype:
            _wp = "on_demand"
        else:
            _wp = "continuous"
    workload_pattern = _wp or "continuous"

    if workload_pattern != "continuous":
        _p = _get_providers()
        region_info = next((r for r in _regions_cache if r["name"] == current_region), None)
        _eia_respondent = None
        if region_info:
            _eia_respondent = region_info.get("eia_respondent") or region_info.get("eia_fallback_respondent")

        hourly_data: list[dict] = []
        if _p.eia and _eia_respondent:
            hourly_data = _p.eia.get_hourly_intensity(_eia_respondent)

        if hourly_data and len(hourly_data) >= 12:
            _intensities = [h["intensity_gco2_kwh"] for h in hourly_data]
            _avg   = sum(_intensities) / len(_intensities)
            _max   = max(_intensities)
            _min   = min(_intensities)
            if _max - _min >= 20:
                _win = min(4, len(hourly_data))
                _best_idx = 0
                _best_avg = float("inf")
                for _i in range(len(hourly_data) - _win + 1):
                    _w = sum(_intensities[_i:_i+_win]) / _win
                    if _w < _best_avg:
                        _best_avg = _w
                        _best_idx = _i
                _savings_pct = round((_avg - _best_avg) / _avg * 100, 1)
                if _savings_pct >= 5:
                    _bw       = hourly_data[_best_idx:_best_idx+_win]
                    _start_hr = _bw[0]["hour"]
                    _end_hr   = (_bw[-1]["hour"] + 1) % 24
                    _range    = f"{_start_hr:02d}:00–{_end_hr:02d}:00 UTC"
                    _labels   = {"scheduled": "scheduled jobs", "ci_build": "CI/CD pipeline runs", "on_demand": "batch workloads"}
                    _label    = _labels.get(workload_pattern, "batch jobs")
                    recommendations.append({
                        "type":                     "time_shifting",
                        "priority":                 "high" if _savings_pct > 20 else "medium",
                        "title":                    f"Shift {_label} to {_range}",
                        "carbon_reduction_percent":  _savings_pct,
                        "carbon_reduction_gco2e":   round(current_carbon * _savings_pct / 100, 2),
                        "notes": (
                            f"Grid is {_savings_pct}% cleaner during {_range} "
                            f"({round(_best_avg)} vs {round(_avg)} gCO₂/kWh avg). "
                            f"Schedule {_label} in this window to cut emissions without changing infrastructure."
                        ),
                        "workload_pattern":          workload_pattern,
                        "best_window_start_hour":    _start_hr,
                        "best_window_end_hour":      _end_hr,
                        "best_window_intensity":     round(_best_avg, 1),
                        "avg_intensity":             round(_avg, 1),
                        "hourly_data":               hourly_data,
                        "eia_respondent":            _eia_respondent,
                    })
        else:
            # Grid too flat today — try historical average as fallback
            if region_info and region_info.get("typical_best_hours"):
                _hist = None
                if _p.hist_shifting and _eia_respondent:
                    _hist = _p.hist_shifting.get_saving(_eia_respondent)

                if _hist:
                    _notes = (
                        f"Grid was {_hist['savings_pct']}% cleaner during the typical best window "
                        f"({region_info['typical_best_hours']}) on average across the last 90 days "
                        f"({_hist['day_count']} days of data). "
                        "No significant saving window was found in today's grid — this figure is based on historical patterns."
                    )
                else:
                    _notes = (
                        f"Typical best window: {region_info['typical_best_hours']}. "
                        "No significant saving window in today's grid data."
                    )

                recommendations.append({
                    "type":             "time_shifting",
                    "priority":         "low",
                    "title":            "Schedule during typical low-carbon hours",
                    "workload_pattern": workload_pattern,
                    "notes":            _notes,
                    **({"carbon_reduction_percent": _hist["savings_pct"],
                        "carbon_reduction_gco2e":   round(current_carbon * _hist["savings_pct"] / 100, 2),
                        "historical_day_count":     _hist["day_count"]} if _hist else {}),
                })

    # ────────────────────────────────────────────────────────────────────────
    #  5. CA-CRI REDUNDANCY + TIME-AWARE SCALE-DOWN
    #  Minimum safe count = max(CA-CRI floor, capacity floor at 70% target).
    #  Decommission (peak load fits on fewer servers): operational + embodied.
    #  Scale-down (off-peak only): operational savings during quiet hours.
    # ────────────────────────────────────────────────────────────────────────
    _sc5_count    = current_sci.get("server_count", 1)
    _sc5_workload = current_sci.get("workload_pattern") or workload_pattern

    # VMs only; skip CI/CD build farms (parallelism, not HA failover)
    if _sc5_count >= 2 and _sc5_workload != "ci_build":
        _ca_cfg = app_config.get("ca_cri", {})

        def _cp(key, default):
            v = current_sci.get(f"cacri_{key}")
            return v if v is not None else _ca_cfg.get(key, default)

        _L0         = float(_cp("L0",                 0.10))
        _beta       = float(_cp("beta",               0.35))
        _yps        = float(_cp("years_post_support", 0.0))
        _fshare     = float(_cp("failover_share",     0.80))
        _t_det      = float(_cp("t_detect_min",       10.0))
        _t_res      = float(_cp("t_restore_min",      30.0))
        _t_max      = float(_cp("t_max_min",          60.0))
        _measured   = bool(_ca_cfg.get("measured",    False))
        _crit       = bool( _cp("mission_critical",   False))
        # 99.9%+ availability requirement implies mission-critical floor (min 2 servers)
        _min_avail  = float((app_config.get("optimization_constraints") or {}).get("min_availability_percent", 0))
        if _min_avail >= 99.9:
            _crit = True
        _rto        = float(_cp("rto_minutes",        _t_max))
        _boot       = float(_cp("vm_boot_minutes",    3.0))
        _warmup_min = int(  _cp("warmup_buffer_min",  15))
        _age        = float(_cp("server_age_years",   2.0))

        # Parse peak_hours from workload_pattern ("08:00-20:00 PST") as fallback
        _wp_dict_raw  = app_config.get("workload_pattern") if isinstance(app_config.get("workload_pattern"), dict) else {}
        _wp_ph_raw    = _wp_dict_raw.get("peak_hours", "")
        _wp_pk_s_def  = _wp_pk_e_def = None
        if _wp_ph_raw:
            _ph_m = re.match(r'(\d{1,2}):\d{2}\s*[-–]\s*(\d{1,2}):\d{2}', _wp_ph_raw)
            if _ph_m:
                _wp_pk_s_def = int(_ph_m.group(1))
                _wp_pk_e_def = int(_ph_m.group(2))

        _pk_s     = _cp("peak_start_hr", _wp_pk_s_def)
        _pk_e     = _cp("peak_end_hr",   _wp_pk_e_def)
        _cpu_ceil = float(_cp("cpu_ceiling_pct", 70.0))

        _has_peak = _pk_s is not None and _pk_e is not None
        _pk_s_hr  = int(_pk_s) if _has_peak else 8
        _pk_e_hr  = int(_pk_e) if _has_peak else 17

        _cri_cfg = CRIConfig(
            server_count=_sc5_count, L0=_L0, beta=_beta,
            years_post_support=_yps, failover_share=_fshare,
            t_detect_min=_t_det, t_restore_min=_t_res, rto_min=_rto,
            mission_critical=_crit, vm_boot_minutes=_boot,
        )
        _r     = _cri_r_score(_cri_cfg).r_score
        _floor = _cri_min_servers(_cri_cfg).min_servers

        _avg_cpu    = float(current_sci.get("cpu_utilization_percent", 50.0))
        # weekend_multiplier < 1 means weekdays carry more load than the weekly average;
        # scale avg_cpu up to its weekday-only equivalent for the capacity floor
        _wkend_mult = max(0.1, min(1.0, float(_wp_dict_raw.get("weekend_multiplier", 1.0))))
        _pk_avg_cpu = min(100.0, _avg_cpu * 7.0 / (5.0 + 2.0 * _wkend_mult))

        if _has_peak:
            _hcpu = _synthetic_hourly_cpu(_sc5_workload, _pk_s_hr, _pk_e_hr, _pk_avg_cpu)
            if _pk_e_hr > _pk_s_hr:
                _pk_cpu = _hcpu[_pk_s_hr:_pk_e_hr]
                _op_cpu = _hcpu[:_pk_s_hr] + _hcpu[_pk_e_hr:]
            else:
                _pk_cpu = _hcpu[_pk_s_hr:] + _hcpu[:_pk_e_hr]
                _op_cpu = _hcpu[_pk_e_hr:_pk_s_hr]
            _pk_max = max(_pk_cpu) if _pk_cpu else _pk_avg_cpu
            _op_max = max(_op_cpu) if _op_cpu else _avg_cpu * 0.15
        else:
            _pk_max = _pk_avg_cpu
            _op_max = _avg_cpu

        _pk_cap = max(_floor, math.ceil(_pk_max * _sc5_count / _cpu_ceil))
        _op_cap = max(_floor, math.ceil(_op_max * _sc5_count / _cpu_ceil))
        _rem_pk = _sc5_count - _pk_cap
        _rem_op = _sc5_count - _op_cap

        _te_kg, _el_yr, _bv_cat = _get_boavizta_embodied(
            current_sci.get("server_type", "")
        )
        _rem_life = max(0.0, _el_yr - _age)

        if _rem_pk >= 1:
            _op_yr_g  = (current_carbon / _sc5_count) * _rem_pk * 8760
            _emb_kg   = _te_kg * (_rem_life / max(_el_yr, 1)) * _rem_pk
            _total_kg = _op_yr_g / 1000 + _emb_kg
            _cpct     = round(_rem_pk / _sc5_count * 100, 1)
            _csave_mo = round(current_cost * (_rem_pk / _sc5_count) * 730, 2) if current_cost else None

            recommendations.append({
                "type":                             "redundancy",
                "subtype":                          "decommission",
                "priority":                         "high",
                "title":                            (
                    f"Decommission {_rem_pk} redundant "
                    f"server{'s' if _rem_pk > 1 else ''}"
                ),
                "carbon_reduction_percent":         _cpct,
                "carbon_reduction_gco2e":           round(
                    (current_carbon / _sc5_count) * _rem_pk, 2
                ),
                "embodied_carbon_savings_kgco2e":   round(_emb_kg, 1),
                "total_carbon_savings_kgco2e":      round(_total_kg, 1),
                "cost_savings_per_month_usd":       _csave_mo,
                "cost_savings_per_year_usd":        round(_csave_mo * 12, 2) if _csave_mo else None,
                "cost_delta_direction":             "cheaper" if _csave_mo else None,
                "details": {
                    "current_server_count":               _sc5_count,
                    "recommended_server_count":           _pk_cap,
                    "ca_cri_floor":                       _floor,
                    "r_score":                            round(_r, 4),
                    "cacri_measured":                     _measured,
                    "mission_critical":                   _crit,
                    "peak_capacity_floor":                _pk_cap,
                    "operational_carbon_saved_kgco2e_yr": round(_op_yr_g / 1000, 1),
                    "embodied_carbon_saved_kgco2e":       round(_emb_kg, 1),
                    "total_carbon_saved_kgco2e":          round(_total_kg, 1),
                    "server_age_years":                   _age,
                    "remaining_life_years":               round(_rem_life, 1),
                    "boavizta_te_kg_co2e_per_server":     _te_kg,
                    "boavizta_el_years":                  _el_yr,
                    "boavizta_category":                  _bv_cat,
                },
                "notes": (
                    f"{_rem_pk} server{'s' if _rem_pk > 1 else ''} can be permanently "
                    f"retired — peak load fits on {_pk_cap}. "
                    f"CA-CRI floor: {_floor} (R={round(_r, 3)}, "
                    f"{'mission-critical' if _crit else 'non-critical'}). "
                    f"Saves {round(_op_yr_g / 1000, 1)} kg operational + "
                    f"{round(_emb_kg, 1)} kg embodied CO₂e."
                ),
            })

        elif _rem_op >= 1 and _has_peak:
            _pk_hrs  = (_pk_e_hr - _pk_s_hr) if _pk_e_hr > _pk_s_hr else (24 - (_pk_s_hr - _pk_e_hr))
            _op_hrs  = 24 - _pk_hrs
            _eff_hrs = max(0.0, _op_hrs - _warmup_min / 60.0)

            _op_hr_g  = (current_carbon / _sc5_count) * _rem_op
            _op_day_g = _op_hr_g * _eff_hrs
            _cpct     = round(_op_day_g / max(current_carbon * 24, 1) * 100, 1)

            _sd_at  = f"{_pk_e_hr:02d}:00"
            _su_min = _pk_s_hr * 60 - _warmup_min
            if _su_min < 0:
                _su_min += 1440
            _su_at  = f"{_su_min // 60:02d}:{_su_min % 60:02d}"

            _csave_mo = None
            if current_cost:
                _csave_mo = round(current_cost * (_rem_op / _sc5_count) * _eff_hrs * 30, 2)

            recommendations.append({
                "type":                     "redundancy",
                "subtype":                  "scale_down",
                "priority":                 "high" if _cpct > 20 else "medium",
                "title":                    (
                    f"Scale down {_sc5_count} → {_op_cap} servers "
                    f"({_sd_at}–{_su_at})"
                ),
                "carbon_reduction_percent": _cpct,
                "carbon_reduction_gco2e":   round(_op_day_g, 2),
                "cost_savings_per_month_usd": _csave_mo,
                "cost_savings_per_year_usd":  round(_csave_mo * 12, 2) if _csave_mo else None,
                "cost_delta_direction":     "cheaper" if _csave_mo else None,
                "details": {
                    "current_server_count":    _sc5_count,
                    "recommended_server_count": _op_cap,
                    "ca_cri_floor":            _floor,
                    "r_score":                 round(_r, 4),
                    "cacri_measured":          _measured,
                    "mission_critical":        _crit,
                    "peak_hours":              f"{_pk_s_hr:02d}:00–{_pk_e_hr:02d}:00",
                    "off_peak_hours":          f"{_pk_e_hr:02d}:00–{_pk_s_hr:02d}:00",
                    "scale_down_at":           _sd_at,
                    "scale_up_at":             _su_at,
                    "warmup_buffer_minutes":   _warmup_min,
                    "offpeak_hours_per_day":   round(_eff_hrs, 1),
                    "vm_boot_minutes":         _boot,
                },
                "notes": (
                    f"Scale to {_op_cap} at {_sd_at}. "
                    f"CA-CRI floor: {_floor} (R={round(_r, 3)}, {_rto:.0f}-min RTO, "
                    f"{_boot:.0f}-min VM boot). "
                    f"Bring {_rem_op} server{'s' if _rem_op > 1 else ''} back online "
                    f"at {_su_at} ({_warmup_min}-min buffer before {_pk_s_hr:02d}:00 peak)."
                ),
            })

    # ── sort: best carbon reduction first; cloud_migration already pre-sorted ──
    recommendations.sort(
        key=lambda x: x.get("carbon_reduction_percent") or x.get("carbon_delta_percent", 0),
        reverse=True,
    )

    return recommendations


# ══════════════════════════════════════════════════════════════════════════════
#  ROUTES
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/health")
def health():
    return jsonify({"status": "ok", "ts": datetime.now(timezone.utc).isoformat()})


@app.route("/api/config")
def get_public_config():
    """Return public client-side config (safe to expose — no secrets)."""
    return jsonify({
        "turnstile_site_key": CLOUDFLARE_TURNSTILE_SITE_KEY,
        "turnstile_enabled":  bool(CLOUDFLARE_TURNSTILE_SITE_KEY and CLOUDFLARE_TURNSTILE_SECRET),
    })


@app.route("/api/verify-human", methods=["POST"])
@limiter.limit("30 per minute")
def verify_human():
    """Verify a Cloudflare Turnstile token. Returns {success: true} on pass."""
    if not CLOUDFLARE_TURNSTILE_SECRET:
        # Dev / local mode — no keys configured, skip verification
        return jsonify({"success": True, "dev_mode": True})

    body  = request.get_json(force=True) or {}
    token = str(body.get("token", "")).strip()
    if not token:
        return jsonify({"success": False, "error": "Missing token"}), 400

    try:
        resp = http.post(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            data={
                "secret":   CLOUDFLARE_TURNSTILE_SECRET,
                "response": token,
                "remoteip": request.headers.get("X-Forwarded-For", request.remote_addr),
            },
            timeout=5,
        )
        result = resp.json()
        if result.get("success"):
            return jsonify({"success": True})
        return jsonify({"success": False, "errors": result.get("error-codes", [])}), 400
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 500


@app.route("/api/debug")
def debug():
    """Debug endpoint to check data loading status."""
    return jsonify({
        "data_dir": str(DATA_DIR),
        "data_dir_exists": DATA_DIR.exists(),
        "servers_loaded": len(_servers_cache),
        "apps_loaded": len(_apps_cache),
        "regions_loaded": len(_regions_cache),
        "network_loaded": bool(_network_cache),
        "servers_list": list(_servers_cache.keys()),
        "apps_list": list(_apps_cache.keys()),
        "cwd": str(Path.cwd()),
        "file_location": str(Path(__file__).parent),
    })


@app.route("/api/apps")
def list_apps():
    """Return list of all applications with basic info."""
    apps = []
    for app_name, app_data in _apps_cache.items():
        config = app_data["config"]
        apps.append({
            "app_name": config.get("app_name", app_name),
            "description": config.get("description", ""),
            "server_type": config["server_config"]["server_type"],
            "server_count": config["server_config"]["count"],
            "region": config["server_config"]["region"],
            "functional_unit": config["functional_unit"]["type"],
        })
    return jsonify({"apps": apps})


@app.route("/api/servers")
def list_servers():
    """Return all server configurations."""
    servers = []
    for name, server in _servers_cache.items():
        servers.append({
            "name": name,
            "provider": server.get("provider"),
            "vcpus": server["specifications"]["vcpus"],
            "memory_gb": server["specifications"]["memory_gb"],
            "cpu_tdp_watts": server["specifications"]["cpu_tdp_watts"],
            "embodied_gco2e": server["embodied_carbon"]["allocated_share_gco2e"],
            "pue": server["pue"]["value"],
            "cost_per_hour_usd": server.get("cost_per_hour_usd"),
        })
    return jsonify({"servers": servers})


@app.route("/api/regions")
def list_regions():
    """Return all regions with carbon intensity."""
    return jsonify({"regions": _regions_cache})


@app.route("/api/sci/<app_name>")
def get_sci(app_name: str):
    """Calculate SCI for a single app. Add ?live=true to use real-time metrics."""
    try:
        use_live = request.args.get("live", "false").lower() == "true"
        result = calculate_sci_for_app(app_name, use_live_metrics=use_live, grid_source=GRID_PROVIDER)

        # Scope 3 downstream — only for streaming-hour apps (e.g. ExpertVideos)
        app_config = (_apps_cache.get(app_name) or {}).get("config", {})
        client_ip = request.headers.get("X-Forwarded-For", request.remote_addr or "")
        if client_ip and "," in client_ip:
            client_ip = client_ip.split(",")[0].strip()
        scope3 = _calc_scope3_downstream(app_config, result.get("functional_unit_count", 0), client_ip)
        if scope3:
            result.update(scope3)

        return jsonify(result)
    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/live-metrics/<app_name>")
def get_live_metrics(app_name: str):
    """Return current CPU/memory/network from Mirantis Prometheus for one app."""
    if app_name not in _apps_cache:
        return jsonify({"error": f"App {app_name} not found"}), 404

    # Diagnostics
    kc = bool(KUBECTL_KUBECONFIG)
    in_map = app_name in APP_POD_PATTERNS

    if not kc:
        return jsonify({
            "app_name": app_name, "available": False,
            "reason": "KUBECONFIG env var is not set",
            "kubeconfig_set": False,
        })
    if not in_map:
        return jsonify({
            "app_name": app_name, "available": False,
            "reason": f"{app_name} has no pod pattern configured in APP_POD_PATTERNS",
            "kubeconfig_set": True,
        })

    # Run a quick connectivity test
    test = _exec_prometheus_query("up{job='ucp'}")
    if not test:
        # Try to get raw error by running kubectl directly
        try:
            result = subprocess.run(
                [KUBECTL_PATH, "--kubeconfig", KUBECTL_KUBECONFIG,
                 "exec", "-n", PROMETHEUS_NS, PROMETHEUS_POD,
                 "-c", PROMETHEUS_CONTAINER, "--",
                 "curl", "-s", "--cert", PROMETHEUS_CERT,
                 "--key", PROMETHEUS_KEY, "--cacert", PROMETHEUS_CA,
                 f"{PROMETHEUS_URL}/-/healthy"],
                capture_output=True, text=True, timeout=15
            )
            return jsonify({
                "app_name": app_name, "available": False,
                "reason": "Prometheus query returned no data",
                "kubeconfig_set": True,
                "kubectl_exit_code": result.returncode,
                "kubectl_stdout": result.stdout[:300],
                "kubectl_stderr": result.stderr[:300],
            })
        except Exception as e:
            return jsonify({
                "app_name": app_name, "available": False,
                "reason": "kubectl exec failed",
                "kubeconfig_set": True,
                "error": str(e),
            })

    live = get_live_metrics_for_app(app_name)
    if live is None:
        return jsonify({
            "app_name": app_name, "available": False,
            "reason": "Prometheus reachable but no container metrics found for pod pattern",
            "pod_pattern": APP_POD_PATTERNS[app_name],
            "namespace": APP_NAMESPACE,
        })
    return jsonify({"app_name": app_name, "available": True, **live})


@app.route("/api/sci/all")
def get_all_sci():
    """Calculate SCI for all apps and rank them. Add ?live=true for real-time Mirantis metrics."""
    try:
        use_live = request.args.get("live", "false").lower() == "true"
        results = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {
                pool.submit(calculate_sci_for_app, name, 1.0, use_live, GRID_PROVIDER): name
                for name in _apps_cache.keys()
            }
            for fut in as_completed(futures):
                results.append(fut.result())

        # sort by SCI score
        results.sort(key=lambda x: x["sci"])

        return jsonify({"applications": results})
    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/recommendations/<app_name>")
def get_recommendations(app_name: str):
    """Get optimization recommendations for an app."""
    try:
        current_sci = calculate_sci_for_app(app_name, grid_source=GRID_PROVIDER)
        recs = generate_optimization_recommendations(app_name, current_sci)
        return jsonify({
            "app_name": app_name,
            "current_sci": current_sci,
            "recommendations": recs,
        })
    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/sci/custom", methods=["POST"])
@limiter.limit(lambda: _RATE_CUSTOM_SCI)
def custom_sci():
    """
    Calculate SCI for a user-submitted app config (not stored on disk).
    Body fields:
      app_name          str   — display name
      server_type       str   — key from _servers_cache (e.g. "aws-m5-2xlarge")
      region            str   — region name from _regions_cache
      server_count      int   — number of instances (default 1)
      cpu_utilization_percent    float
      memory_utilization_percent float
      network_egress_gbps        float  (default 0)
      functional_unit_type       str    (default "request")
      functional_unit_per_hour   float  (default 1000)
    """
    try:
        body = request.get_json(force=True) or {}

        # ── validate required fields ──────────────────────────────────────────
        app_name     = str(body.get("app_name", "Custom App"))[:80]
        server_type  = str(body.get("server_type", ""))
        region_name  = str(body.get("region", ""))
        inline_specs = body.get("inline_specs")  # dict for on-prem / unknown hardware

        if not region_name:
            return jsonify({"error": "region is required"}), 400

        # Must have either a known server_type OR inline_specs
        if not server_type and not inline_specs:
            return jsonify({"error": "Provide server_type or inline_specs"}), 400
        if server_type and server_type not in _servers_cache:
            return jsonify({"error": f"Unknown server_type: {server_type}"}), 400

        # ── clamp numeric inputs to sane ranges ───────────────────────────────
        server_count = max(1, min(int(body.get("server_count", 1)), 10_000))
        avg_cpu      = max(0.0, min(float(body.get("cpu_utilization_percent", 50)), 100.0))
        avg_mem      = max(0.0, min(float(body.get("memory_utilization_percent", 50)), 100.0))
        net_gbps     = max(0.0, min(float(body.get("network_egress_gbps", 0)), 1_000.0))
        fu_type      = str(body.get("functional_unit_type", "request"))[:60]
        fu_per_hour  = max(1.0, min(float(body.get("functional_unit_per_hour", 1000)), 1_000_000_000.0))
        _VALID_GRID_SOURCES = {"eia", "electricitymaps", "watttime", "static"}
        _gs = str(body.get("grid_source", GRID_PROVIDER))[:30]
        grid_source = _gs if _gs in _VALID_GRID_SOURCES else GRID_PROVIDER

        # ── CA-CRI redundancy + scale-down inputs ─────────────────────────────
        _VALID_WORKLOAD_PATTERNS = {"continuous", "burst", "steady-state", "ci_build", "scheduled", "on_demand"}
        _wp = str(body.get("workload_pattern", "continuous"))[:40]
        workload_pattern_custom = _wp if _wp in _VALID_WORKLOAD_PATTERNS else "continuous"
        _mc_raw = body.get("cacri_mission_critical", False)
        cacri_params: dict = {
            "cacri_mission_critical":  bool(_mc_raw),
            "cacri_rto_minutes":       max(1.0,  min(float(body.get("cacri_rto_minutes",        60)),     10080.0)),
            "cacri_failover_share":    max(0.0,  min(float(body.get("cacri_failover_share",      0.80)),  1.0)),
            "cacri_vm_boot_minutes":   max(0.5,  min(float(body.get("cacri_vm_boot_minutes",     3.0)),   60.0)),
            "cacri_server_age_years":  max(0.0,  min(float(body.get("cacri_server_age_years",    2.0)),   20.0)),
            "cacri_warmup_buffer_min": max(0,    min(int(  body.get("cacri_warmup_buffer_min",   15)),    120)),
            "cacri_cpu_ceiling_pct":   max(1.0,  min(float(body.get("cacri_cpu_ceiling_pct",     70.0)),  100.0)),
        }
        _ps = body.get("cacri_peak_start_hr")
        _pe = body.get("cacri_peak_end_hr")
        if _ps is not None:
            cacri_params["cacri_peak_start_hr"] = max(0, min(int(_ps), 23))
        if _pe is not None:
            cacri_params["cacri_peak_end_hr"] = max(0, min(int(_pe), 23))

        # ── resolve server specs ──────────────────────────────────────────────
        region_info = next((r for r in _regions_cache if r["name"] == region_name), None)
        if not region_info:
            return jsonify({"error": f"Unknown region: {region_name}"}), 400

        server = None
        if server_type:
            server      = _servers_cache[server_type]
            vcpus_alloc = server["specifications"]["vcpus"]
            vcpus_total = server["specifications"]["vcpus_total"]
            mem_gb      = server["specifications"]["memory_gb"]
            tdp         = server["specifications"]["cpu_tdp_watts"]
            pue         = server["pue"]["value"]
            lifespan_s  = server["lifespan"]["seconds"]
            provider    = server.get("provider", "")
            instance_type_key = server.get("instance_type", "")
        else:
            # On-prem / custom hardware — user-supplied specs
            vcpus_alloc = max(1, min(int(inline_specs.get("vcpus", 8)), 10_000))
            vcpus_total = vcpus_alloc  # dedicated hardware, no sharing
            mem_gb      = max(1.0, min(float(inline_specs.get("memory_gb", 32)), 100_000.0))
            tdp         = max(1.0, min(float(inline_specs.get("cpu_tdp_watts", 200)), 10_000.0))
            pue         = max(1.0, min(float(inline_specs.get("pue", 1.5)), 3.0))
            lifespan_s  = 4 * 365 * 24 * 3600  # 4-year default
            provider    = "On-Premises"
            instance_type_key = ""
            server_type = "custom-hardware"

        grid = _fetch_grid(
            em_zone                 = region_info.get("electricity_maps_zone"),
            fallback_gco2           = region_info["fallback_intensity_gco2_kwh"],
            watttime_region         = region_info.get("watttime_region"),
            eia_respondent          = region_info.get("eia_respondent"),
            eia_fallback_respondent = region_info.get("eia_fallback_respondent"),
            grid_source             = grid_source,
        )
        intensity = grid["intensity_gco2_kwh"]

        # ── SCI pipeline (same math as calculate_sci_for_app) ─────────────────
        dur_h  = 1.0

        # Embodied carbon: Boavizta (cloud) → inline_specs value → cached server value
        if inline_specs:
            # On-prem: use user-supplied value or a rough default (500kg per server)
            user_emb   = inline_specs.get("embodied_carbon_gco2e")
            emb_total  = float(user_emb) if user_emb else 500_000.0
            emb_source = "user-input" if user_emb else "default-estimate"
        else:
            boavizta_emb = _boavizta.get_embodied_carbon(
                provider                = provider,
                instance_type           = instance_type_key,
                cpu_utilization_percent = avg_cpu,
            )
            cached_emb = server.get("embodied_carbon", {}).get("allocated_share_gco2e") if server else None
            emb_total  = boavizta_emb if boavizta_emb is not None \
                         else (cached_emb if cached_emb is not None else 500_000.0)
            emb_source = "boavizta" if boavizta_emb is not None else ("cached" if cached_emb is not None else "default-estimate")

        fu_count = fu_per_hour * dur_h
        _pipe = compute_sci_pipeline(
            avg_cpu=avg_cpu, avg_mem=avg_mem, net_gbps=net_gbps,
            tdp=tdp, vcpus_alloc=vcpus_alloc, vcpus_total=vcpus_total,
            mem_gb=mem_gb, pue=pue, intensity=intensity,
            server_count=server_count, duration_hours=dur_h,
            fu_count=fu_count, emb_total=emb_total, lifespan_s=lifespan_s,
        )
        sci              = _pipe["sci"]
        carbon_total     = _pipe["carbon_gco2e"]
        carbon_op_total  = _pipe["carbon_operational_gco2e"]
        carbon_emb_total = _pipe["carbon_embodied_gco2e"]
        energy_total     = _pipe["total_energy_kwh"]

        cost_per_hr = server.get("cost_per_hour_usd") if server else None
        cost_total  = round(cost_per_hr * server_count * dur_h, 2) if cost_per_hr else None

        sci_result = {
            "app_name":                    app_name,
            "sci":                         round(sci, 8),
            "functional_unit":             fu_type,
            "functional_unit_count":       fu_count,
            "functional_unit_source":      "user-input",
            "carbon_gco2e":                round(carbon_total, 4),
            "carbon_operational_gco2e":    round(carbon_op_total, 4),
            "carbon_embodied_gco2e":       round(carbon_emb_total, 4),
            "total_energy_kwh":            round(energy_total, 6),
            "grid_intensity_gco2_kwh":     intensity,
            "grid_source":                 grid["source"],
            "region":                      region_name,
            "server_type":                 server_type,
            "server_count":                server_count,
            "cost_usd":                    cost_total,
            "metrics_source":              "user-input",
            "replicas_source":             "user-input",
            "cpu_utilization_percent":     avg_cpu,
            "memory_utilization_percent":  avg_mem,
            "is_custom":                   True,
            "embodied_carbon_source":      emb_source,
            "timestamp":                   datetime.now(timezone.utc).isoformat(),
        }
        sci_result.update({"workload_pattern": workload_pattern_custom, **cacri_params})

        # Scope 3 downstream — applies to custom apps too if functional unit is streaming-hour
        client_ip = request.headers.get("X-Forwarded-For", request.remote_addr or "")
        if client_ip and "," in client_ip:
            client_ip = client_ip.split(",")[0].strip()
        scope3 = _calc_scope3_downstream({"functional_unit": {"type": fu_type}}, fu_count, client_ip)
        if scope3:
            sci_result.update(scope3)

        recs = generate_optimization_recommendations(app_name, sci_result)
        return jsonify({**sci_result, "network_egress_gbps": net_gbps, "recommendations": recs})

    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


LANGUAGE_OPTIMIZER_URL = os.environ.get("LANGUAGE_OPTIMIZER_URL", "http://localhost:8000")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")


@app.route("/api/language-optimize", methods=["POST"])
@limiter.limit(lambda: _RATE_LANG_OPT)
def language_optimize():
    """Proxy to the Language Optimizer service to analyze code for energy efficiency."""
    try:
        payload = request.get_json(force=True)
        if not payload or "code" not in payload or "filename" not in payload:
            return jsonify({"error": "Missing required fields: code, filename"}), 400

        resp = http.post(
            f"{LANGUAGE_OPTIMIZER_URL}/api/analyze",
            json=payload,
            timeout=120,
        )
        return Response(resp.content, status=resp.status_code, content_type="application/json")
    except http.exceptions.ConnectionError:
        return jsonify({"error": "Language Optimizer service is unavailable"}), 503
    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/language-optimize-status/<job_id>", methods=["GET"])
def language_optimize_status(job_id):
    """Proxy job-status polling to the Language Optimizer service."""
    try:
        resp = http.get(
            f"{LANGUAGE_OPTIMIZER_URL}/api/jobs/{job_id}",
            timeout=10,
        )
        return Response(resp.content, status=resp.status_code, content_type="application/json")
    except http.exceptions.ConnectionError:
        return jsonify({"error": "Language Optimizer service is unavailable"}), 503
    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/ado/details")
def get_ado_details():
    """
    Return Azure DevOps agent pool status and 28-day build/release breakdown.
    Always returns 200 with a structured body so the frontend can display the
    real reason for any failure instead of a generic error message.
    Returns ok=False reason=loading while the background pre-warm is still running.
    """
    try:
        if not ADO_ORG_LIST or not ADO_PAT:
            mock_path = APPS_DIR / "AzureDevOps" / "mock-ado.json"
            with open(mock_path) as f:
                details = json.load(f)
            try:
                sci = calculate_sci_for_app("AzureDevOps", grid_source=GRID_PROVIDER)
                agent_count = sci.get("server_count", 1)
                details["carbon_per_agent_gco2e"] = round(sci["carbon_gco2e"] / max(agent_count, 1), 4)
                details["total_carbon_gco2e"] = sci["carbon_gco2e"]
                details["grid_intensity_gco2_kwh"] = sci["grid_intensity_gco2_kwh"]
            except Exception:
                pass
            details["ok"] = True
            details["source"] = "mock"
            return jsonify(details)

        # If the background pre-warm hasn't finished yet, return immediately
        # so nginx doesn't time out. The frontend will retry.
        if not _prewarm_done:
            return jsonify({
                "ok": False,
                "reason": "loading",
                "message": "ADO data is being fetched in the background. Please wait a moment and try again.",
                "retry_after": 8,
            })

        details = _fetch_ado_details()
        if details is None:
            return jsonify({
                "ok": False,
                "reason": "api_error",
                "message": "ADO API call succeeded but returned no data. "
                           "Check that the PAT has Build/Release/Project read scopes and has not expired.",
            })

        # Attach per-agent carbon estimate from current SCI calculation
        try:
            sci = calculate_sci_for_app("AzureDevOps")
            agent_count = sci.get("server_count", 1)
            details["carbon_per_agent_gco2e"] = round(sci["carbon_gco2e"] / max(agent_count, 1), 4)
            details["total_carbon_gco2e"] = sci["carbon_gco2e"]
            details["grid_intensity_gco2_kwh"] = sci["grid_intensity_gco2_kwh"]
        except Exception:
            pass

        details["ok"] = True
        return jsonify(details)
    except Exception as e:
        traceback.print_exc()
        return jsonify({"ok": False, "reason": "exception", "message": str(e)})


@app.route("/api/grid-providers")
def grid_providers():
    """
    Return which grid intensity providers are available.
    Each live provider is health-checked (cached 5 min) — only those that
    respond successfully are returned. Static is always included.
    """
    p = _get_providers()
    candidates = [
        ("eia",              "EIA (US live)",             p.eia),
        ("electricitymaps",  "Electricity Maps (live)",   p.em),
        ("watttime",         "WattTime (live)",           p.wt),
    ]
    result = [{"id": "static", "label": "Static (built-in)"}]

    def _check(item):
        pid, label, provider = item
        try:
            if provider and provider.health_check():
                return {"id": pid, "label": label}
        except Exception as exc:
            print(f"[grid-providers] health_check failed for {pid}: {exc}", flush=True)
        return None

    with ThreadPoolExecutor(max_workers=3) as ex:
        try:
            for outcome in ex.map(_check, candidates, timeout=10):
                if outcome:
                    result.append(outcome)
        except Exception as exc:
            print(f"[grid-providers] map error: {exc}", flush=True)

    return jsonify({"providers": result})


@app.route("/api/compare")
@limiter.limit(lambda: _RATE_COMPARE)
def compare_all():
    """
    Full comparison endpoint:
      - SCI for all apps
      - Recommendations for each
      - Regional carbon intensity comparison
    Accepts ?live=true to use Prometheus live metrics.
    """
    use_live    = request.args.get("live", "false").lower() == "true"
    grid_source = request.args.get("grid", GRID_PROVIDER)
    try:
        app_names = list(_apps_cache.keys())

        client_ip = request.headers.get("X-Forwarded-For", request.remote_addr or "")
        if client_ip and "," in client_ip:
            client_ip = client_ip.split(",")[0].strip()

        def _calc_one(name):
            sci = calculate_sci_for_app(name, use_live_metrics=use_live, grid_source=grid_source)
            recs = generate_optimization_recommendations(name, sci)
            app_config = (_apps_cache.get(name) or {}).get("config", {})
            scope3 = _calc_scope3_downstream(app_config, sci.get("functional_unit_count", 0), client_ip)
            if scope3:
                sci.update(scope3)
            return {"app": sci, "recommendations": recs}

        results = []
        with ThreadPoolExecutor(max_workers=len(app_names)) as ex:
            futures = {ex.submit(_calc_one, n): n for n in app_names}
            for fut in as_completed(futures):
                try:
                    results.append(fut.result())
                except Exception as exc:
                    print(f"[compare] {futures[fut]} failed: {exc}", flush=True)
        results.sort(key=lambda x: (x["app"]["carbon_gco2e"], x["app"].get("functional_unit", "")))

        # regional carbon intensity snapshot — fetched in parallel
        def _fetch_region(region):
            grid = _fetch_grid(
                em_zone=region.get("electricity_maps_zone"),
                fallback_gco2=region["fallback_intensity_gco2_kwh"],
                watttime_region=region.get("watttime_region"),
                eia_respondent=region.get("eia_respondent"),
                eia_fallback_respondent=region.get("eia_fallback_respondent"),
                grid_source=grid_source,
            )
            return {
                "name": region["name"],
                "location": region["location"],
                "provider": region.get("provider", ""),
                "intensity_gco2_kwh": grid["intensity_gco2_kwh"],
                "source": grid["source"],
                "renewable_percent": region["renewable_percent"],
            }

        region_intensities = []
        with ThreadPoolExecutor(max_workers=20) as ex:
            reg_futures = {ex.submit(_fetch_region, r): r for r in _regions_cache}
            for fut in as_completed(reg_futures):
                try:
                    region_intensities.append(fut.result())
                except Exception as exc:
                    print(f"[compare] region fetch failed: {exc}", flush=True)

        return jsonify({
            "applications": results,
            "regions": region_intensities,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


# ══════════════════════════════════════════════════════════════════════════════
#  STARTUP
# ══════════════════════════════════════════════════════════════════════════════

# Load data at module import time (works with both Flask dev server and Gunicorn)
print("\n" + "="*60)
print("  Enterprise SCI Platform - Backend Loading Data")
print("="*60)
print(f"Current working directory: {Path.cwd()}")
print(f"Script location: {Path(__file__).parent}")
print(f"Expected data directory: {DATA_DIR}")
print(f"Data directory exists: {DATA_DIR.exists()}")

if DATA_DIR.exists():
    print(f"\nContents of {DATA_DIR}:")
    try:
        for item in DATA_DIR.iterdir():
            print(f"  - {item.name}")
    except Exception as e:
        print(f"  Error listing: {e}")
else:
    print("\n⚠️  WARNING: Data directory not found!")
    print(f"   Looking for: {DATA_DIR}")
    print("   Make sure Docker volume is mounted correctly")

@app.route("/api/pricing")
def pricing_status():
    """Debug: show current price cache (sources and values)."""
    return jsonify(_pricing.cache_summary())


@app.route("/api/admin/reload-prices", methods=["POST"])
@limiter.limit(lambda: _RATE_ADMIN)
def admin_reload_prices():
    """Force-refresh the price cache. Requires JWT with sub == ADMIN_UUID."""
    if not JWT_SECRET or not ADMIN_UUID:
        return jsonify({"error": "Admin endpoint not configured (set JWT_SECRET and ADMIN_UUID)"}), 503

    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return jsonify({"error": "Missing Bearer token"}), 401
    token = auth[7:]

    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        if payload.get("sub") != ADMIN_UUID:
            return jsonify({"error": "Invalid subject in token"}), 401
    except jwt.PyJWTError as exc:
        return jsonify({"error": f"Token error: {exc}"}), 401

    try:
        summary = _pricing.refresh(do_token=DO_API_TOKEN, gcp_key=GCP_BILLING_API_KEY, aws_key=AWS_ACCESS_KEY_ID, aws_secret=AWS_SECRET_ACCESS_KEY)
        return jsonify({"status": "ok", "summary": summary})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


print("\nLoading data files...")
load_all_data()
print("="*60 + "\n")

# Pre-warm slow caches in the background so the first live-mode request
# responds immediately instead of waiting 30-60 s for cold ADO + GA4 data.

_prewarm_done = False

def _prewarm_live_caches():
    global _prewarm_done
    try:
        print("[startup] pre-warming ADO + GA4 caches...", flush=True)
        _fetch_ado_runs_per_hour()
        _fetch_ado_details()
        for _name in list(_apps_cache.keys()):
            _fetch_ga_views_per_hour(_name)
        print("[startup] cache pre-warm complete", flush=True)
    except Exception as _exc:
        print(f"[startup] cache pre-warm error: {_exc}", flush=True)
    finally:
        _prewarm_done = True

_threading.Thread(target=_prewarm_live_caches, daemon=True).start()


def _prewarm_pricing():
    try:
        print("[startup] pre-warming pricing cache...", flush=True)
        _pricing.refresh(do_token=DO_API_TOKEN, gcp_key=GCP_BILLING_API_KEY, aws_key=AWS_ACCESS_KEY_ID, aws_secret=AWS_SECRET_ACCESS_KEY)
        print("[startup] pricing cache pre-warm complete", flush=True)
    except Exception as _exc:
        print(f"[startup] pricing cache pre-warm error: {_exc}", flush=True)

_threading.Thread(target=_prewarm_pricing, daemon=True).start()


def _prewarm_historical_timeshifting():
    """
    Pre-compute the rolling 90-day historical time-shifting average for every
    non-continuous workload app that has an EIA respondent configured.
    Runs once at startup so the first recommendations request finds a warm cache.
    """
    import time as _time
    _time.sleep(15)  # let other pre-warms start first
    p = _get_providers()
    if not p.hist_shifting:
        return
    # Collect EIA respondents for regions used by non-continuous workload apps
    _respondents: set[str] = set()
    for app_data in _apps_cache.values():
        cfg   = app_data["config"]
        wp    = cfg.get("workload_pattern", {})
        wtype = (wp if isinstance(wp, str) else wp.get("type", "")).lower()
        if not any(x in wtype for x in ("ci", "build", "burst", "batch", "scheduled", "demand")):
            continue
        region_name = cfg.get("server_config", {}).get("region", "")
        rinfo = next((r for r in _regions_cache if r["name"] == region_name), None)
        if rinfo and rinfo.get("eia_respondent") and rinfo.get("typical_best_hours"):
            _respondents.add(rinfo["eia_respondent"])
    for respondent in _respondents:
        try:
            result = p.hist_shifting.get_saving(respondent)
            if result:
                print(
                    f"[startup] historical time-shifting {respondent}: "
                    f"{result['savings_pct']}% over {result['day_count']} days",
                    flush=True,
                )
        except Exception as _exc:
            print(f"[startup] historical time-shifting error {respondent}: {_exc}", flush=True)

_threading.Thread(target=_prewarm_historical_timeshifting, daemon=True).start()


if __name__ == "__main__":
    print("Starting Flask development server on http://0.0.0.0:5000")
    app.run(host="0.0.0.0", port=5000, debug=False)
