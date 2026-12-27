#!/usr/bin/env python3
"""
Fault injection experiment runner — Experiment 2 (CRI validation).

Deploys N replicas of a service across N k3d nodes, generates steady load,
kills one node hard, and measures actual request loss vs CA-CRI formula
predictions (old formula vs detection-aware new formula).

Usage:
    # Run a specific test case by ID:
    python run_experiment.py --case run-001

    # Or override parameters directly:
    python run_experiment.py --run-id run-001 --servers 2 --t-detect-sec 10 \
        --rto-sec 300 --load-rate 20 --duration-sec 300

Results are written to results/<run-id>/:
    definition.json  — all input parameters and git commit
    request_log.csv  — per-request outcome (timestamp, success, latency, pod, node)
    events.json      — kill time, first/last failure times
    summary.json     — derived: t_detect_actual, t_restore_actual, loss_fraction
    comparison.json  — old formula vs new formula vs actual, error
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from textwrap import dedent

# Allow importing cri_engine from the backend directory
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from cri_engine import CRIConfig, compute_loss_comparison  # noqa: E402

CLUSTER_NAME   = "cri-fault-test"
SERVICE_IMAGE  = "cri-fault-service:latest"
HOST_PORT      = 8088   # host port mapped from k3d loadbalancer
NODEPORT       = 30088
RESULTS_DIR    = Path(__file__).parent / "results"
SERVICE_DIR    = Path(__file__).parent / "service"
REQUEST_TIMEOUT = 2.0   # seconds; dead-node connections fail fast (conn refused)


# ── cluster management ────────────────────────────────────────────────────────

def _run(cmd: str, check=True, capture=False) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, shell=True, check=check,
                          capture_output=capture, text=True)


def create_cluster(n: int, t_detect_sec: int) -> None:
    """Create a k3d cluster with N schedulable nodes and configured detection time.

    node-monitor-grace-period controls how long k8s waits before marking a
    silent node NotReady — this is the t_detect we're validating.
    """
    agents = n - 1  # server node is also schedulable, so total = 1 + agents = N
    print(f"  Creating k3d cluster: {n} nodes, node-monitor-grace-period={t_detect_sec}s")
    _run(f"k3d cluster delete {CLUSTER_NAME}", check=False)
    _run(dedent(f"""
        k3d cluster create {CLUSTER_NAME} \
          --servers 1 \
          --agents {agents} \
          --port "{HOST_PORT}:{NODEPORT}@loadbalancer" \
          --k3s-arg "--kube-controller-manager-arg=--node-monitor-grace-period={t_detect_sec}s@server:*" \
          --k3s-arg "--kube-controller-manager-arg=--node-monitor-period=2s@server:*" \
          --wait
    """).strip())


def build_and_import_image() -> None:
    print("  Building service image and importing into cluster...")
    _run(f"docker build -t {SERVICE_IMAGE} {SERVICE_DIR}")
    _run(f"k3d image import {SERVICE_IMAGE} -c {CLUSTER_NAME}")


def deploy_service(n: int) -> None:
    """Apply deployment with N replicas, one per node (anti-affinity)."""
    manifest = dedent(f"""
        apiVersion: apps/v1
        kind: Deployment
        metadata:
          name: fault-service
        spec:
          replicas: {n}
          selector:
            matchLabels:
              app: fault-service
          template:
            metadata:
              labels:
                app: fault-service
            spec:
              tolerations:
              - key: "node.kubernetes.io/not-ready"
                operator: "Exists"
                effect: "NoExecute"
                tolerationSeconds: 0
              - key: "node.kubernetes.io/unreachable"
                operator: "Exists"
                effect: "NoExecute"
                tolerationSeconds: 0
              affinity:
                podAntiAffinity:
                  requiredDuringSchedulingIgnoredDuringExecution:
                  - labelSelector:
                      matchLabels:
                        app: fault-service
                    topologyKey: kubernetes.io/hostname
              containers:
              - name: service
                image: {SERVICE_IMAGE}
                imagePullPolicy: Never
                ports:
                - containerPort: 8000
                env:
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
          name: fault-service
        spec:
          type: NodePort
          selector:
            app: fault-service
          ports:
          - port: 8000
            targetPort: 8000
            nodePort: {NODEPORT}
    """).strip()
    proc = subprocess.run("kubectl apply -f -", shell=True, input=manifest,
                          text=True, check=True)


def wait_for_pods(n: int, timeout: int = 180) -> None:
    print(f"  Waiting for {n} pods to be Ready...", end="", flush=True)
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = _run(
            "kubectl get pods -l app=fault-service --no-headers",
            capture=True
        )
        lines = [l for l in result.stdout.strip().splitlines() if l]
        ready = sum(1 for l in lines if "1/1" in l and "Running" in l)
        if ready == n:
            print(f" done ({n}/{n})")
            return
        print(".", end="", flush=True)
        time.sleep(3)
    raise TimeoutError(f"Only {ready}/{n} pods ready after {timeout}s")


def get_agent_node_to_kill() -> str:
    """Return the Docker container name of the first k3d agent node."""
    # k3d agent containers are named: k3d-{cluster}-agent-{index}
    return f"k3d-{CLUSTER_NAME}-agent-0"


def kill_node(container: str) -> float:
    """Hard-stop the Docker container representing a k3d agent node.
    Returns the kill timestamp."""
    kill_time = time.time()
    _run(f"docker stop {container}")
    return kill_time


# ── load generator ────────────────────────────────────────────────────────────

def _send_one(url: str) -> dict:
    t0 = time.monotonic()
    ts = time.time()
    try:
        req = urllib.request.Request(url, headers={"Connection": "close"})
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            body = json.loads(resp.read())
            latency = (time.monotonic() - t0) * 1000
            return {
                "timestamp": ts, "success": True, "status_code": resp.status,
                "latency_ms": round(latency, 2),
                "pod": body.get("pod", ""), "node": body.get("node", ""),
            }
    except Exception:
        latency = (time.monotonic() - t0) * 1000
        return {
            "timestamp": ts, "success": False, "status_code": 0,
            "latency_ms": round(latency, 2), "pod": "", "node": "",
        }


def load_generator(url: str, rate: float, stop_at: float, log: list,
                   lock: threading.Lock) -> None:
    """Send requests at `rate` req/s until stop_at (monotonic time)."""
    interval = 1.0 / rate
    while time.monotonic() < stop_at:
        t0 = time.monotonic()
        record = _send_one(url)
        with lock:
            log.append(record)
        elapsed = time.monotonic() - t0
        wait = interval - elapsed
        if wait > 0:
            time.sleep(wait)


# ── result writing ────────────────────────────────────────────────────────────

def _git_commit() -> str:
    try:
        return subprocess.run("git rev-parse --short HEAD", shell=True,
                              capture_output=True, text=True).stdout.strip()
    except Exception:
        return "unknown"


def analyze_and_write(run_dir: Path, params: dict,
                      request_log: list, kill_time: float,
                      killed_container: str) -> None:
    """Derive metrics, run formula comparison, write all 5 output files."""

    post_kill = [r for r in request_log if r["timestamp"] >= kill_time]
    failures  = [r for r in post_kill if not r["success"]]

    # Detection window: from kill to end of the FIRST continuous failure burst.
    # Using last-failure-time would capture nginx's periodic 10s retries and
    # inflate t_detect to nearly the full experiment duration.
    if failures:
        first_failure_ts = failures[0]["timestamp"]
        post_first = [r for r in request_log if r["timestamp"] >= first_failure_ts]
        first_success_after = next((r for r in post_first if r["success"]), None)
        burst_end = first_success_after["timestamp"] if first_success_after else failures[-1]["timestamp"]
        t_detect_actual = round(burst_end - kill_time, 2)
    else:
        t_detect_actual = 0.0
    # Restore: in k8s with full failover (D=0), t_restore doesn't add to loss;
    # we still record it as time until success rate is fully back to N pods
    t_restore_actual = t_detect_actual  # same end-of-outage point for D=0

    rto_sec     = params["rto_sec"]
    rto_window  = [r for r in post_kill if r["timestamp"] <= kill_time + rto_sec]
    n_failed    = sum(1 for r in rto_window if not r["success"])
    n_total     = len(rto_window)
    loss_actual = round(n_failed / max(n_total, 1), 6)

    # Formula comparison — k8s round-robin gives full failover: D = 0
    failover_share = 1.0
    cfg = CRIConfig(
        server_count=params["servers"],
        failover_share=failover_share,
        t_detect_min=t_detect_actual / 60,
        t_restore_min=t_detect_actual / 60,
        rto_min=rto_sec / 60,
    )
    comp = compute_loss_comparison(
        cfg,
        t_detect_actual_min=t_detect_actual / 60,
        t_restore_actual_min=t_detect_actual / 60,
        failover_share_actual=failover_share,
    )

    # ── definition.json ──
    definition = {
        "run_id":     params["run_id"],
        "label":      params.get("label", ""),
        "timestamp":  datetime.now(timezone.utc).isoformat(),
        "git_commit": _git_commit(),
        "parameters": {
            "server_count":        params["servers"],
            "t_detect_configured_sec": params["t_detect_sec"],
            "rto_sec":             rto_sec,
            "load_rate_rps":       params["load_rate"],
            "duration_sec":        params["duration_sec"],
            "failover_share":      failover_share,
        },
        "killed_container": killed_container,
    }
    (run_dir / "definition.json").write_text(json.dumps(definition, indent=2))

    # ── request_log.csv ──
    with open(run_dir / "request_log.csv", "w", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["timestamp", "success", "status_code",
                           "latency_ms", "pod", "node"])
        writer.writeheader()
        writer.writerows(request_log)

    # ── events.json ──
    events = {
        "kill_time":          kill_time,
        "kill_time_iso":      datetime.fromtimestamp(kill_time).isoformat(),
        "first_failure_time": failures[0]["timestamp"] if failures else None,
        "last_failure_time":  failures[-1]["timestamp"] if failures else None,
        "killed_container":   killed_container,
    }
    (run_dir / "events.json").write_text(json.dumps(events, indent=2))

    # ── summary.json ──
    summary = {
        "t_detect_actual_sec":  t_detect_actual,
        "t_restore_actual_sec": t_restore_actual,
        "loss_fraction_actual": loss_actual,
        "failover_share":       failover_share,
        "total_requests":       len(request_log),
        "failed_requests":      len(failures),
        "requests_in_rto_window": n_total,
    }
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2))

    # ── comparison.json ──
    new_err = abs(comp.detection_aware_loss - loss_actual)
    old_err = abs(comp.old_formula_loss     - loss_actual)
    comparison = {
        "actual_loss":          loss_actual,
        "new_formula_loss":     comp.detection_aware_loss,
        "old_formula_loss":     comp.old_formula_loss,
        "new_formula_abs_error": round(new_err, 6),
        "old_formula_abs_error": round(old_err, 6),
        "new_formula_closer":   new_err < old_err,
    }
    (run_dir / "comparison.json").write_text(json.dumps(comparison, indent=2))

    # ── console summary ──
    print(f"\n  Results → {run_dir}/")
    print(f"  t_detect_actual : {t_detect_actual}s  (configured: {params['t_detect_sec']}s)")
    print(f"  loss_actual     : {loss_actual:.4f}  ({loss_actual*100:.2f}%)")
    print(f"  new formula     : {comp.detection_aware_loss:.4f}  "
          f"(error {new_err*100:.2f}%)")
    print(f"  old formula     : {comp.old_formula_loss:.4f}  "
          f"(error {old_err*100:.2f}%)")
    print(f"  new closer?     : {comparison['new_formula_closer']}")


# ── main ──────────────────────────────────────────────────────────────────────

def run_experiment(params: dict) -> None:
    run_dir = RESULTS_DIR / params["run_id"]
    run_dir.mkdir(parents=True, exist_ok=True)

    url = f"http://localhost:{HOST_PORT}/"
    n   = params["servers"]
    print(f"\n{'='*60}")
    print(f"  {params['run_id']} — {params.get('label', '')}")
    print(f"  N={n}, t_detect={params['t_detect_sec']}s, "
          f"RTO={params['rto_sec']}s, rate={params['load_rate']} rps")
    print(f"{'='*60}")

    print("\n[1/5] Setting up cluster...")
    create_cluster(n, params["t_detect_sec"])
    build_and_import_image()
    deploy_service(n)
    wait_for_pods(n)

    killed_container = get_agent_node_to_kill()
    print(f"\n[2/5] Will kill: {killed_container}")

    warmup_sec   = 20
    duration_sec = params["duration_sec"]
    total_sec    = warmup_sec + duration_sec

    print(f"\n[3/5] Starting load ({params['load_rate']} rps, "
          f"{warmup_sec}s warmup + {duration_sec}s experiment)...")
    request_log = []
    lock        = threading.Lock()
    stop_at     = time.monotonic() + total_sec
    threads = [
        threading.Thread(target=load_generator,
                         args=(url, params["load_rate"] / 2, stop_at,
                               request_log, lock), daemon=True)
        for _ in range(2)  # 2 threads share the load rate
    ]
    for t in threads:
        t.start()
    time.sleep(warmup_sec)

    print(f"\n[4/5] Killing node at {datetime.now().isoformat(timespec='seconds')}...")
    kill_time = kill_node(killed_container)

    remaining = stop_at - time.monotonic()
    print(f"      Running for {remaining:.0f}s more...")
    for t in threads:
        t.join()

    print("\n[5/5] Analyzing and writing results...")
    analyze_and_write(run_dir, params, request_log, kill_time, killed_container)


def main():
    parser = argparse.ArgumentParser(description="CA-CRI fault injection experiment")
    parser.add_argument("--case", help="Run ID from test_cases.json (e.g. run-001)")
    parser.add_argument("--run-id")
    parser.add_argument("--servers",      type=int,   default=2)
    parser.add_argument("--t-detect-sec", type=int,   default=10)
    parser.add_argument("--rto-sec",      type=int,   default=300)
    parser.add_argument("--load-rate",    type=float, default=20)
    parser.add_argument("--duration-sec", type=int,   default=300)
    args = parser.parse_args()

    if args.case:
        cases_path = Path(__file__).parent / "test_cases.json"
        cases = json.loads(cases_path.read_text())
        matched = [c for c in cases if c["run_id"] == args.case]
        if not matched:
            print(f"Error: run ID '{args.case}' not found in test_cases.json")
            sys.exit(1)
        params = matched[0]
    else:
        if not args.run_id:
            parser.error("--run-id is required when not using --case")
        params = {
            "run_id":       args.run_id,
            "servers":      args.servers,
            "t_detect_sec": args.t_detect_sec,
            "rto_sec":      args.rto_sec,
            "load_rate":    args.load_rate,
            "duration_sec": args.duration_sec,
        }

    run_experiment(params)


if __name__ == "__main__":
    main()
