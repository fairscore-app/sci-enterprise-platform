#!/usr/bin/env python3
"""
CA-CRI Capacity Experiment — Analysis & Chart.

Reads results/<run-id>/steps.json and produces:
  - chart.png   — success rate + p95 latency vs server count
  - prints summary with carbon saving estimate

Usage:
    python analyze_ltr.py                        # latest run in results/
    python analyze_ltr.py --run run-20241227-120000
    python analyze_ltr.py --embodied-kg 1000 --power-w 300 --grid-g 400
"""

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick

RESULTS_DIR = Path(__file__).parent / "results"

# Carbon defaults — override with CLI flags for real server specs
DEFAULT_EMBODIED_KG   = 1000   # kgCO₂e embodied per server over lifetime
DEFAULT_LIFETIME_YRS  = 5      # server lifetime in years
DEFAULT_POWER_W       = 300    # watts per server
DEFAULT_GRID_G_KWH    = 400    # gCO₂/kWh grid intensity


def load_run(run_id: str | None) -> tuple[dict, list, dict]:
    if run_id:
        run_dir = RESULTS_DIR / run_id
    else:
        dirs = sorted(
            (d for d in RESULTS_DIR.iterdir() if d.is_dir()),
            key=lambda d: d.stat().st_mtime,
        )
        if not dirs:
            raise FileNotFoundError(f"No runs found in {RESULTS_DIR}")
        run_dir = dirs[-1]

    defn    = json.loads((run_dir / "definition.json").read_text())
    steps   = json.loads((run_dir / "steps.json").read_text())
    summary = json.loads((run_dir / "summary.json").read_text())
    print(f"Loaded run: {run_dir.name}")
    return defn, steps, summary, run_dir


def carbon_saving(decommission: int, embodied_kg: float, lifetime_yrs: float,
                  power_w: float, grid_g_kwh: float) -> dict:
    annual_embodied    = embodied_kg / lifetime_yrs
    annual_operational = power_w * 8_760 * grid_g_kwh / 1_000_000  # kg CO₂/year
    annual_per_server  = annual_embodied + annual_operational
    total_annual       = annual_per_server * decommission
    return {
        "annual_embodied_per_server_kg":    round(annual_embodied, 1),
        "annual_operational_per_server_kg": round(annual_operational, 1),
        "annual_per_server_kg":             round(annual_per_server, 1),
        "decommission_count":               decommission,
        "total_annual_saving_kg":           round(total_annual, 1),
    }


def plot(steps: list, summary: dict, out_path: Path) -> None:
    # steps are ordered high-to-low server count
    servers      = [s["servers"]      for s in steps]
    success_pct  = [s["success_rate"] * 100 for s in steps]
    p95          = [s["p95_ms"]       for s in steps]

    min_safe = summary["min_safe_servers"]
    initial  = summary["initial_servers"]
    decom    = summary["decommission_count"]

    fig, ax1 = plt.subplots(figsize=(max(7, len(steps) * 1.3), 5))

    color_success = "#2d6a4f"
    color_latency = "#e07b39"

    ax1.plot(servers, success_pct, marker="o", color=color_success,
             linewidth=2, label="Success rate (%)", zorder=3)
    ax1.set_xlabel("Number of servers")
    ax1.set_ylabel("Request success rate (%)", color=color_success)
    ax1.tick_params(axis="y", labelcolor=color_success)
    ax1.set_ylim(max(0, min(success_pct) - 5), 102)
    ax1.yaxis.set_major_formatter(mtick.PercentFormatter())
    ax1.set_xticks(servers)
    ax1.invert_xaxis()

    # Shade the capacity-exceeded zone (servers below min_safe)
    ax1.axvspan(0.5, min_safe - 0.5, alpha=0.07, color="#d62828",
                label="Capacity exceeded")

    # Mark the minimum safe line
    ax1.axvline(min_safe, color="#d62828", linestyle="--", linewidth=1.2,
                label=f"Minimum safe = {min_safe} servers")

    # p95 latency on right axis
    ax2 = ax1.twinx()
    ax2.plot(servers, p95, marker="s", color=color_latency, linewidth=1.5,
             linestyle="--", label="p95 latency (ms)", zorder=2)
    ax2.set_ylabel("p95 latency (ms)", color=color_latency)
    ax2.tick_params(axis="y", labelcolor=color_latency)

    # Annotation box
    if decom > 0:
        ax1.annotate(
            f"Decommission {decom} server(s)\n"
            f"{initial} → {min_safe} servers",
            xy=(min_safe, 100), xytext=(min_safe + 0.4, 85),
            fontsize=9, color="#0f3460",
            arrowprops=dict(arrowstyle="->", color="#0f3460"),
            bbox=dict(boxstyle="round,pad=0.3", fc="#e8f4f8", ec="#0f3460"),
        )

    # Combined legend
    lines1, labels1 = ax1.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax1.legend(lines1 + lines2, labels1 + labels2, loc="lower left",
               fontsize=8)

    ax1.set_title(
        f"CA-CRI Capacity Validation: Minimum Safe Server Count\n"
        f"({initial} servers, {summary['rate_rps']} req/s)"
    )
    ax1.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    print(f"Chart saved: {out_path}")


