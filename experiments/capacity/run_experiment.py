#!/usr/bin/env python3
"""
CA-CRI Capacity Experiment.

Takes the same inputs as the FairScore platform UI and answers:
  Given N servers at their current CPU utilisation, how many can be safely
  decommissioned without dropping requests?

The service simulates CPU-bound work that reproduces the target CPU % at the
configured request rate.  We scale the deployment down one replica at a time
and measure request success rate at each step.  The minimum server count where
success_rate >= SUCCESS_THRESHOLD is the CA-CRI capacity floor.

Usage:
    python run_experiment.py \\
        --servers 5          \\   # server count (instances)
        --cpu-pct 50         \\   # CPU % per server at current load
        --memory-pct 50      \\   # memory % per server (captured, informational)
        --requests-per-hour 72000 \\  # functional unit count/hour
        --rto-min 60         \\   # recovery time objective (minutes)
        --vm-boot-min 3      \\   # VM boot time (minutes)
        --failover-share 0.8 \\   # failover share (0–1)
        --hardware-age 2     \\   # hardware age in years post end-of-support
        --warmup-min 15      \\   # warm-up buffer / t_restore (minutes)
        [--mission-critical] \\
        [--peak-start 8]     \\   # optional peak window start hour (0-23)
        [--peak-end 17]          # optional peak window end hour (0-23)

Results written to results/<run-id>/:
    definition.json  — all input parameters (matches platform UI fields)
    steps.json       — per-step metrics (n, success_rate, p50_ms, p95_ms, ...)
    summary.json     — min_servers, decommission_count, cri_floor, capacity_floor
"""

import argparse
import json
import math
import os
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from textwrap import dedent

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from cri_engine import CRIConfig, compute_min_servers  # noqa: E402

CLUSTER_NAME      = "cri-capacity-test"
SERVICE_IMAGE     = "cri-capacity-service:latest"
HOST_PORT         = 8089
NODEPORT          = 30089
RESULTS_DIR       = Path(__file__).parent / "results"
SERVICE_DIR       = Path(__file__).parent / "service"
SUCCESS_THRESHOLD = 0.99
CPU_THRESHOLD_PCT = 70.0   # default capacity ceiling — overridden by --cpu-ceiling


# ── cluster + k8s helpers ─────────────────────────────────────────────────────

def _run(cmd: str, check: bool = True, capture: bool = False):
    return subprocess.run(cmd, shell=True, check=check,
                          capture_output=capture, text=True)


def create_cluster(n: int) -> None:
    agents = n - 1
    print(f"\n[cluster] Creating k3d cluster: {n} nodes ({agents} agents)")
    _run(f"k3d cluster delete {CLUSTER_NAME}", check=False)
    _run(dedent(f"""
        k3d cluster create {CLUSTER_NAME} \
          --servers 1 \
          --agents {agents} \
          --port "{HOST_PORT}:{NODEPORT}@loadbalancer" \
          --wait
    """).strip())


def build_and_import() -> None:
    print("\n[image] Building capacity service image...")
    _run(f"docker build -t {SERVICE_IMAGE} {SERVICE_DIR}")
    print("[image] Importing into k3d cluster...")
    _run(f"k3d image import {SERVICE_IMAGE} -c {CLUSTER_NAME}")


def _work_ms_for_cpu(cpu_pct: float, rate_rps: float, servers: int,
                     workers: int) -> float:
    """
    Calculate the CPU burn time per request so that each server runs at
    cpu_pct% CPU given rate_rps total requests across `servers` servers.

    Single-core model:
        cpu_utilisation = (rate_per_server * work_ms) / (1000 * workers)
        => work_ms = cpu_pct/100 * 1000 * workers / rate_per_server
    """
    rate_per_server = rate_rps / servers
    if rate_per_server <= 0:
        return 10.0
    work_ms = (cpu_pct / 100.0) * 1000.0 * workers / rate_per_server
    return max(1.0, round(work_ms, 1))


