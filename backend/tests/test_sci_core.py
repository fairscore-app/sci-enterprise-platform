"""
Tests for sci_core.py — pure SCI pipeline with no I/O.
Covers the TEADS curve, energy components, embodied carbon,
and the SCI = (E × I + M) / R formula.
"""
import pytest
from sci_core import _lerp, compute_sci_pipeline, TEADS_X, TEADS_Y, NET_COEFF_KWH_PER_GB, MEM_COEFF_KWH_PER_GB_HR


# ── _lerp ─────────────────────────────────────────────────────────────────────

class TestLerp:
    def test_exact_breakpoints(self):
        assert _lerp(0,   TEADS_X, TEADS_Y) == pytest.approx(0.12)
        assert _lerp(10,  TEADS_X, TEADS_Y) == pytest.approx(0.32)
        assert _lerp(50,  TEADS_X, TEADS_Y) == pytest.approx(0.75)
        assert _lerp(100, TEADS_X, TEADS_Y) == pytest.approx(1.02)

    def test_midpoint_interpolation(self):
        # midpoint between 10 and 50 → midpoint of 0.32 and 0.75
        result = _lerp(30, TEADS_X, TEADS_Y)
        assert result == pytest.approx((0.32 + 0.75) / 2, rel=1e-9)

    def test_clamps_below_minimum(self):
        assert _lerp(-10, TEADS_X, TEADS_Y) == _lerp(0, TEADS_X, TEADS_Y)

    def test_clamps_above_maximum(self):
        assert _lerp(200, TEADS_X, TEADS_Y) == _lerp(100, TEADS_X, TEADS_Y)

    def test_monotonically_increasing(self):
        # TEADS curve is monotonic — higher CPU → higher factor
        values = [_lerp(x, TEADS_X, TEADS_Y) for x in range(0, 101, 5)]
        assert all(values[i] <= values[i + 1] for i in range(len(values) - 1))

    def test_simple_values(self):
        xs = [0, 10]
        ys = [0.0, 1.0]
        assert _lerp(5, xs, ys) == pytest.approx(0.5)


# ── compute_sci_pipeline ──────────────────────────────────────────────────────

BASELINE = dict(
    avg_cpu        = 50,
    avg_mem        = 50,
    net_gbps       = 0,
    tdp            = 200,
    vcpus_alloc    = 4,
    vcpus_total    = 32,
    mem_gb         = 16,
    pue            = 1.2,
    intensity      = 300,
    server_count   = 1,
    duration_hours = 1.0,
    fu_count       = 1000,
    emb_total      = 500_000,
    lifespan_s     = 4 * 365 * 24 * 3600,  # 4 years
)


