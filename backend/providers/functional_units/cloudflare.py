"""
providers/functional_units/cloudflare.py
=========================================
CloudflareFunctionalUnitProvider — 28-day rolling average requests/hour
from the Cloudflare GraphQL Analytics API.

App configs opt in via ``cf_zone_id`` field in their config.json.
Requires CF_API_TOKEN env var (Zone Analytics Read scope).
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone

import requests as http

from .base import FunctionalUnitProvider

# Resource ID read from env var so it never appears in committed config files.
# Apps opt in via "cf_live": true in their config.json.
_CF_ZONE_ID = os.environ.get("CF_ZONE_ID", "")


class CloudflareFunctionalUnitProvider(FunctionalUnitProvider):

    _GRAPHQL_URL = "https://api.cloudflare.com/client/v4/graphql"

    def __init__(self, api_token: str, cache_ttl: int = 3600) -> None:
        self._token     = api_token
        self._cache_ttl = cache_ttl
        self._cache: dict[str, tuple[float, float]] = {}

    @property
    def source_label(self) -> str:
        return "cloudflare-live"

    def health_check(self) -> bool:
        return bool(self._token)

    def get_units_per_hour(self, app_name: str, config: dict) -> float | None:
        if not self._token:
            return None

        zone_id = _CF_ZONE_ID if config.get("cf_live") else config.get("cf_zone_id")
        if not zone_id:
            return None

        if app_name in self._cache:
            val, ts = self._cache[app_name]
            if time.time() - ts < self._cache_ttl:
                return val

        try:
            now   = datetime.now(timezone.utc)
            since = (now - timedelta(days=28)).strftime("%Y-%m-%d")
            until = now.strftime("%Y-%m-%d")

            # httpRequests1dGroups is the stable daily-aggregated dataset.
            query = """
            query($zoneTag: String!, $since: String!, $until: String!) {
              viewer {
                zones(filter: { zoneTag: $zoneTag }) {
                  httpRequests1dGroups(
                    filter: { date_geq: $since, date_lt: $until }
                    limit: 30
                    orderBy: [date_ASC]
                  ) {
                    sum { requests pageViews }
                    dimensions { date }
                  }
                }
              }
            }
            """

            resp = http.post(
                self._GRAPHQL_URL,
                json={
                    "query":     query,
                    "variables": {"zoneTag": zone_id, "since": since, "until": until},
                },
                headers={
                    "Authorization": f"Bearer {self._token}",
                    "Content-Type":  "application/json",
                },
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()

            cf_errors = data.get("errors")
            if cf_errors:
                print(f"[cloudflare] {app_name}: API errors: {cf_errors}", flush=True)
                return None

            cf_data = data.get("data") or {}
            zones   = cf_data.get("viewer", {}).get("zones", [])
            if not zones:
                print(f"[cloudflare] {app_name}: no zones returned (data={cf_data})", flush=True)
                return None

            groups            = zones[0].get("httpRequests1dGroups", [])
            total_requests    = sum(g.get("sum", {}).get("requests", 0) for g in groups)
            days_covered      = len(groups) or 28
            requests_per_hour = total_requests / (days_covered * 24)

            self._cache[app_name] = (requests_per_hour, time.time())
            print(
                f"[cloudflare] {app_name}: {total_requests} requests/{days_covered}d "
                f"→ {requests_per_hour:.2f}/hr",
                flush=True,
            )
            return requests_per_hour

        except Exception as exc:
            print(f"[cloudflare] {app_name} query failed: {exc}", flush=True)
            return None
