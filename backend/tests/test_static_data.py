"""
Static data integrity tests — validate JSON files in /app/data (or ../data)
without touching Flask or the network.
Covers: app configs, server specs, region data, cross-references.
"""
import json
from pathlib import Path

import pytest

# Mirror app.py's data directory resolution
_docker_data = Path("/app/data")
_local_data  = Path(__file__).parent.parent.parent / "data"
DATA_DIR     = _docker_data if _docker_data.exists() else _local_data

APPS_DIR    = DATA_DIR / "apps"
SERVERS_DIR = DATA_DIR / "servers"
REGIONS_FILE = DATA_DIR / "regions" / "grid-regions.json"


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def app_configs() -> dict:
    """Load all app configs keyed by folder name."""
    configs = {}
    for folder in sorted(APPS_DIR.iterdir()):
        cfg_file = folder / "config.json"
        if cfg_file.exists():
            with cfg_file.open() as f:
                configs[folder.name] = json.load(f)
    return configs


@pytest.fixture(scope="module")
def servers() -> dict:
    """Load all server specs keyed by instance_type (filename stem)."""
    specs = {}
    for f in sorted(SERVERS_DIR.glob("*.json")):
        with f.open() as fh:
            specs[f.stem] = json.load(fh)
    return specs


@pytest.fixture(scope="module")
def regions() -> list:
    """Load all region entries."""
    with REGIONS_FILE.open() as f:
        data = json.load(f)
    return data["regions"]


@pytest.fixture(scope="module")
def region_names(regions) -> set:
    return {r["name"] for r in regions}


# ── Data directory ────────────────────────────────────────────────────────────

class TestDataDirectory:
    def test_data_dir_exists(self):
        assert DATA_DIR.exists(), f"DATA_DIR not found: {DATA_DIR}"

    def test_apps_dir_exists(self):
        assert APPS_DIR.exists()

    def test_servers_dir_exists(self):
        assert SERVERS_DIR.exists()

    def test_regions_file_exists(self):
        assert REGIONS_FILE.exists()

    def test_exactly_6_app_folders(self, app_configs):
        assert len(app_configs) == 6

    def test_at_least_8_server_files(self, servers):
        assert len(servers) >= 8


# ── App configs ───────────────────────────────────────────────────────────────

class TestAppConfigs:
    APP_CONFIG_REQUIRED = [
        "server_config",
        "average_usage",
        "functional_unit",
    ]

    SERVER_CONFIG_REQUIRED = ["server_type", "count", "region"]
    AVERAGE_USAGE_REQUIRED = ["cpu_utilization_percent", "memory_utilization_percent"]
    FUNCTIONAL_UNIT_REQUIRED = ["type", "average_per_hour"]

    def test_all_apps_have_server_config(self, app_configs):
        for name, cfg in app_configs.items():
            assert "server_config" in cfg, f"{name}: missing server_config"

    def test_all_apps_have_average_usage(self, app_configs):
        for name, cfg in app_configs.items():
            assert "average_usage" in cfg, f"{name}: missing average_usage"

    def test_all_apps_have_functional_unit(self, app_configs):
        for name, cfg in app_configs.items():
            assert "functional_unit" in cfg, f"{name}: missing functional_unit"

    def test_server_config_has_server_type(self, app_configs):
        for name, cfg in app_configs.items():
            sc = cfg["server_config"]
            assert "server_type" in sc, f"{name}: server_config missing server_type"
            assert sc["server_type"], f"{name}: server_type is empty"

    def test_server_config_has_count(self, app_configs):
        for name, cfg in app_configs.items():
            sc = cfg["server_config"]
            assert "count" in sc, f"{name}: server_config missing count"
            assert sc["count"] >= 1, f"{name}: server count must be >= 1"

    def test_server_config_has_region(self, app_configs):
        for name, cfg in app_configs.items():
            sc = cfg["server_config"]
            assert "region" in sc, f"{name}: server_config missing region"
            assert sc["region"], f"{name}: region is empty"

    def test_cpu_utilization_in_valid_range(self, app_configs):
        for name, cfg in app_configs.items():
            cpu = cfg["average_usage"]["cpu_utilization_percent"]
            assert 0 <= cpu <= 100, f"{name}: cpu_utilization_percent={cpu} out of range"

    def test_memory_utilization_in_valid_range(self, app_configs):
        for name, cfg in app_configs.items():
            mem = cfg["average_usage"]["memory_utilization_percent"]
            assert 0 <= mem <= 100, f"{name}: memory_utilization_percent={mem} out of range"

    def test_functional_unit_has_type(self, app_configs):
        for name, cfg in app_configs.items():
            fu = cfg["functional_unit"]
            assert "type" in fu, f"{name}: functional_unit missing type"
            assert fu["type"], f"{name}: functional_unit type is empty"

    def test_functional_unit_average_per_hour_positive(self, app_configs):
        for name, cfg in app_configs.items():
            fu = cfg["functional_unit"]
            avg = fu.get("average_per_hour")
            if avg is not None:
                assert avg > 0, f"{name}: average_per_hour must be > 0, got {avg}"

    def test_azure_devops_app_name_in_config(self, app_configs):
        cfg = app_configs["AzureDevOps"]
        assert cfg["server_config"]["server_type"] == "vsphere-build-node"

    def test_meritval_uses_do_server(self, app_configs):
        cfg = app_configs["MeritVal"]
        assert cfg["server_config"]["server_type"] == "do-basic-2vcpu"

    def test_expert_music_uses_gcp_server(self, app_configs):
        cfg = app_configs["ExpertMusic"]
        assert cfg["server_config"]["server_type"] == "gcp-n2-standard-4"


