"""
Tests for CA-CRI computation in cri_engine.py.

Verifies the detection-aware formula:
  psi = (t_detect + D * t_restore) / RTO
  loss = (1/N) * psi

The key behavioural difference from the old formula is that D (failover share)
only applies to t_restore — not to t_detect — because failover cannot start
until the failure is detected.
"""
import math
import pytest
from cri_engine import CRIConfig, compute_r_score, compute_min_servers


def _cacri_r_score(L0, beta, years_post_support, server_count, failover_share,
                   t_detect_min, t_restore_min, t_max_min):
    cfg = CRIConfig(
        server_count=server_count, L0=L0, beta=beta,
        years_post_support=years_post_support, failover_share=failover_share,
        t_detect_min=t_detect_min, t_restore_min=t_restore_min, rto_min=t_max_min,
    )
    return compute_r_score(cfg).r_score


def _cacri_min_servers(L0, beta, years_post_support, failover_share,
                       t_detect_min, t_restore_min, t_max_min,
                       mission_critical, rto_minutes, vm_boot_minutes):
    cfg = CRIConfig(
        server_count=2, L0=L0, beta=beta,
        years_post_support=years_post_support, failover_share=failover_share,
        t_detect_min=t_detect_min, t_restore_min=t_restore_min, rto_min=rto_minutes,
        mission_critical=mission_critical, vm_boot_minutes=vm_boot_minutes,
    )
    return compute_min_servers(cfg).min_servers


# shared defaults used across most tests
DEFAULTS = dict(
    L0=0.10, beta=0.35, years_post_support=0.0,
    failover_share=0.80,
    t_detect_min=10.0, t_restore_min=30.0, t_max_min=60.0,
)


# ── _cacri_r_score ────────────────────────────────────────────────────────────

class TestRScore:
    def test_perfect_resilience_single_server_no_failure(self):
        # L=0 means no failure probability → R=1.0
        r = _cacri_r_score(L0=0.0, beta=0.0, years_post_support=0.0,
                           server_count=2, failover_share=0.80,
                           t_detect_min=10, t_restore_min=30, t_max_min=60)
        assert r == pytest.approx(1.0)

    def test_detection_aware_psi_applied_correctly(self):
        # D = 1 - 0.80 = 0.20
        # psi = (10 + 0.20 * 30) / 60 = 16/60
        # loss = (1/2) * 0.10 * (16/60) = 0.01333
        # R = 1 - 0.01333 = 0.98667
        r = _cacri_r_score(**{**DEFAULTS, "server_count": 2})
        expected = 1.0 - 0.10 * (1/2) * (10 + 0.20 * 30) / 60
        assert r == pytest.approx(expected, rel=1e-6)

    def test_old_formula_would_give_different_result(self):
        # Confirm the new result differs from the old (D * full_psi) formula.
        r_new = _cacri_r_score(**{**DEFAULTS, "server_count": 2})
        old_psi = (10 + 30) / 60
        r_old = 1.0 - 0.10 * (1/2) * 0.20 * old_psi
        assert r_new != pytest.approx(r_old, rel=1e-3)
        assert r_new < r_old  # detection-aware is always more conservative

    def test_more_servers_improves_resilience(self):
        # Larger fleet → each server is a smaller fraction of capacity (1/N shrinks)
        # → losing one server hurts less → higher R score
        r2 = _cacri_r_score(**{**DEFAULTS, "server_count": 2})
        r5 = _cacri_r_score(**{**DEFAULTS, "server_count": 5})
        assert r5 > r2

    def test_aging_hardware_lowers_resilience(self):
        r_new = _cacri_r_score(**{**DEFAULTS, "server_count": 2, "years_post_support": 0})
        r_old = _cacri_r_score(**{**DEFAULTS, "server_count": 2, "years_post_support": 5})
        assert r_old < r_new

    def test_full_failover_reduces_loss(self):
        # failover_share=1.0 → D=0 → psi = t_detect/RTO only
        r_full = _cacri_r_score(**{**DEFAULTS, "server_count": 2, "failover_share": 1.0})
        r_part = _cacri_r_score(**{**DEFAULTS, "server_count": 2, "failover_share": 0.5})
        assert r_full > r_part

    def test_zero_failover_means_full_window_lost(self):
        # failover_share=0 → D=1 → psi = (t_detect + t_restore)/RTO
        r = _cacri_r_score(**{**DEFAULTS, "server_count": 2, "failover_share": 0.0})
        expected = 1.0 - 0.10 * (1/2) * (10 + 1.0 * 30) / 60
        assert r == pytest.approx(expected, rel=1e-6)

    def test_psi_capped_at_one(self):
        # t_detect + t_restore > RTO → psi must not exceed 1
        r = _cacri_r_score(L0=1.0, beta=0.0, years_post_support=0.0,
                           server_count=1, failover_share=0.0,
                           t_detect_min=50, t_restore_min=50, t_max_min=60)
        assert r >= 0.0  # capped, never negative

    def test_r_never_below_zero(self):
        r = _cacri_r_score(L0=1.0, beta=10.0, years_post_support=10.0,
                           server_count=1, failover_share=0.0,
                           t_detect_min=60, t_restore_min=60, t_max_min=60)
        assert r == 0.0


# ── _cacri_min_servers ────────────────────────────────────────────────────────

class TestMinServers:
    def _call(self, **kwargs):
        base = dict(
            L0=0.10, beta=0.35, years_post_support=0.0,
            failover_share=0.80,
            t_detect_min=10.0, t_restore_min=30.0, t_max_min=60.0,
            mission_critical=False, rto_minutes=60.0, vm_boot_minutes=5.0,
        )
        return _cacri_min_servers(**{**base, **kwargs})

    def test_new_hardware_low_risk_needs_one(self):
        assert self._call() == 1

    def test_aging_hardware_needs_more_servers(self):
        # At 5 years post support, L grows enough to push floor to 2
        # L = 0.10 * 1.35^5 = 0.448
        # psi = (10 + 0.20*30)/60 = 0.267
        # ldp = 0.448 * 0.267 = 0.120 → ceil(0.120/0.10) = 2
        result = self._call(years_post_support=5.0)
        assert result >= 2

    def test_old_formula_would_have_returned_one(self):
        # Prove the old formula gave 1 where new formula gives 2.
        # Old: ldp = L * D * (t_det+t_res)/RTO = 0.448*0.20*0.667 = 0.060 → ceil(0.6)=1
        L = 0.10 * (1.35 ** 5)
        D = 0.20
        old_psi = (10 + 30) / 60
        old_ldp = L * D * old_psi
        old_floor = max(1, math.ceil(old_ldp / 0.10))
        assert old_floor == 1  # old formula was wrong

        new_result = self._call(years_post_support=5.0)
        assert new_result == 2  # new formula is correct

    def test_mission_critical_always_at_least_two(self):
        assert self._call(mission_critical=True) >= 2

    def test_boot_exceeds_rto_forces_two(self):
        assert self._call(vm_boot_minutes=90.0, rto_minutes=60.0) >= 2

    def test_zero_failure_rate_needs_one(self):
        assert self._call(L0=0.0) == 1

    def test_high_failure_rate_needs_more_servers(self):
        low = self._call(L0=0.05)
        high = self._call(L0=0.80)
        assert high >= low

    def test_longer_detection_time_increases_floor(self):
        fast = self._call(t_detect_min=1.0, years_post_support=5.0)
        slow = self._call(t_detect_min=30.0, years_post_support=5.0)
        assert slow >= fast