def deploy_service(n: int, work_ms: float, workers: int) -> None:
    print(f"\n[deploy] Deploying {n} replicas (WORK_MS={work_ms:.1f}ms, "
          f"WORKERS={workers})")
    manifest = dedent(f"""
        apiVersion: apps/v1
        kind: Deployment
        metadata:
          name: capacity-service
        spec:
          replicas: {n}
          selector:
            matchLabels:
              app: capacity-service
          template:
            metadata:
              labels:
                app: capacity-service
            spec:
              affinity:
                podAntiAffinity:
                  requiredDuringSchedulingIgnoredDuringExecution:
                  - labelSelector:
                      matchLabels:
                        app: capacity-service
                    topologyKey: kubernetes.io/hostname
              containers:
              - name: service
                image: {SERVICE_IMAGE}
                imagePullPolicy: Never
                ports:
                - containerPort: 8000
                env:
                - name: WORK_MS
                  value: "{work_ms}"
                - name: WORKERS
                  value: "{workers}"
                - name: POD_NAME
                  valueFrom:
                    fieldRef:
                      fieldPath: metadata.name
                - name: NODE_NAME
                  valueFrom:
                    fieldRef:
                      fieldPath: spec.nodeName
                readinessProbe:
                  httpGet:
                    path: /health
                    port: 8000
                  periodSeconds: 2
                  failureThreshold: 1
        ---
        apiVersion: v1
        kind: Service
        metadata:
          name: capacity-service
        spec:
          type: NodePort
          selector:
            app: capacity-service
          ports:
          - port: 8000
            targetPort: 8000
            nodePort: {NODEPORT}
    """).strip()
    subprocess.run("kubectl apply -f -", shell=True, input=manifest,
                   text=True, check=True, capture_output=True)


def scale_to(n: int) -> None:
    _run(f"kubectl scale deployment capacity-service --replicas={n}")


def wait_for_pods(n: int, timeout: int = 120) -> None:
    print(f"[pods] Waiting for {n} ready pods...", end="", flush=True)
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = _run("kubectl get pods -l app=capacity-service --no-headers",
                 capture=True)
        lines = [l for l in r.stdout.strip().splitlines() if l]
        ready = sum(1 for l in lines if "1/1" in l and "Running" in l)
        if ready == n:
            print(f" ok ({n}/{n})")
            return
        print(".", end="", flush=True)
        time.sleep(2)
    raise TimeoutError(f"Only {ready}/{n} pods ready after {timeout}s")


# ── load generator ────────────────────────────────────────────────────────────

