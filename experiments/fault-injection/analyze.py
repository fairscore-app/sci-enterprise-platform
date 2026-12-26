#!/usr/bin/env python3
"""
Cross-run analysis for fault injection experiments.

Reads all results/<run-id>/comparison.json files and produces:
  - comparison.png  — predicted vs actual loss for every run
  - summary table printed to stdout

Usage:
    python analyze.py                      # all runs in results/
    python analyze.py --runs run-001 run-004
"""

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick

RESULTS_DIR = Path(__file__).parent / "results"


def load_runs(run_ids: list[str] | None = None) -> list[dict]:
    runs = []
    dirs = sorted(RESULTS_DIR.iterdir()) if RESULTS_DIR.exists() else []
    for d in dirs:
        if not d.is_dir():
            continue
        if run_ids and d.name not in run_ids:
            continue
        comp_path = d / "comparison.json"
        defn_path = d / "definition.json"
        summ_path = d / "summary.json"
        if not (comp_path.exists() and defn_path.exists()):
            continue
        comp = json.loads(comp_path.read_text())
        defn = json.loads(defn_path.read_text())
        summ = json.loads(summ_path.read_text()) if summ_path.exists() else {}
        runs.append({
            "run_id":       d.name,
            "label":        defn.get("label", d.name),
            "N":            defn["parameters"]["server_count"],
            "t_detect_cfg": defn["parameters"]["t_detect_configured_sec"],
            "t_detect_act": summ.get("t_detect_actual_sec"),
            "actual":       comp["actual_loss"],
            "new_formula":  comp["new_formula_loss"],
            "old_formula":  comp["old_formula_loss"],
            "new_closer":   comp["new_formula_closer"],
        })
    return runs


def print_table(runs: list[dict]) -> None:
    print(f"\n{'Run':<10} {'Label':<38} {'Actual':>8} {'New':>8} {'Old':>8} {'Closer?':>8}")
    print("-" * 86)
    for r in runs:
        print(
            f"{r['run_id']:<10} {r['label'][:38]:<38} "
            f"{r['actual']*100:>7.2f}% {r['new_formula']*100:>7.2f}% "
            f"{r['old_formula']*100:>7.2f}% {'NEW ✓' if r['new_closer'] else 'OLD':>8}"
        )
    n_new_closer = sum(1 for r in runs if r["new_closer"])
    print(f"\nNew formula closer in {n_new_closer}/{len(runs)} runs.")


def plot(runs: list[dict], out_path: Path) -> None:
    labels    = [r["run_id"] for r in runs]
    actual    = [r["actual"]    * 100 for r in runs]
    new_pred  = [r["new_formula"] * 100 for r in runs]
    old_pred  = [r["old_formula"] * 100 for r in runs]

    x     = range(len(runs))
    width = 0.25
    fig, ax = plt.subplots(figsize=(max(8, len(runs) * 1.4), 5))

    bars_actual = ax.bar([i - width for i in x], actual,   width, label="Actual measured",   color="#52b788")
    bars_new    = ax.bar([i          for i in x], new_pred, width, label="New formula (CA-CRI)", color="#2d6a4f")
    bars_old    = ax.bar([i + width  for i in x], old_pred, width, label="Old formula",          color="#d62828", alpha=0.7)

    ax.set_xlabel("Experiment run")
    ax.set_ylabel("Request loss (%)")
    ax.set_title("CA-CRI Formula Validation: Predicted vs Actual Request Loss\n"
                 "(k3d fault injection, D=0 full-failover scenario)")
    ax.set_xticks(list(x))
    ax.set_xticklabels(labels, rotation=15, ha="right")
    ax.yaxis.set_major_formatter(mtick.PercentFormatter())
    ax.legend()
    ax.grid(axis="y", alpha=0.3)

    # Annotate each bar with its value
    for bar in [*bars_actual, *bars_new, *bars_old]:
        h = bar.get_height()
        if h > 0:
            ax.text(bar.get_x() + bar.get_width() / 2, h + 0.05,
                    f"{h:.1f}%", ha="center", va="bottom", fontsize=7)

    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    print(f"\nPlot saved to {out_path}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", nargs="+", help="Specific run IDs to include")
    args = parser.parse_args()

    runs = load_runs(args.runs)
    if not runs:
        print("No completed runs found in results/. Run run_experiment.py first.")
        return

    print_table(runs)
    out = RESULTS_DIR.parent / "comparison.png"
    plot(runs, out)


if __name__ == "__main__":
    main()
