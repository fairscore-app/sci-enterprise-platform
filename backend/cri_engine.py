"""
cri_engine.py — Carbon-Aware Carbon Resilience Index (CA-CRI) computation.

Pure functions and typed data classes; no I/O, no Flask, no app state.
Used by app.py for recommendations and by experiment scripts for validation.

Detection-aware formula:
    R = 1 − L × (1/N) × psi
    psi = (t_detect + D × t_restore) / RTO
    D   = 1 − failover_share

During t_detect, failover has not started — the full (1/N) capacity is lost.
D only applies to t_restore, after the failure is known and traffic rerouted.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class CRIConfig:
    """
    All inputs to the CA-CRI formula. All times in minutes.

    Fields marked 'measured' are directly observable; others are assumptions
    that should be grounded in historical data or vendor SLAs.
    """
    server_count: int
    L0: float = 0.10               # base annual failure probability (assumed)
    beta: float = 0.35             # aging rate per year post end-of-support (assumed)
    years_post_support: float = 0.0
    failover_share: float = 0.80   # fraction of failed node traffic survivors absorb (assumed)
    t_detect_min: float = 10.0     # time to detect failure — measured or health-check interval
    t_restore_min: float = 30.0    # time to restore capacity after detection — measured or SLA
    rto_min: float = 60.0          # recovery time objective
    mission_critical: bool = False
    vm_boot_minutes: float = 5.0
    measured: bool = False         # True when t_detect/t_restore come from measurement, not assumption

    @classmethod
    def from_dict(cls, d: dict, server_count: int | None = None) -> "CRIConfig":
        """
        Parse from a ca_cri section of an app config JSON.
        Accepts both 'rto_minutes' and legacy 't_max_min' for the RTO field.
        """
        return cls(
            server_count=int(server_count if server_count is not None else d.get("server_count", 1)),
            L0=float(d.get("L0", 0.10)),
            beta=float(d.get("beta", 0.35)),
            years_post_support=float(d.get("years_post_support", 0.0)),
            failover_share=float(d.get("failover_share", 0.80)),
            t_detect_min=float(d.get("t_detect_min", 10.0)),
            t_restore_min=float(d.get("t_restore_min", 30.0)),
            rto_min=float(d.get("rto_minutes", d.get("t_max_min", 60.0))),
            mission_critical=bool(d.get("mission_critical", False)),
            vm_boot_minutes=float(d.get("vm_boot_minutes", 5.0)),
            measured=bool(d.get("measured", False)),
        )


@dataclass
class CRIResult:
    """Output of compute_r_score — all intermediate terms exposed for transparency."""
    r_score: float          # resilience score 0–1; higher is better
    predicted_loss: float   # capacity loss fraction L × (1/N) × psi
    L: float                # effective failure probability after aging
    D: float                # 1 − failover_share: fraction of traffic NOT absorbed by survivors
    psi: float              # detection-aware time fraction
    impact: float           # 1/N: capacity share of one node


@dataclass
class MinServersResult:
    """Output of compute_min_servers."""
    min_servers: int
    formula_floor: int           # ceil(L × psi / (1 − threshold))
    mission_critical_floor: bool # True if MC or boot > RTO forced the floor up
    boot_exceeds_rto: bool


@dataclass
class LossComparison:
    """
    Both formula predictions for a given set of (possibly measured) parameters.
    Used by fault-injection experiment scripts to compare old vs new formula
    against actual measured request loss.
    """
    detection_aware_loss: float  # new formula: (1/N) × (t_detect + D × t_restore) / RTO
    old_formula_loss: float      # old formula: (1/N) × D × (t_detect + t_restore) / RTO
    D: float
    t_detect_min: float
    t_restore_min: float
    N: int
    rto_min: float


# ── private helpers ───────────────────────────────────────────────────────────

def _aging(L0: float, beta: float, years: float) -> float:
    return min(1.0, L0 * ((1 + beta) ** years))


def _psi(t_detect: float, D: float, t_restore: float, rto: float) -> float:
    return min(1.0, (t_detect + D * t_restore) / max(rto, 1))


# ── public API ────────────────────────────────────────────────────────────────

def compute_r_score(config: CRIConfig) -> CRIResult:
    """Compute CA-CRI resilience score for a single node failure event."""
    L      = _aging(config.L0, config.beta, config.years_post_support)
    impact = 1.0 / max(config.server_count, 1)
    D      = 1.0 - config.failover_share
    psi    = _psi(config.t_detect_min, D, config.t_restore_min, config.rto_min)
    loss   = L * impact * psi
    return CRIResult(
        r_score=max(0.0, 1.0 - loss),
        predicted_loss=loss,
        L=L, D=D, psi=psi, impact=impact,
    )


def compute_min_servers(config: CRIConfig, threshold: float = 0.90) -> MinServersResult:
    """
    Minimum server count so that R >= threshold.
    Solves: N >= L × psi / (1 − threshold)
    """
    L             = _aging(config.L0, config.beta, config.years_post_support)
    D             = 1.0 - config.failover_share
    psi           = _psi(config.t_detect_min, D, config.t_restore_min, config.rto_min)
    formula_floor = max(1, math.ceil((L * psi) / (1 - threshold)))
    mc_floor      = config.mission_critical or config.vm_boot_minutes >= config.rto_min
    return MinServersResult(
        min_servers=max(formula_floor, 2) if mc_floor else formula_floor,
        formula_floor=formula_floor,
        mission_critical_floor=mc_floor,
        boot_exceeds_rto=config.vm_boot_minutes >= config.rto_min,
    )


def compute_loss_comparison(
    config: CRIConfig,
    t_detect_actual_min: float | None = None,
    t_restore_actual_min: float | None = None,
    failover_share_actual: float | None = None,
) -> LossComparison:
    """
    Compute both old and new formula predictions using actual measured values
    where available, falling back to config assumptions otherwise.

    Used by fault-injection experiment scripts to produce the
    predicted vs actual comparison.
    """
    t_det = t_detect_actual_min  if t_detect_actual_min  is not None else config.t_detect_min
    t_res = t_restore_actual_min if t_restore_actual_min is not None else config.t_restore_min
    D     = 1.0 - (failover_share_actual if failover_share_actual is not None else config.failover_share)
    N     = config.server_count
    rto   = config.rto_min

    new_loss = min(1.0, (1 / N) * (t_det + D * t_res) / rto)
    old_loss = min(1.0, (1 / N) * D * (t_det + t_res) / rto)

    return LossComparison(
        detection_aware_loss=round(new_loss, 6),
        old_formula_loss=round(old_loss, 6),
        D=round(D, 4),
        t_detect_min=t_det,
        t_restore_min=t_res,
        N=N,
        rto_min=rto,
    )
