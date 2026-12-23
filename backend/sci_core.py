"""
Pure SCI pipeline — no I/O, no Flask, no cache.
Both the built-in app route and the custom SCI route call compute_sci_pipeline().
"""

# ── SCI constants (IF spec / CCF) ─────────────────────────────────────────────
TEADS_X              = [0, 10, 50, 100]
TEADS_Y              = [0.12, 0.32, 0.75, 1.02]
NET_COEFF_KWH_PER_GB   = 0.001        # CCF — kWh per GB transferred
MEM_COEFF_KWH_PER_GB_HR = 0.000392   # CCF — kWh per GB per hour


def _lerp(x: float, xs: list[float], ys: list[float]) -> float:
    x = max(xs[0], min(xs[-1], x))
    for i in range(len(xs) - 1):
        if xs[i] <= x <= xs[i + 1]:
            t = (x - xs[i]) / (xs[i + 1] - xs[i])
            return ys[i] + t * (ys[i + 1] - ys[i])
    return ys[-1]


def compute_sci_pipeline(
    avg_cpu:        float,  # 0–100 %
    avg_mem:        float,  # 0–100 %
    net_gbps:       float,  # gigabits per second outbound
    tdp:            float,  # CPU TDP in watts
    vcpus_alloc:    float,  # vCPUs allocated to this instance
    vcpus_total:    float,  # total vCPUs on the physical host
    mem_gb:         float,  # RAM in GB
    pue:            float,  # Power Usage Effectiveness
    intensity:      float,  # grid carbon intensity gCO₂/kWh
    server_count:   int,    # number of server instances
    duration_hours: float,  # measurement window in hours
    fu_count:       float,  # functional units in the window
    emb_total:      float,  # total embodied carbon gCO₂e for one server
    lifespan_s:     float,  # server lifespan in seconds
) -> dict:
    """
    Returns energy, carbon, and SCI for one measurement window.
    All carbon values are in gCO₂e; energy in kWh.
    Per-server values are scaled by server_count in the totals.
    """
    dur_s = duration_hours * 3600
    dur_h = duration_hours

    # 1. CPU energy (TEADS curve)
    cpu_factor = _lerp(avg_cpu, TEADS_X, TEADS_Y)
    cpu_energy = (cpu_factor * tdp * dur_s / 3_600_000.0) / max(vcpus_total / max(vcpus_alloc, 1), 1)

    # 2. Memory energy
    mem_energy = mem_gb * (avg_mem / 100.0) * MEM_COEFF_KWH_PER_GB_HR * dur_h

    # 3. Network energy (Gbps → GB: ÷ 8 × dur_s, then × kWh/GB coefficient)
    net_energy = (net_gbps / 8) * dur_s * NET_COEFF_KWH_PER_GB

    # 4. Total IT + PUE
    it_energy    = cpu_energy + mem_energy + net_energy
    total_energy = it_energy * pue

    # 5. Operational carbon
    carbon_op = total_energy * intensity

    # 6. Embodied carbon (time-allocated share)
    carbon_emb = emb_total * (dur_s / max(lifespan_s, 1))

    # 7. SCI — total system carbon (all servers) / functional units per GSF spec
    carbon = carbon_op + carbon_emb
    sci    = (carbon * server_count) / max(fu_count, 1)

    return {
        "sci":                      round(sci, 8),
        "carbon_gco2e":             round(carbon * server_count, 4),
        "carbon_operational_gco2e": round(carbon_op * server_count, 4),
        "carbon_embodied_gco2e":    round(carbon_emb * server_count, 4),
        "total_energy_kwh":         round(total_energy * server_count, 6),
        # single-server values used for cost/recommendation logic in callers
        "_carbon_per_server":       carbon,
        "_energy_per_server":       total_energy,
    }