# ── Cross-references: apps → servers ─────────────────────────────────────────

class TestAppServerReferences:
    def test_all_server_types_exist_in_servers_data(self, app_configs, servers):
        for name, cfg in app_configs.items():
            server_type = cfg["server_config"]["server_type"]
            assert server_type in servers, (
                f"{name} references server_type '{server_type}' "
                f"which does not exist in servers data. "
                f"Available: {sorted(servers.keys())}"
            )


# ── Cross-references: apps → regions ─────────────────────────────────────────

class TestAppRegionReferences:
    def test_all_regions_exist_in_regions_data(self, app_configs, region_names):
        for name, cfg in app_configs.items():
            region = cfg["server_config"]["region"]
            assert region in region_names, (
                f"{name} references region '{region}' "
                f"which does not exist in regions data."
            )


# ── Server specs ──────────────────────────────────────────────────────────────

class TestServerSpecs:
    def test_all_servers_have_specifications(self, servers):
        for name, spec in servers.items():
            assert "specifications" in spec, f"{name}: missing specifications"

    def test_all_servers_have_vcpus(self, servers):
        for name, spec in servers.items():
            assert "vcpus" in spec["specifications"], f"{name}: missing vcpus"
            assert spec["specifications"]["vcpus"] >= 1

    def test_all_servers_have_memory_gb(self, servers):
        for name, spec in servers.items():
            assert "memory_gb" in spec["specifications"], f"{name}: missing memory_gb"
            assert spec["specifications"]["memory_gb"] > 0

    def test_all_servers_have_tdp(self, servers):
        for name, spec in servers.items():
            assert "cpu_tdp_watts" in spec["specifications"], f"{name}: missing cpu_tdp_watts"
            assert spec["specifications"]["cpu_tdp_watts"] > 0

    def test_all_servers_have_embodied_carbon(self, servers):
        for name, spec in servers.items():
            assert "embodied_carbon" in spec, f"{name}: missing embodied_carbon"

    def test_all_servers_have_allocated_share_gco2e(self, servers):
        for name, spec in servers.items():
            ec = spec["embodied_carbon"]
            assert "allocated_share_gco2e" in ec, f"{name}: missing allocated_share_gco2e"
            assert ec["allocated_share_gco2e"] > 0, f"{name}: allocated_share_gco2e must be > 0"

    def test_all_servers_have_pue(self, servers):
        for name, spec in servers.items():
            assert "pue" in spec, f"{name}: missing pue"
            pue_val = spec["pue"]["value"]
            assert pue_val >= 1.0, f"{name}: PUE must be >= 1.0, got {pue_val}"
            assert pue_val <= 3.0, f"{name}: PUE > 3.0 seems incorrect for {name}"

    def test_all_servers_have_lifespan(self, servers):
        for name, spec in servers.items():
            assert "lifespan" in spec, f"{name}: missing lifespan"
            assert spec["lifespan"]["seconds"] > 0, f"{name}: lifespan.seconds must be > 0"

    def test_vcpus_alloc_not_greater_than_vcpus_total(self, servers):
        for name, spec in servers.items():
            vcpus = spec["specifications"]["vcpus"]
            total = spec["specifications"].get("vcpus_total", vcpus)
            assert vcpus <= total, (
                f"{name}: vcpus ({vcpus}) > vcpus_total ({total})"
            )

    def test_do_basic_2vcpu_has_expected_spec(self, servers):
        s = servers["do-basic-2vcpu"]
        assert s["specifications"]["vcpus"] == 2
        assert s["specifications"]["memory_gb"] == 2
        assert s["cost_per_hour_usd"] == pytest.approx(0.025)


# ── Region data ───────────────────────────────────────────────────────────────

class TestRegionData:
    def test_all_regions_have_name(self, regions):
        for r in regions:
            assert "name" in r
            assert r["name"], "region name is empty"

    def test_all_regions_have_fallback_intensity(self, regions):
        for r in regions:
            assert "fallback_intensity_gco2_kwh" in r, (
                f"Region '{r.get('name')}' missing fallback_intensity_gco2_kwh"
            )

    def test_fallback_intensity_positive(self, regions):
        for r in regions:
            val = r["fallback_intensity_gco2_kwh"]
            assert val > 0, f"Region '{r['name']}': fallback_intensity_gco2_kwh={val} must be > 0"

    def test_no_duplicate_region_names(self, regions):
        names = [r["name"] for r in regions]
        assert len(names) == len(set(names)), "Duplicate region names found"

    def test_on_prem_dc_exists(self, regions):
        names = {r["name"] for r in regions}
        assert "on-prem-dc" in names

    def test_do_nyc1_exists(self, regions):
        names = {r["name"] for r in regions}
        assert "do-nyc1" in names

    def test_us_east_1_has_expected_intensity(self, regions):
        r = next((x for x in regions if x["name"] == "us-east-1"), None)
        assert r is not None
        assert r["fallback_intensity_gco2_kwh"] == 420

    def test_ca_central_1_is_low_carbon(self, regions):
        # Montreal hydro should be < 100 gCO2/kWh
        r = next((x for x in regions if x["name"] == "ca-central-1"), None)
        if r:
            assert r["fallback_intensity_gco2_kwh"] < 100
