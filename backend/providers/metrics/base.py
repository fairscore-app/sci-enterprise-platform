"""
providers/metrics/base.py
=========================
MetricsProvider ABC and its return-shape contract.
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from typing import NotRequired, TypedDict


class MetricsResult(TypedDict):
    """
    Guaranteed fields every MetricsProvider implementation must return
    (when it returns a result rather than None).
    Optional live server spec fields override static config when present.
    """
    cpu_utilization_percent:    float   # 0 – 100
    memory_utilization_percent: float   # 0 – 100
    network_egress_gbps:        float
    source:                     str     # e.g. "prometheus-live" | "static-config"
    timestamp:                  str     # ISO-8601
    # Live server specs — set by providers that can fetch real infrastructure data
    vcpus:        NotRequired[int]    # actual vCPU count from cloud API
    memory_gb:    NotRequired[float]  # actual RAM in GB from cloud API
    server_count: NotRequired[int]    # actual instance count from cloud API


class MetricsProvider(ABC):
    """
    Provides live CPU / memory / network metrics for a named application.

    Return None when the provider has no data — the SCI engine will then
    fall back to static config values.
    Implementors must return a MetricsResult (or None).
    """

    @abstractmethod
    def get_metrics(self, app_name: str) -> MetricsResult | None: ...

    def health_check(self) -> bool:
        """Verify credentials and connectivity. Override in live providers."""
        return True

    @property
    def source_label(self) -> str:
        return self.__class__.__name__