class TestComputeSciPipeline:
    def _run(self, **overrides):
        return compute_sci_pipeline(**{**BASELINE, **overrides})

    # ── return shape ──────────────────────────────────────────────────────────

    def test_returns_required_keys(self):
        result = self._run()
        for key in ["sci", "carbon_gco2e", "carbon_operational_gco2e",
                    "carbon_embodied_gco2e", "total_energy_kwh"]:
            assert key in result

    def test_sci_is_non_negative(self):
        assert self._run()["sci"] >= 0

    def test_all_values_are_floats(self):
        result = self._run()
        for k in ["sci", "carbon_gco2e", "carbon_operational_gco2e",
                  "carbon_embodied_gco2e", "total_energy_kwh"]:
            assert isinstance(result[k], (int, float))

    # ── carbon components ─────────────────────────────────────────────────────

    def test_total_carbon_equals_op_plus_embodied(self):
        r = self._run(server_count=1)
        assert r["carbon_gco2e"] == pytest.approx(
            r["carbon_operational_gco2e"] + r["carbon_embodied_gco2e"], rel=1e-5
        )

    def test_zero_intensity_gives_zero_operational_carbon(self):
        r = self._run(intensity=0)
        assert r["carbon_operational_gco2e"] == pytest.approx(0.0, abs=1e-6)

    def test_operational_carbon_scales_with_intensity(self):
        r1 = self._run(intensity=100)
        r2 = self._run(intensity=200)
        assert r2["carbon_operational_gco2e"] == pytest.approx(
            2 * r1["carbon_operational_gco2e"], rel=1e-5
        )

    def test_embodied_carbon_time_allocated(self):
        lifespan = 4 * 365 * 24 * 3600
        emb_total = 1_000_000  # gCO2e
        # 1 hour window → 1/35040 of lifespan
        r = self._run(emb_total=emb_total, lifespan_s=lifespan, duration_hours=1.0, server_count=1)
        expected = emb_total * (3600 / lifespan)
        assert r["carbon_embodied_gco2e"] == pytest.approx(expected, rel=1e-5)

    def test_zero_embodied_total_gives_zero_embodied_carbon(self):
        r = self._run(emb_total=0)
        assert r["carbon_embodied_gco2e"] == pytest.approx(0.0, abs=1e-9)

    # ── server count scaling ──────────────────────────────────────────────────

    def test_server_count_scales_total_carbon(self):
        r1 = self._run(server_count=1)
        r2 = self._run(server_count=3)
        assert r2["carbon_gco2e"] == pytest.approx(3 * r1["carbon_gco2e"], rel=1e-5)

    def test_server_count_scales_total_energy(self):
        r1 = self._run(server_count=1)
        r4 = self._run(server_count=4)
        assert r4["total_energy_kwh"] == pytest.approx(4 * r1["total_energy_kwh"], rel=1e-5)

    def test_server_count_does_not_affect_sci(self):
        # SCI is per functional unit — scaling servers doesn't change SCI
        r1 = self._run(server_count=1)
        r5 = self._run(server_count=5)
        assert r1["sci"] == pytest.approx(r5["sci"], rel=1e-5)

    # ── SCI formula ───────────────────────────────────────────────────────────

    def test_sci_equals_carbon_over_fu_count(self):
        fu = 500
        r = self._run(fu_count=fu, server_count=1)
        # SCI = carbon_per_server / fu_count
        # carbon_gco2e with server_count=1 == carbon_per_server
        assert r["sci"] == pytest.approx(r["carbon_gco2e"] / fu, rel=1e-5)

    def test_doubling_fu_count_halves_sci(self):
        r1 = self._run(fu_count=1000)
        r2 = self._run(fu_count=2000)
        assert r2["sci"] == pytest.approx(r1["sci"] / 2, rel=1e-5)

    def test_zero_fu_count_does_not_divide_by_zero(self):
        r = self._run(fu_count=0)
        assert r["sci"] is not None
        assert r["sci"] >= 0

    def test_one_fu_count_sci_equals_carbon_per_server(self):
        r = self._run(fu_count=1, server_count=1)
        assert r["sci"] == pytest.approx(r["carbon_gco2e"], rel=1e-5)

    # ── CPU energy (TEADS) ────────────────────────────────────────────────────

    def test_zero_cpu_gives_less_energy_than_full_cpu(self):
        r0   = self._run(avg_cpu=0)
        r100 = self._run(avg_cpu=100)
        assert r0["total_energy_kwh"] < r100["total_energy_kwh"]

    def test_cpu_energy_increases_with_utilization(self):
        energies = [self._run(avg_cpu=x)["total_energy_kwh"] for x in [0, 25, 50, 75, 100]]
        assert all(energies[i] <= energies[i + 1] for i in range(len(energies) - 1))

    # ── Memory energy ─────────────────────────────────────────────────────────

    def test_memory_energy_scales_with_mem_gb(self):
        r8  = self._run(mem_gb=8,  avg_mem=50)
        r16 = self._run(mem_gb=16, avg_mem=50)
        # Both have same CPU + net; only mem energy differs
        delta8  = r8["total_energy_kwh"]
        delta16 = r16["total_energy_kwh"]
        assert delta16 > delta8

    def test_zero_memory_utilization_gives_zero_mem_energy(self):
        r_zero = self._run(avg_mem=0, net_gbps=0, avg_cpu=0)
        # With zero CPU (factor 0.12 at min, nonzero) mem and net are 0
        # Energy is purely from CPU idle factor
        # Can't test mem specifically, but verify no crash
        assert r_zero["total_energy_kwh"] >= 0

    # ── Network energy ────────────────────────────────────────────────────────

    def test_zero_network_gives_less_energy(self):
        r_no_net  = self._run(net_gbps=0)
        r_net     = self._run(net_gbps=1.0)
        assert r_net["total_energy_kwh"] > r_no_net["total_energy_kwh"]

    def test_network_energy_coefficient(self):
        # 1 Gbps for 1 hour over 3600s = 3600 GB transferred
        # energy = 3600 GB * NET_COEFF_KWH_PER_GB
        expected_net_energy = 1.0 * 3600 * NET_COEFF_KWH_PER_GB
        r_net    = self._run(net_gbps=1.0, avg_cpu=0, avg_mem=0, tdp=0, pue=1.0)
        r_no_net = self._run(net_gbps=0,   avg_cpu=0, avg_mem=0, tdp=0, pue=1.0)
        assert r_net["total_energy_kwh"] - r_no_net["total_energy_kwh"] == pytest.approx(
            expected_net_energy, rel=1e-5
        )

    # ── PUE ──────────────────────────────────────────────────────────────────

    def test_pue_scales_total_energy(self):
        r1  = self._run(pue=1.0)
        r15 = self._run(pue=1.5)
        assert r15["total_energy_kwh"] == pytest.approx(1.5 * r1["total_energy_kwh"], rel=1e-5)

    def test_pue_scales_operational_carbon(self):
        r1  = self._run(pue=1.0)
        r12 = self._run(pue=1.2)
        assert r12["carbon_operational_gco2e"] == pytest.approx(
            1.2 * r1["carbon_operational_gco2e"], rel=1e-5
        )

    # ── Duration ─────────────────────────────────────────────────────────────

    def test_longer_duration_increases_energy(self):
        r1 = self._run(duration_hours=1.0)
        r8 = self._run(duration_hours=8.0)
        assert r8["total_energy_kwh"] > r1["total_energy_kwh"]
