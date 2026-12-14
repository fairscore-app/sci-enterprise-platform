"""
providers/metrics/digitalocean.py
==================================
DigitalOceanMetricsProvider — live CPU utilization from the DigitalOcean
Monitoring API (hypervisor metrics, no agent needed).
Memory falls back to static config. App configs opt in via ``do_droplet_id``.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone

import requests as http

from .base import MetricsProvider, MetricsResult

_DO_DROPLET_ID = os.environ.get("DO_DROPLET_ID", "")


class DigitalOceanMetricsProvider(MetricsProvider):
    """
    Fetches live CPU utilization from the DigitalOcean Monitoring API.
    Uses hypervisor-level metrics — works without the monitoring agent.
    Memory falls back to ``average_usage.memory_utilization_percent`` in config.

    App configs opt in by setting ``do_droplet_id`` in their config.json.
    Requires DO_API_TOKEN env var (read scope on monitoring).
    """

    _DO_API_BASE = "https://api.digitalocean.com/v2"

    def __init__(
        self,
        api_token:   str,
        apps_configs: dict[str, dict],
        cache_ttl:   int = 300,
    ) -> None:
        self._token        = api_token
        self._apps_configs = apps_configs
        self._cache_ttl    = cache_ttl
        self._cache: dict[str, tuple[MetricsResult, float]] = {}

    @property
    def source_label(self) -> str:
        return "digitalocean-live"

    def health_check(self) -> bool:
        return bool(self._token)

    def get_metrics(self, app_name: str) -> MetricsResult | None:
        if not self._token:
            return None

        config     = self._apps_configs.get(app_name, {})
        droplet_id = _DO_DROPLET_ID if config.get("do_live") else config.get("do_droplet_id")
        if not droplet_id:
            return None

        if app_name in self._cache:
            result, ts = self._cache[app_name]
            if time.time() - ts < self._cache_ttl:
                return result

        try:
            now     = datetime.now(timezone.utc)
            start   = int((now - timedelta(hours=1)).timestamp())
            end     = int(now.timestamp())
            headers = {
                "Authorization": f"Bearer {self._token}",
                "Content-Type":  "application/json",
            }

            cpu = self._fetch_cpu(str(droplet_id), start, end, headers)
            if cpu is None:
                return None

            specs = self._fetch_droplet_specs(str(droplet_id), headers)

            bw_mbps = self._fetch_bandwidth(str(droplet_id), start, end, headers)
            net_egress_gbps = round(bw_mbps / 1000, 8) if bw_mbps is not None else float(
                config.get("average_usage", {}).get("network_egress_gbps", 0)
            )

            mem = self._fetch_memory(str(droplet_id), start, end, headers)
            if mem is None:
                mem = float(config.get("average_usage", {}).get("memory_utilization_percent", 55))

            result: MetricsResult = {
                "cpu_utilization_percent":    round(cpu, 1),
                "memory_utilization_percent": round(mem, 1),
                "network_egress_gbps":        net_egress_gbps,
                "source":                     self.source_label,
                "timestamp":                  now.isoformat(),
            }
            if specs:
                result["vcpus"]        = specs["vcpus"]
                result["memory_gb"]    = specs["memory_gb"]
                result["server_count"] = specs["server_count"]

            self._cache[app_name] = (result, time.time())
            bw_str = f"{bw_mbps:.4f}" if bw_mbps is not None else "static"
            print(
                f"[digitalocean] {app_name}: cpu={cpu:.1f}%, mem={mem:.1f}%, net={bw_str}Mbps"
                + (f", {specs['vcpus']}vCPU/{specs['memory_gb']}GB×{specs['server_count']}" if specs else ""),
                flush=True,
            )
            return result

        except Exception as exc:
            print(f"[digitalocean] {app_name} metrics failed: {exc}", flush=True)
            return None

    def _fetch_cpu(self, droplet_id: str, start: int, end: int, headers: dict) -> float | None:
        resp = http.get(
            f"{self._DO_API_BASE}/monitoring/metrics/droplet/cpu",
            params={"host_id": droplet_id, "start": str(start), "end": str(end)},
            headers=headers,
            timeout=10,
        )
        resp.raise_for_status()
        results = resp.json().get("data", {}).get("result", [])
        if not results:
            return None

        series_by_mode: dict[str, list[tuple[float, float]]] = {}
        for series in results:
            mode = series.get("metric", {}).get("mode")
            if not mode:
                continue
            pts = []
            for v in series.get("values", []):
                try:
                    if v[1] not in ("NaN", "Inf", "-Inf"):
                        pts.append((float(v[0]), float(v[1])))
                except (ValueError, IndexError):
                    pass
            if pts:
                series_by_mode[mode] = sorted(pts, key=lambda x: x[0])

        if "idle" not in series_by_mode or len(series_by_mode["idle"]) < 2:
            return None

        idle_pts = series_by_mode["idle"]
        t0, idle0 = idle_pts[-2]
        t1, idle1 = idle_pts[-1]
        if t1 <= t0:
            return None

        idle_delta  = idle1 - idle0
        total_delta = 0.0
        for pts in series_by_mode.values():
            pts_dict = {p[0]: p[1] for p in pts}
            if t0 in pts_dict and t1 in pts_dict:
                delta = pts_dict[t1] - pts_dict[t0]
                if delta >= 0:
                    total_delta += delta

        if total_delta <= 0 or idle_delta < 0:
            return None

        return max(0.0, min(100.0, (1.0 - idle_delta / total_delta) * 100.0))

    def _fetch_droplet_specs(self, droplet_id: str, headers: dict) -> dict | None:
        try:
            r = http.get(
                f"{self._DO_API_BASE}/droplets/{droplet_id}",
                headers=headers,
                timeout=8,
            )
            r.raise_for_status()
            d = r.json().get("droplet", {})
            return {
                "vcpus":        d.get("vcpus", 1),
                "memory_gb":    round(d.get("memory", 1024) / 1024, 1),
                "server_count": 1,
            }
        except Exception as exc:
            print(f"[digitalocean] droplet specs fetch failed: {exc}", flush=True)
            return None

    def _fetch_bandwidth(self, droplet_id: str, start: int, end: int, headers: dict) -> float | None:
        try:
            resp = http.get(
                f"{self._DO_API_BASE}/monitoring/metrics/droplet/bandwidth",
                params={
                    "host_id":   droplet_id,
                    "interface": "public",
                    "direction": "outbound",
                    "start":     str(start),
                    "end":       str(end),
                },
                headers=headers,
                timeout=10,
            )
            resp.raise_for_status()
            results = resp.json().get("data", {}).get("result", [])
            if not results:
                return None

            all_values: list[float] = []
            for series in results:
                for v in series.get("values", []):
                    try:
                        if v[1] not in ("NaN", "Inf", "-Inf"):
                            all_values.append(float(v[1]))
                    except (ValueError, IndexError):
                        pass

            if not all_values:
                return None

            avg_bps  = sum(all_values) / len(all_values)
            avg_mbps = avg_bps / 1_000_000
            return avg_mbps

        except Exception as exc:
            print(f"[digitalocean] bandwidth fetch failed: {exc}", flush=True)
            return None

    def _fetch_memory(self, droplet_id: str, start: int, end: int, headers: dict) -> float | None:
        try:
            params = {"host_id": droplet_id, "start": str(start), "end": str(end)}

            def _avg_series(metric: str) -> float | None:
                r = http.get(
                    f"{self._DO_API_BASE}/monitoring/metrics/droplet/{metric}",
                    params=params, headers=headers, timeout=10,
                )
                r.raise_for_status()
                vals: list[float] = []
                for series in r.json().get("data", {}).get("result", []):
                    for v in series.get("values", []):
                        try:
                            if v[1] not in ("NaN", "Inf", "-Inf"):
                                vals.append(float(v[1]))
                        except (ValueError, IndexError):
                            pass
                return sum(vals) / len(vals) if vals else None

            total_bytes = _avg_series("memory_total")
            avail_bytes = _avg_series("memory_available")

            if total_bytes is None or avail_bytes is None or total_bytes == 0:
                return None

            return max(0.0, min(100.0, (1.0 - avail_bytes / total_bytes) * 100.0))

        except Exception as exc:
            print(f"[digitalocean] memory fetch failed: {exc}", flush=True)
            return None
