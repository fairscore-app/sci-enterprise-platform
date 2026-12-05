"""
test_memory_monitor.py — Unit tests for MemoryMonitor.

All psutil calls are mocked so tests run without real memory pressure.
"""
import pytest
from unittest.mock import MagicMock, patch
from api.memory_monitor import SystemMemoryMonitor


def _mock_vm(percent: float, total_mb: int = 2048):
    """Build a fake psutil virtual_memory() return value."""
    total     = total_mb * 1_048_576
    used      = int(total * percent / 100)
    available = total - used
    vm = MagicMock()
    vm.percent   = percent
    vm.total     = total
    vm.used      = used
    vm.available = available
    return vm


class TestSystemMemoryMonitor:

    # ── is_busy ───────────────────────────────────────────────────────────────

    def test_not_busy_when_below_threshold(self):
        monitor = SystemMemoryMonitor(threshold_pct=80)
        with patch("psutil.virtual_memory", return_value=_mock_vm(60)):
            assert monitor.is_busy() is False

    def test_not_busy_at_exact_threshold(self):
        # Strictly greater-than — equal is not busy
        monitor = SystemMemoryMonitor(threshold_pct=80)
        with patch("psutil.virtual_memory", return_value=_mock_vm(80)):
            assert monitor.is_busy() is False

    def test_busy_when_above_threshold(self):
        monitor = SystemMemoryMonitor(threshold_pct=80)
        with patch("psutil.virtual_memory", return_value=_mock_vm(85)):
            assert monitor.is_busy() is True

    def test_busy_at_100_percent(self):
        monitor = SystemMemoryMonitor(threshold_pct=80)
        with patch("psutil.virtual_memory", return_value=_mock_vm(100)):
            assert monitor.is_busy() is True

    def test_custom_threshold(self):
        monitor = SystemMemoryMonitor(threshold_pct=50)
        with patch("psutil.virtual_memory", return_value=_mock_vm(55)):
            assert monitor.is_busy() is True
        with patch("psutil.virtual_memory", return_value=_mock_vm(45)):
            assert monitor.is_busy() is False

    # ── stats ─────────────────────────────────────────────────────────────────

    def test_stats_structure(self):
        monitor = SystemMemoryMonitor(threshold_pct=80)
        with patch("psutil.virtual_memory", return_value=_mock_vm(60, total_mb=2048)):
            s = monitor.stats()
        assert set(s.keys()) == {"total_mb", "used_mb", "available_mb", "percent", "threshold_pct", "is_busy"}

    def test_stats_values_are_correct(self):
        monitor = SystemMemoryMonitor(threshold_pct=80)
        with patch("psutil.virtual_memory", return_value=_mock_vm(60, total_mb=2048)):
            s = monitor.stats()
        assert s["total_mb"]      == 2048
        assert s["percent"]       == 60
        assert s["threshold_pct"] == 80
        assert s["is_busy"]       is False
        assert abs((s["used_mb"] + s["available_mb"]) - s["total_mb"]) <= 1

    def test_stats_is_busy_true_when_over_threshold(self):
        monitor = SystemMemoryMonitor(threshold_pct=80)
        with patch("psutil.virtual_memory", return_value=_mock_vm(90)):
            s = monitor.stats()
        assert s["is_busy"] is True

    # ── env var default ───────────────────────────────────────────────────────

    def test_default_threshold_from_env(self, monkeypatch):
        monkeypatch.setenv("MAX_MEMORY_PCT", "70")
        monitor = SystemMemoryMonitor()
        assert monitor.threshold_pct == 70.0
