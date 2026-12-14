"""
providers/metrics/composite.py
===============================
CompositeMetricsProvider — Composite pattern. Tries each provider in priority
order and returns the first non-None result.
"""
from __future__ import annotations

from .base import MetricsProvider, MetricsResult


class CompositeMetricsProvider(MetricsProvider):
    """
    Tries each provider in order and returns the first non-None result.
    Allows Prometheus (k8s apps) and DigitalOcean (DO apps) to coexist
    under the single MetricsProvider interface.
    """

    def __init__(self, providers: list[MetricsProvider]) -> None:
        self._providers = providers

    @property
    def source_label(self) -> str:
        return "composite"

    def get_metrics(self, app_name: str) -> MetricsResult | None:
        for p in self._providers:
            result = p.get_metrics(app_name)
            if result is not None:
                return result
        return None
