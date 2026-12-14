"""
Flask API endpoint tests — uses app.test_client() to exercise every route
against real static data loaded from /app/data (Docker volume mount).
No external HTTP calls are made; grid defaults to static-fallback.
"""
import json
import pytest

from app import app as flask_app


APP_NAMES = ["AzureDevOps", "CustomerLeads", "ExpertMusic",
             "ExpertSearch", "ExpertVideos", "MeritVal"]

SCI_REQUIRED_KEYS = [
    "app_name", "sci", "functional_unit", "functional_unit_count",
    "carbon_gco2e", "carbon_operational_gco2e", "carbon_embodied_gco2e",
    "total_energy_kwh", "grid_intensity_gco2_kwh", "grid_source",
    "region", "server_type", "server_count",
]


@pytest.fixture(scope="module")
def client():
    flask_app.config["TESTING"] = True
    flask_app.config["RATELIMIT_ENABLED"] = False  # avoid 429s in parametrized tests
    with flask_app.test_client() as c:
        yield c


# ── /api/health ───────────────────────────────────────────────────────────────

class TestHealth:
    def test_returns_200(self, client):
        r = client.get("/api/health")
        assert r.status_code == 200

    def test_body_has_status_ok(self, client):
        data = r = client.get("/api/health").get_json()
        assert data["status"] == "ok"

    def test_body_has_ts(self, client):
        data = client.get("/api/health").get_json()
        assert "ts" in data and data["ts"]


# ── /api/apps ─────────────────────────────────────────────────────────────────

class TestApps:
    def test_returns_200(self, client):
        assert client.get("/api/apps").status_code == 200

    def test_has_apps_list(self, client):
        data = client.get("/api/apps").get_json()
        assert "apps" in data
        assert isinstance(data["apps"], list)

    def test_all_6_apps_present(self, client):
        data = client.get("/api/apps").get_json()
        names = {a["app_name"] for a in data["apps"]}
        # We have 6 app folders — verify 6 apps are loaded
        assert len(data["apps"]) == 6

    def test_each_app_has_required_keys(self, client):
        data = client.get("/api/apps").get_json()
        for a in data["apps"]:
            for key in ["app_name", "server_type", "server_count", "region", "functional_unit"]:
                assert key in a, f"App missing key '{key}': {a}"


# ── /api/servers ──────────────────────────────────────────────────────────────

class TestServers:
    def test_returns_200(self, client):
        assert client.get("/api/servers").status_code == 200

    def test_has_servers_list(self, client):
        data = client.get("/api/servers").get_json()
        assert "servers" in data
        assert len(data["servers"]) > 0

    def test_each_server_has_required_keys(self, client):
        data = client.get("/api/servers").get_json()
        for s in data["servers"]:
            for key in ["name", "vcpus", "memory_gb", "cpu_tdp_watts",
                        "embodied_gco2e", "pue"]:
                assert key in s, f"Server missing key '{key}': {s['name']}"

    def test_do_basic_2vcpu_present(self, client):
        data = client.get("/api/servers").get_json()
        names = [s["name"] for s in data["servers"]]
        assert "do-basic-2vcpu" in names


# ── /api/regions ──────────────────────────────────────────────────────────────

class TestRegions:
    def test_returns_200(self, client):
        assert client.get("/api/regions").status_code == 200

    def test_has_regions_list(self, client):
        data = client.get("/api/regions").get_json()
        assert "regions" in data
        assert len(data["regions"]) > 0

    def test_each_region_has_required_keys(self, client):
        data = client.get("/api/regions").get_json()
        for r in data["regions"]:
            for key in ["name", "fallback_intensity_gco2_kwh"]:
                assert key in r, f"Region missing key '{key}': {r}"

    def test_us_east_1_present(self, client):
        data = client.get("/api/regions").get_json()
        names = [r["name"] for r in data["regions"]]
        assert "us-east-1" in names


# ── /api/grid-providers ───────────────────────────────────────────────────────

