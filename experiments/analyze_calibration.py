#!/usr/bin/env python3
"""
analyze_calibration.py - compare measured CPU power with the platform's model.

    python3 analyze_calibration.py results/cal-001 --tdp 45

Reads calibration_summary.csv and meta.json from a calibrate.py run, predicts
CPU power with the same TEADS curve that backend/sci_core.py uses
(power = curve(utilisation) x TDP), and writes calibration_table.csv and
calibration.png. Needs numpy and matplotlib (pip install numpy matplotlib).
"""
import argparse
import csv
import importlib.util
import json
import os
import statistics
import sys
from collections import defaultdict

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))


def load_sci_core(path):
    spec = importlib.util.spec_from_file_location("sci_core", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("resultdir")
    ap.add_argument("--tdp", type=float, default=45.0,
                    help="CPU TDP in watts as given to the platform (Ryzen 7 8745H default cTDP: 45 W; check your firmware setting)")
    ap.add_argument("--sci-core", default=os.path.join(HERE, "..", "backend", "sci_core.py"))
    args = ap.parse_args()

    if not os.path.exists(args.sci_core):
        sys.exit(f"sci_core.py not found at {args.sci_core}. Pass --sci-core PATH.")
    sci = load_sci_core(args.sci_core)

    meta_path = os.path.join(args.resultdir, "meta.json")
    meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {}
    if meta.get("mock"):
        print("WARNING: these results are MOCK data. Do not publish.\n")

    by_level = defaultdict(list)
    with open(os.path.join(args.resultdir, "calibration_summary.csv")) as f:
        for r in csv.DictReader(f):
            by_level[int(r["level"])].append({k: float(v) for k, v in r.items()})

    rows = []
    for level in sorted(by_level):
        runs = by_level[level]
        pkg = [r["pkg_w"] for r in runs]
        core = [r["core_w"] for r in runs]
        util = statistics.fmean(r["util_pct"] for r in runs)
        pred = sci._lerp(util, sci.TEADS_X, sci.TEADS_Y) * args.tdp
        m = statistics.fmean(pkg)
        sd = statistics.stdev(pkg) if len(pkg) > 1 else 0.0
        rows.append({
            "level": level, "util_pct": round(util, 1), "runs": len(runs),
            "pkg_w": round(m, 2), "pkg_sd": round(sd, 2),
            "core_w": round(statistics.fmean(core), 2),
            "model_w": round(pred, 2),
            "error_w": round(pred - m, 2),
            "error_pct": round(100 * (pred - m) / m, 1) if m else float("nan"),
        })

    out_csv = os.path.join(args.resultdir, "calibration_table.csv")
    with open(out_csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    hdr = f"{'level':>5} {'util%':>6} {'runs':>4} {'pkg W':>7} {'+-sd':>6} {'core W':>7} {'model W':>8} {'err W':>7} {'err %':>7}"
    print(f"TDP used for the model: {args.tdp} W\n")
    print(hdr)
    for r in rows:
        print(f"{r['level']:>5} {r['util_pct']:>6} {r['runs']:>4} {r['pkg_w']:>7} {r['pkg_sd']:>6} "
              f"{r['core_w']:>7} {r['model_w']:>8} {r['error_w']:>7} {r['error_pct']:>7}")

    pred = np.array([r["model_w"] for r in rows])
    meas = np.array([r["pkg_w"] for r in rows])
    if len(rows) >= 3:
        slope, icpt = np.polyfit(pred, meas, 1)
        resid = meas - (slope * pred + icpt)
        print(f"\nLinear fit: measured = {slope:.3f} x model + {icpt:.2f} W  (residual sd {resid.std():.2f} W)")
        print("A slope near 1 and an intercept near 0 would mean the model is well calibrated.")

    fig, ax = plt.subplots(figsize=(7, 4.5))
    x = [r["util_pct"] for r in rows]
    ax.errorbar(x, meas, yerr=[r["pkg_sd"] for r in rows], fmt="o-", label="measured package (RAPL)")
    ax.plot(x, [r["core_w"] for r in rows], "s--", label="measured cores (RAPL)")
    ax.plot(x, pred, "^-", label=f"platform model (TEADS x {args.tdp:g} W TDP)")
    ax.set_xlabel("CPU utilisation (%)")
    ax.set_ylabel("Power (W)")
    ax.set_title("CPU power: measured vs model" + ("  [MOCK DATA]" if meta.get("mock") else ""))
    ax.grid(alpha=0.3)
    ax.legend()
    fig.tight_layout()
    out_png = os.path.join(args.resultdir, "calibration.png")
    fig.savefig(out_png, dpi=150)
    print(f"\nWrote {out_csv}\nWrote {out_png}")


if __name__ == "__main__":
    main()
