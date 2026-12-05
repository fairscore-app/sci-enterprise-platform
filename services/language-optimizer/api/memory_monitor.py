"""
memory_monitor.py — Memory threshold checker.

Abstracts system memory reading so tests can inject a mock without
touching psutil. SystemMemoryMonitor is the only production implementation.
"""
from __future__ import annotations
import os
from abc import ABC, abstractmethod
import psutil


class MemoryMonitor(ABC):
    """Check whether the host is too memory-constrained to accept new work."""

    @abstractmethod
    def is_busy(self) -> bool:
        """Return True when memory usage exceeds the configured threshold."""

    @abstractmethod
    def stats(self) -> dict:
        """Return a snapshot of current memory metrics."""


class SystemMemoryMonitor(MemoryMonitor):
    """Reads real system RAM via psutil."""

    def __init__(self, threshold_pct: float | None = None) -> None:
        self.threshold_pct = float(
            threshold_pct if threshold_pct is not None
            else os.environ.get("MAX_MEMORY_PCT", 80)
        )

    def is_busy(self) -> bool:
        return psutil.virtual_memory().percent > self.threshold_pct

    def stats(self) -> dict:
        vm = psutil.virtual_memory()
        return {
            "total_mb":      vm.total      // 1_048_576,
            "used_mb":       vm.used       // 1_048_576,
            "available_mb":  vm.available  // 1_048_576,
            "percent":       vm.percent,
            "threshold_pct": self.threshold_pct,
            "is_busy":       self.is_busy(),
        }