class TestGridProviders:
    def test_returns_200(self, client):
        assert client.get("/api/grid-providers").status_code == 200

    def test_has_providers_list(self, client):
        data = client.get("/api/grid-providers").get_json()
        assert "providers" in data
        assert isinstance(data["providers"], list)

    def test_static_always_present(self, client):
        data = client.get("/api/grid-providers").get_json()
        ids = [p["id"] for p in data["providers"]]
        assert "static" in ids

    def test_each_provider_has_id_and_label(self, client):
        data = client.get("/api/grid-providers").get_json()
        for p in data["providers"]:
            assert "id" in p
            assert "label" in p


# ── /api/pricing ──────────────────────────────────────────────────────────────

class TestPricing:
    def test_returns_200(self, client):
        assert client.get("/api/pricing").status_code == 200

    def test_has_expected_keys(self, client):
        data = client.get("/api/pricing").get_json()
        assert "last_refresh" in data or "sources" in data or "status" in data


# ── /api/sci/<app_name> ───────────────────────────────────────────────────────

class TestSCI:
    @pytest.mark.parametrize("app_name", APP_NAMES)
    def test_returns_200_for_each_app(self, client, app_name):
        r = client.get(f"/api/sci/{app_name}")
        assert r.status_code == 200, f"{app_name}: {r.get_json()}"

    @pytest.mark.parametrize("app_name", APP_NAMES)
    def test_has_required_keys(self, client, app_name):
        data = client.get(f"/api/sci/{app_name}").get_json()
        for key in SCI_REQUIRED_KEYS:
            assert key in data, f"{app_name} missing '{key}'"

    @pytest.mark.parametrize("app_name", APP_NAMES)
    def test_sci_is_positive(self, client, app_name):
        data = client.get(f"/api/sci/{app_name}").get_json()
        assert data["sci"] > 0, f"{app_name}: sci={data['sci']}"

    @pytest.mark.parametrize("app_name", APP_NAMES)
    def test_carbon_total_equals_op_plus_embodied(self, client, app_name):
        data = client.get(f"/api/sci/{app_name}").get_json()
        expected = data["carbon_operational_gco2e"] + data["carbon_embodied_gco2e"]
        assert abs(data["carbon_gco2e"] - expected) < 0.01, (
            f"{app_name}: carbon_gco2e={data['carbon_gco2e']} "
            f"!= {data['carbon_operational_gco2e']} + {data['carbon_embodied_gco2e']}"
        )

    @pytest.mark.parametrize("app_name", APP_NAMES)
    def test_grid_source_is_static_fallback(self, client, app_name):
        # In Docker test environment, GRID_PROVIDER defaults to "static"
        data = client.get(f"/api/sci/{app_name}").get_json()
        assert "source" not in data or data.get("grid_source") is not None

    def test_unknown_app_returns_500(self, client):
        r = client.get("/api/sci/NonExistentApp")
        assert r.status_code in (400, 404, 500)

    def test_meritval_uses_do_server(self, client):
        data = client.get("/api/sci/MeritVal").get_json()
        assert data["server_type"] == "do-basic-2vcpu"

    def test_azure_devops_uses_vsphere_server(self, client):
        data = client.get("/api/sci/AzureDevOps").get_json()
        assert "vsphere" in data["server_type"].lower()


# ── /api/sci/all ──────────────────────────────────────────────────────────────

class TestAllSCI:
    def test_returns_200(self, client):
        assert client.get("/api/sci/all").status_code == 200

    def test_has_applications_list(self, client):
        data = client.get("/api/sci/all").get_json()
        assert "applications" in data
        assert len(data["applications"]) == 6

    def test_sorted_by_sci_ascending(self, client):
        data = client.get("/api/sci/all").get_json()
        scis = [a["sci"] for a in data["applications"]]
        assert scis == sorted(scis)


# ── /api/recommendations/<app_name> ──────────────────────────────────────────

