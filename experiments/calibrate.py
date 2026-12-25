#!/usr/bin/env python3
"""
calibrate.py - Experiment 1: measure CPU power at stepped load levels.

    sudo python3 calibrate.py --outdir results/cal-001

For each load level (default 0,10,25,50,75,100 %) it runs stress-ng for a fixed
time while logging RAPL power (see powerlog.py), repeated several times in a
shuffled order, with a cool-down gap between runs. Writes:

    calibration_raw.csv      every 1-second sample (publish this)
    calibration_summary.csv  one row per (level, repetition), warm-up excluded
    meta.json                machine, settings and run parameters

Stop other workloads first (e.g. docker stop the demo containers) and do not
use the machine while it runs. Use --mock to test the pipeline with synthetic
numbers on any machine; mock output is flagged and must never be published.
"""
import argparse
import csv
import json
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

LEVELS = [0, 10, 25, 50, 75, 100]


def read_text(path, default="unknown"):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def cpu_model():
    for line in read_text("/proc/cpuinfo", "").splitlines():
        if line.startswith("model name"):
            return line.split(":", 1)[1].strip()
    return platform.processor() or "unknown"


def git_commit():
    try:
        return subprocess.check_output(
            ["git", "-C", HERE, "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL, text=True).strip()
    except Exception:
        return "unknown"


def mock_rows(level, secs, rng):
    rows = []
    for t in range(1, int(secs) + 1):
        util = max(0.0, min(100.0, level + rng.gauss(0, 1.5)))
        pkg = 1.7 + 0.30 * util + rng.gauss(0, 0.15)
        rows.append({"t_s": float(t), "pkg_w": round(pkg, 4),
                     "core_w": round(pkg * 0.7, 4),
                     "util_pct": round(util, 2),
                     "mhz": round(1500 + util * 25, 1)})
    return rows


def real_rows(level, secs, sampler):
    ncpu = os.cpu_count() or 1
    sampler.start()
    if level > 0:
        proc = subprocess.Popen(
            ["stress-ng", "--cpu", str(ncpu), "--cpu-load", str(level),
             "--timeout", f"{int(secs)}s", "--quiet"])
        time.sleep(secs)
        proc.wait()
    else:
        time.sleep(secs)
    return sampler.stop()


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--secs", type=int, default=120, help="seconds per run")
    ap.add_argument("--warmup", type=int, default=20, help="seconds to discard at the start of each run")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--gap", type=int, default=45, help="idle seconds between runs")
    ap.add_argument("--levels", default=",".join(map(str, LEVELS)))
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--mock", action="store_true", help="synthetic data, for testing only")
    args = ap.parse_args()

    levels = [int(x) for x in args.levels.split(",")]
    os.makedirs(args.outdir, exist_ok=True)
    rng = random.Random(args.seed)

    sampler = None
    if not args.mock:
        if os.geteuid() != 0:
            sys.exit("Run with sudo (RAPL counters are root-only).")
        if not shutil.which("stress-ng"):
            sys.exit("stress-ng not found. Install it: sudo apt install stress-ng")
        from powerlog import Sampler
        sampler = Sampler(1.0)

    meta = {
        "mock": args.mock,
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cpu_model": cpu_model(),
        "logical_cpus": os.cpu_count(),
        "kernel": platform.release(),
        "governor": read_text("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"),
        "boost_enabled": read_text("/sys/devices/system/cpu/cpufreq/boost"),
        "git_commit": git_commit(),
        "args": vars(args),
    }
    with open(os.path.join(args.outdir, "meta.json"), "w") as f:
        json.dump(meta, f, indent=2)

    plan = []
    for rep in range(1, args.reps + 1):
        order = levels[:]
        rng.shuffle(order)  # shuffled each repetition to spread thermal drift
        plan += [(rep, lv) for lv in order]

    raw_path = os.path.join(args.outdir, "calibration_raw.csv")
    sum_path = os.path.join(args.outdir, "calibration_summary.csv")
    raw_f = open(raw_path, "w", newline="")
    sum_f = open(sum_path, "w", newline="")
    raw_w = csv.writer(raw_f)
    sum_w = csv.writer(sum_f)
    raw_w.writerow(["level", "rep", "t_s", "pkg_w", "core_w", "util_pct", "mhz", "warmup"])
    sum_w.writerow(["level", "rep", "n", "pkg_w", "core_w", "util_pct", "mhz"])

    total = len(plan)
    for i, (rep, level) in enumerate(plan, 1):
        print(f"[{i}/{total}] level {level}% rep {rep} ({args.secs}s)", flush=True)
        rows = mock_rows(level, args.secs, rng) if args.mock else real_rows(level, args.secs, sampler)
        kept = []
        for r in rows:
            warm = r["t_s"] <= args.warmup
            raw_w.writerow([level, rep, r["t_s"], r["pkg_w"], r["core_w"],
                            r["util_pct"], r["mhz"], int(warm)])
            if not warm:
                kept.append(r)
        if kept:
            m = lambda k: statistics.fmean(r[k] for r in kept)
            sum_w.writerow([level, rep, len(kept), round(m("pkg_w"), 4),
                            round(m("core_w"), 4), round(m("util_pct"), 2), round(m("mhz"), 1)])
        raw_f.flush()
        sum_f.flush()
        if i < total and not args.mock:
            time.sleep(args.gap)

    raw_f.close()
    sum_f.close()
    print(f"Done. Results in {args.outdir}" + ("  (MOCK DATA - do not publish)" if args.mock else ""))


if __name__ == "__main__":
    main()