def _send_one(url: str, timeout: float, out: list) -> None:
    t0 = time.monotonic()
    try:
        req = urllib.request.Request(url, headers={"Connection": "close"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read()
            out.append({
                "success":    resp.status == 200,
                "status":     resp.status,
                "latency_ms": (time.monotonic() - t0) * 1000,
            })
    except Exception:
        out.append({
            "success":    False,
            "status":     0,
            "latency_ms": (time.monotonic() - t0) * 1000,
        })


def run_load(url: str, rate_rps: float, duration_sec: float) -> list:
    results  = []
    lock     = threading.Lock()
    interval = 1.0 / rate_rps

    def _fire():
        out = []
        _send_one(url, 3.0, out)
        with lock:
            results.extend(out)

    end_time = time.monotonic() + duration_sec
    while time.monotonic() < end_time:
        threading.Thread(target=_fire, daemon=True).start()
        time.sleep(interval)

    time.sleep(3.5)  # let last batch land
    return results


def compute_metrics(results: list) -> dict:
    if not results:
        return {}
    total    = len(results)
    success  = sum(1 for r in results if r["success"])
    lats     = sorted(r["latency_ms"] for r in results)
    return {
        "total":        total,
        "success":      success,
        "failures":     total - success,
        "success_rate": round(success / total, 6),
        "p50_ms":       round(lats[int(len(lats) * 0.50)], 1),
        "p95_ms":       round(lats[int(len(lats) * 0.95)], 1),
        "avg_ms":       round(sum(lats) / len(lats), 1),
    }


# ── floors ────────────────────────────────────────────────────────────────────

def compute_capacity_floor(cpu_pct: float, servers: int, cpu_ceiling: float = CPU_THRESHOLD_PCT) -> int:
    """Minimum servers so no surviving server exceeds cpu_ceiling %."""
    return max(1, math.ceil(cpu_pct * servers / cpu_ceiling))


def compute_cri_floor(args) -> int:
    config = CRIConfig(
        server_count        = args.servers,
        L0                  = 0.10,
        beta                = 0.35,
        years_post_support  = args.hardware_age,
        failover_share      = args.failover_share,
        t_detect_min        = 10.0 / 60.0,       # 10s health check default
        t_restore_min       = args.warmup_min,
        rto_min             = args.rto_min,
        mission_critical    = args.mission_critical,
        vm_boot_minutes     = args.vm_boot_min,
    )
    return compute_min_servers(config).min_servers


# ── results ───────────────────────────────────────────────────────────────────

def write_results(run_dir: Path, definition: dict,
                  steps: list, summary: dict) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "definition.json").write_text(
        json.dumps(definition, indent=2), encoding="utf-8")
    (run_dir / "steps.json").write_text(
        json.dumps(steps, indent=2), encoding="utf-8")
    (run_dir / "summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8")


def print_step(n: int, m: dict) -> None:
    ok   = m.get("success_rate", 0) * 100
    p95  = m.get("p95_ms", 0)
    fail = m.get("failures", 0)
    flag = "  <-- CAPACITY EXCEEDED" if ok < SUCCESS_THRESHOLD * 100 else ""
    print(f"  servers={n:2d}  success={ok:6.2f}%  "
          f"p95={p95:7.1f}ms  failures={fail}{flag}")


# ── main ──────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(
        description="CA-CRI capacity experiment — mirrors FairScore UI inputs")

    # --- platform UI fields ---
    ap.add_argument("--servers",           type=int,   default=5,
                    help="Server count (instances)  [UI: SERVER COUNT]")
    ap.add_argument("--cpu-pct",           type=float, default=50.0,
                    help="CPU %% per server at current load  [UI: CPU %%]")
    ap.add_argument("--memory-pct",        type=float, default=50.0,
                    help="Memory %% per server  [UI: Memory %%]")
    ap.add_argument("--outbound-gbps",     type=float, default=0.0,
                    help="Outbound data traffic Gbps per server  [UI: Outbound traffic]")
    ap.add_argument("--requests-per-hour", type=float, default=72000,
                    help="Functional unit count/hour  [UI: Count per hour]")
    ap.add_argument("--rto-min",           type=float, default=60.0,
                    help="Recovery time objective minutes  [UI: Recovery time RTO]")
    ap.add_argument("--vm-boot-min",       type=float, default=3.0,
                    help="VM boot time minutes  [UI: VM boot time]")
    ap.add_argument("--failover-share",    type=float, default=0.80,
                    help="Failover share 0-1  [UI: Failover share slider]")
    ap.add_argument("--hardware-age",      type=float, default=0.0,
                    help="Hardware age years post end-of-support  [UI: Hardware age]")
    ap.add_argument("--warmup-min",        type=float, default=15.0,
                    help="Warm-up buffer minutes (t_restore)  [UI: Warm-up buffer]")
    ap.add_argument("--mission-critical",  action="store_true",
                    help="Mission critical workload  [UI: Mission Critical]")
    ap.add_argument("--peak-start",        type=int,   default=None,
                    help="Peak window start hour 0-23  [UI: Peak start]")
    ap.add_argument("--peak-end",          type=int,   default=None,
                    help="Peak window end hour 0-23  [UI: Peak end]")
    ap.add_argument("--cpu-ceiling",       type=float, default=70.0,
                    help="Max CPU %% per server before capacity floor kicks in (default 70)  [UI: CPU ceiling]")

    # --- experiment tuning ---
    ap.add_argument("--workers",    type=int,   default=4,
                    help="Concurrent worker slots per pod (simulates CPU cores)")
    ap.add_argument("--measure",    type=int,   default=30,
                    help="Seconds to measure at each step (default 30)")
    ap.add_argument("--settle",     type=int,   default=15,
                    help="Seconds to settle after scaling (default 15)")
    ap.add_argument("--run-id",     default=None)
    ap.add_argument("--skip-setup", action="store_true",
                    help="Re-use existing cluster (skip create + build)")
    args = ap.parse_args()

    # derive request rate from functional unit
    rate_rps = args.requests_per_hour / 3600.0

    # derive work_ms so the simulation reflects target CPU %
    work_ms = _work_ms_for_cpu(args.cpu_pct, rate_rps, args.servers, args.workers)

    run_id  = args.run_id or datetime.now().strftime("run-%Y%m%d-%H%M%S")
    run_dir = RESULTS_DIR / run_id
    url     = f"http://localhost:{HOST_PORT}/"

    # theoretical floors
    capacity_floor = compute_capacity_floor(args.cpu_pct, args.servers, args.cpu_ceiling)
    cri_floor      = compute_cri_floor(args)
    recommended    = max(capacity_floor, cri_floor)
    decommission   = max(0, args.servers - recommended)

    print(f"\n=== CA-CRI Capacity Experiment: {run_id} ===")
    print(f"\n  -- Platform inputs --")
    print(f"  Servers            : {args.servers}")
    print(f"  CPU %% per server   : {args.cpu_pct}%%")
    print(f"  Memory %% per server: {args.memory_pct}%%")
    print(f"  Requests/hour      : {args.requests_per_hour:,.0f}  "
          f"({rate_rps:.2f} req/s)")
    print(f"  RTO                : {args.rto_min} min")
    print(f"  VM boot time       : {args.vm_boot_min} min")
    print(f"  Failover share     : {args.failover_share*100:.0f}%%")
    print(f"  Hardware age       : {args.hardware_age} yrs post support")
    print(f"  Warm-up buffer     : {args.warmup_min} min")
    print(f"  Mission critical   : {args.mission_critical}")
    if args.peak_start is not None:
        print(f"  Peak hours         : {args.peak_start}:00 – {args.peak_end}:00")
    print(f"\n  -- Theoretical floors --")
    print(f"  Capacity floor     : {capacity_floor}  "
          f"(CPU {args.cpu_pct}%% × {args.servers} / {args.cpu_ceiling}%%)")
    print(f"  CA-CRI floor       : {cri_floor}  (resilience math)")
    print(f"  Recommended        : {recommended}  (max of both)")
    print(f"  Can decommission   : {decommission} server(s)")
    print(f"\n  -- Simulation --")
    print(f"  Derived work_ms    : {work_ms:.1f}ms/request")
    print(f"  Workers/pod        : {args.workers}")

    if not args.skip_setup:
        create_cluster(args.servers)
        build_and_import()
        deploy_service(args.servers, work_ms, args.workers)
        wait_for_pods(args.servers)
        print(f"\n[settle] Waiting {args.settle}s baseline settle...")
        time.sleep(args.settle)

    definition = {
        "run_id":    run_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "platform_inputs": {
            "server_count":        args.servers,
            "cpu_pct_per_server":  args.cpu_pct,
            "memory_pct_per_server": args.memory_pct,
            "outbound_gbps":       args.outbound_gbps,
            "requests_per_hour":   args.requests_per_hour,
            "rate_rps":            round(rate_rps, 4),
            "rto_min":             args.rto_min,
            "vm_boot_min":         args.vm_boot_min,
            "failover_share":      args.failover_share,
            "hardware_age_yrs":    args.hardware_age,
            "warmup_buffer_min":   args.warmup_min,
            "mission_critical":    args.mission_critical,
            "peak_start":          args.peak_start,
            "peak_end":            args.peak_end,
        },
        "simulation": {
            "derived_work_ms":  work_ms,
            "workers_per_pod":  args.workers,
            "measure_sec":      args.measure,
            "settle_sec":       args.settle,
            "success_threshold": SUCCESS_THRESHOLD,
            "cpu_threshold_pct": args.cpu_ceiling,
        },
        "theoretical": {
            "capacity_floor":  capacity_floor,
            "cri_floor":       cri_floor,
            "recommended":     recommended,
            "decommission":    decommission,
        },
    }

    steps   = []
    min_safe = args.servers

    print(f"\n[experiment] Stepping down from {args.servers} to 1\n")

    for n in range(args.servers, 0, -1):
        if n < args.servers:
            print(f"\n[scale] Scaling to {n} servers...")
            scale_to(n)
            wait_for_pods(n)
            print(f"[settle] Waiting {args.settle}s...")
            time.sleep(args.settle)

        # estimated CPU % at this server count
        est_cpu = round(args.cpu_pct * args.servers / n, 1)
        print(f"[measure] n={n}, est. CPU/server ≈ {est_cpu}%% — "
              f"measuring {args.measure}s...")
        results = run_load(url, rate_rps, args.measure)
        m       = compute_metrics(results)
        steps.append({"servers": n, "estimated_cpu_pct": est_cpu, **m})
        print_step(n, m)

        if m.get("success_rate", 0) >= SUCCESS_THRESHOLD:
            min_safe = n
        else:
            print(f"\n[stop] Capacity exceeded at {n} servers — stopping.")
            break

    actual_decommission = max(0, args.servers - min_safe)
    summary = {
        "initial_servers":        args.servers,
        "min_safe_servers":       min_safe,
        "decommission_count":     actual_decommission,
        "theoretical_capacity_floor": capacity_floor,
        "theoretical_cri_floor":  cri_floor,
        "theoretical_recommended": recommended,
        "success_threshold":      SUCCESS_THRESHOLD,
        "rate_rps":               round(rate_rps, 4),
        "cpu_pct_input":          args.cpu_pct,
    }

    write_results(run_dir, definition, steps, summary)

    print(f"\n=== Final Result ===")
    print(f"  Theoretical floor  : {recommended} servers")
    print(f"  Experimental floor : {min_safe} servers")
    print(f"  Can decommission   : {actual_decommission} server(s)")
    print(f"  Results written    : {run_dir}")
    print(f"\nRun  python analyze.py  to generate chart.\n")


if __name__ == "__main__":
    main()
