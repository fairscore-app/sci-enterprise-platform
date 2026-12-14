"""
providers/metrics/null.py
=========================
NullMetricsProvider — Null Object pattern. Always returns None, so the SCI
engine falls back to static config values.
"""
from __future__ import annotations

from .base import MetricsProvider, MetricsResult


class NullMetricsProvider(MetricsProvider):
    """Always returns None — effectively disables live metrics (uses static config)."""

    @property
    def source_label(self) -> str:
        return "static-config"

    def get_metrics(self, app_name: str) -> MetricsResult | None:
        return None