def print_summary(summary: dict, carbon: dict, defn: dict) -> None:
    sim = defn.get("simulation", {})
    print("\n── CA-CRI Capacity Result ──────────────────────────────")
    print(f"  Initial servers      : {summary['initial_servers']}")
    print(f"  Minimum safe servers : {summary['min_safe_servers']}")
    print(f"  Can decommission     : {summary['decommission_count']} server(s)")
    print(f"  Request rate         : {summary['rate_rps']} req/s")
    print(f"  Success threshold    : {summary['success_threshold']*100:.0f}%")
    print(f"  WORK_MS / WORKERS    : {sim.get('derived_work_ms')} ms / "
          f"{sim.get('workers_per_pod')} per pod")
    print()
    print("── Estimated Carbon Saving (per year) ──────────────────")
    print(f"  Servers removed      : {carbon['decommission_count']}")
    print(f"  Embodied saving      : "
          f"{carbon['annual_embodied_per_server_kg']} kg CO₂e × "
          f"{carbon['decommission_count']} = "
          f"{carbon['annual_embodied_per_server_kg'] * carbon['decommission_count']:.1f} kg CO₂e")
    print(f"  Operational saving   : "
          f"{carbon['annual_operational_per_server_kg']} kg CO₂e × "
          f"{carbon['decommission_count']} = "
          f"{carbon['annual_operational_per_server_kg'] * carbon['decommission_count']:.1f} kg CO₂e")
    print(f"  TOTAL annual saving  : {carbon['total_annual_saving_kg']:.1f} kg CO₂e")
    print("────────────────────────────────────────────────────────")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run",         default=None, help="Run ID (default: latest)")
    ap.add_argument("--embodied-kg", type=float, default=DEFAULT_EMBODIED_KG,
                    help=f"Embodied CO₂e per server over lifetime kg (default {DEFAULT_EMBODIED_KG})")
    ap.add_argument("--lifetime-yrs", type=float, default=DEFAULT_LIFETIME_YRS,
                    help=f"Server lifetime years (default {DEFAULT_LIFETIME_YRS})")
    ap.add_argument("--power-w",     type=float, default=DEFAULT_POWER_W,
                    help=f"Server power watts (default {DEFAULT_POWER_W})")
    ap.add_argument("--grid-g",      type=float, default=DEFAULT_GRID_G_KWH,
                    help=f"Grid intensity gCO₂/kWh (default {DEFAULT_GRID_G_KWH})")
    args = ap.parse_args()

    defn, steps, summary, run_dir = load_run(args.run)

    carbon = carbon_saving(
        decommission  = summary["decommission_count"],
        embodied_kg   = args.embodied_kg,
        lifetime_yrs  = args.lifetime_yrs,
        power_w       = args.power_w,
        grid_g_kwh    = args.grid_g,
    )

    print_summary(summary, carbon, defn)

    chart_path = run_dir / "chart_ltr.png"
    plot(steps, summary, chart_path)


if __name__ == "__main__":
    main()
