#!/usr/bin/env python3
"""
powerlog.py - RAPL power logger for Linux (AMD or Intel). Run as root.

    sudo python3 powerlog.py --seconds 60 --out idle.csv

Reads the package and core energy counters from /sys/class/powercap once per
interval, together with CPU utilisation and mean CPU frequency, and prints
the mean power in watts. Uses only the Python standard library.

Note: RAPL reports CPU package energy, not wall power. It misses the power
supply, drives, fans and network card. Use a wall meter for whole-system power.
"""
import argparse
import csv
import glob
import os
import sys
import threading
import time

ROOT = "/sys/class/powercap"


class Counter:
    """One RAPL energy counter, with wrap-around handling."""

    def __init__(self, path):
        self.path = path
        with open(os.path.join(path, "max_energy_range_uj")) as f:
            self.max_uj = int(f.read())
        self.last = self._raw()

    def _raw(self):
        with open(os.path.join(self.path, "energy_uj")) as f:
            return int(f.read())

    def delta_joules(self):
        now = self._raw()
        d = now - self.last
        if d < 0:  # counter wrapped around
            d += self.max_uj
        self.last = now
        return d / 1e6


def find_counters():
    found = {}
    try:
        for d in sorted(glob.glob(os.path.join(ROOT, "intel-rapl:*"))):
            try:
                with open(os.path.join(d, "name")) as f:
                    name = f.read().strip()
            except OSError:
                continue
            if name in ("package-0", "core"):
                found[name] = Counter(d)
    except PermissionError:
        sys.exit("Permission denied reading RAPL counters. Run with sudo.")
    if "package-0" not in found:
        sys.exit("No package-0 RAPL domain found under " + ROOT)
    return found


def cpu_times():
    with open("/proc/stat") as f:
        v = [int(x) for x in f.readline().split()[1:]]
    idle = v[3] + (v[4] if len(v) > 4 else 0)  # idle + iowait
    return sum(v), idle


def mean_mhz():
    vals = []
    for p in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq"):
        try:
            with open(p) as f:
                vals.append(int(f.read()) / 1000.0)
        except OSError:
            pass
    return sum(vals) / len(vals) if vals else float("nan")


class Sampler:
    """Background sampler. start(), then stop() returns the list of rows."""

    def __init__(self, interval=1.0):
        self.interval = interval
        self.counters = find_counters()
        self.rows = []
        self._stop = threading.Event()
        self._thread = None
        self._t0 = 0.0

    def start(self):
        self.rows = []
        self._stop.clear()
        self._t0 = time.monotonic()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        for c in self.counters.values():
            c.delta_joules()  # reset the reference point
        tot0, idle0 = cpu_times()
        last = time.monotonic()
        while not self._stop.wait(self.interval):
            now = time.monotonic()
            dt = now - last
            last = now
            tot1, idle1 = cpu_times()
            dtot, didle = tot1 - tot0, idle1 - idle0
            tot0, idle0 = tot1, idle1
            util = 100.0 * (dtot - didle) / dtot if dtot > 0 else 0.0
            pkg = self.counters["package-0"].delta_joules() / dt
            core = (self.counters["core"].delta_joules() / dt
                    if "core" in self.counters else float("nan"))
            self.rows.append({
                "t_s": round(now - self._t0, 3),
                "pkg_w": round(pkg, 4),
                "core_w": round(core, 4),
                "util_pct": round(util, 2),
                "mhz": round(mean_mhz(), 1),
            })

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join()
        return self.rows


FIELDS = ["t_s", "pkg_w", "core_w", "util_pct", "mhz"]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--out", default="powerlog.csv")
    args = ap.parse_args()

    s = Sampler(args.interval)
    print(f"Sampling for {args.seconds:.0f}s ... leave the machine alone.")
    s.start()
    time.sleep(args.seconds)
    rows = s.stop()
    with open(args.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    if rows:
        n = len(rows)
        print(f"{n} samples written to {args.out}")
        print(f"mean package power: {sum(r['pkg_w'] for r in rows) / n:.2f} W")
        print(f"mean core power:    {sum(r['core_w'] for r in rows) / n:.2f} W")
        print(f"mean CPU util:      {sum(r['util_pct'] for r in rows) / n:.1f} %")


if __name__ == "__main__":
    main()
