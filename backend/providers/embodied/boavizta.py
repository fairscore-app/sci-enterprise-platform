"""
providers/embodied/boavizta.py
==============================
BoaviztaProvider — embodied carbon from the Boavizta public API.

Used for custom-submitted apps (/api/sci/custom) where the user specifies
a cloud provider and instance type. Falls back to None on any failure so
the caller can use a cached or estimated value.

API docs: https://api.boavizta.org/docs
"""
from __future__ import annotations

import requests

from .base import EmbodiedCarbonProvider

_BOAVIZTA_BASE = "https://api.boavizta.org"
_TIMEOUT       = 8

_VENDOR_MAP: dict[str, str] = {
    "AWS":    "aws",
    "Azure":  "azure",
    "GCP":    "gcp",
    "Google": "gcp",
}


class BoaviztaProvider(EmbodiedCarbonProvider):
    """
    Fetches allocated embodied carbon (gCO2eq) for a cloud instance,
    amortised over a 4-year lifespan (Boavizta default).

    Returns None for unsupported providers (DigitalOcean, On-Premises,
    vSphere…), unknown instance types, or API failures.
    """

    @property
    def source_label(self) -> str:
        return "boavizta"

    def get_embodied_carbon(
        self,
        provider: str,
        instance_type: str,
        cpu_utilization_percent: float = 50.0,
    ) -> float | None:
        vendor = _VENDOR_MAP.get(provider)
        if not vendor:
            return None

        try:
            resp = requests.get(
                f"{_BOAVIZTA_BASE}/v1/cloud/instance",
                params={
                    "provider":               vendor,
                    "instance_type":          instance_type,
                    "usage[time_workload]":   cpu_utilization_percent,
                    "verbose":                "false",
                },
                timeout=_TIMEOUT,
            )
            if not resp.ok:
                return None

            data = resp.json()
            kg = (
                data.get("impacts", {})
                    .get("gwp", {})
                    .get("embedded", {})
                    .get("value")
            )
            if kg is None:
                return None

            return float(kg) * 1000  # kg → g

        except Exception:
            return None