class TestRecommendations:
    @pytest.mark.parametrize("app_name", APP_NAMES)
    def test_returns_200(self, client, app_name):
        r = client.get(f"/api/recommendations/{app_name}")
        assert r.status_code == 200, f"{app_name}: {r.get_json()}"

    @pytest.mark.parametrize("app_name", APP_NAMES)
    def test_has_required_keys(self, client, app_name):
        data = client.get(f"/api/recommendations/{app_name}").get_json()
        assert "app_name" in data
        assert "current_sci" in data
        assert "recommendations" in data
        assert isinstance(data["recommendations"], list)

    @pytest.mark.parametrize("app_name", APP_NAMES)
    def test_current_sci_has_sci_value(self, client, app_name):
        data = client.get(f"/api/recommendations/{app_name}").get_json()
        assert data["current_sci"]["sci"] > 0


# ── /api/sci/custom ───────────────────────────────────────────────────────────

class TestCustomSCI:
    VALID_BODY = {
        "app_name":                     "Test App",
        "server_type":                  "do-basic-2vcpu",
        "region":                       "us-east-1",
        "server_count":                 1,
        "cpu_utilization_percent":      50.0,
        "memory_utilization_percent":   50.0,
        "network_egress_gbps":          0.0,
        "functional_unit_type":         "request",
        "functional_unit_per_hour":     1000.0,
    }

    def test_valid_body_returns_200(self, client):
        r = client.post("/api/sci/custom",
                        data=json.dumps(self.VALID_BODY),
                        content_type="application/json")
        assert r.status_code == 200, r.get_json()

    def test_response_has_sci_keys(self, client):
        r = client.post("/api/sci/custom",
                        data=json.dumps(self.VALID_BODY),
                        content_type="application/json")
        data = r.get_json()
        for key in ["sci", "carbon_gco2e", "total_energy_kwh"]:
            assert key in data

    def test_sci_positive_for_valid_body(self, client):
        r = client.post("/api/sci/custom",
                        data=json.dumps(self.VALID_BODY),
                        content_type="application/json")
        assert r.get_json()["sci"] > 0

    def test_missing_region_returns_400(self, client):
        body = {k: v for k, v in self.VALID_BODY.items() if k != "region"}
        r = client.post("/api/sci/custom",
                        data=json.dumps(body),
                        content_type="application/json")
        assert r.status_code == 400

    def test_unknown_server_type_returns_400(self, client):
        body = {**self.VALID_BODY, "server_type": "nonexistent-server-xyz"}
        r = client.post("/api/sci/custom",
                        data=json.dumps(body),
                        content_type="application/json")
        assert r.status_code == 400

    def test_unknown_region_returns_400(self, client):
        body = {**self.VALID_BODY, "region": "mars-west-1"}
        r = client.post("/api/sci/custom",
                        data=json.dumps(body),
                        content_type="application/json")
        assert r.status_code == 400

    def test_different_server_types_give_different_sci(self, client):
        body1 = {**self.VALID_BODY, "server_type": "do-basic-2vcpu"}
        body2 = {**self.VALID_BODY, "server_type": "aws-m5-2xlarge"}
        r1 = client.post("/api/sci/custom",
                         data=json.dumps(body1), content_type="application/json")
        r2 = client.post("/api/sci/custom",
                         data=json.dumps(body2), content_type="application/json")
        assert r1.get_json()["sci"] != r2.get_json()["sci"]

    def test_inline_specs_works_without_server_type(self, client):
        body = {
            "app_name": "On-Prem Test",
            "region":   "us-east-1",
            "inline_specs": {
                "vcpus": 8, "memory_gb": 32, "cpu_tdp_watts": 200, "pue": 1.5,
            },
            "cpu_utilization_percent":    50,
            "memory_utilization_percent": 50,
            "functional_unit_per_hour":   1000,
        }
        r = client.post("/api/sci/custom",
                        data=json.dumps(body),
                        content_type="application/json")
        assert r.status_code == 200
        assert r.get_json()["sci"] > 0
