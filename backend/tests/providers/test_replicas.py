"""
Tests for providers/replicas/ — Kubernetes and Null replica providers.
Subprocess calls are mocked.
"""
from unittest.mock import MagicMock, patch

import pytest

from providers.replicas.base import ReplicaProvider
from providers.replicas.null import NullReplicaProvider
from providers.replicas.kubernetes import KubernetesProvider


# ── ReplicaProvider ABC ───────────────────────────────────────────────────────

class TestReplicaProviderABC:
    def test_cannot_instantiate_without_get_replica_count(self):
        with pytest.raises(TypeError):
            ReplicaProvider()

    def test_concrete_subclass_defaults(self):
        class My(ReplicaProvider):
            def get_replica_count(self, app_name):
                return 3

        p = My()
        assert p.health_check() is True
        assert isinstance(p.source_label, str)


# ── NullReplicaProvider ───────────────────────────────────────────────────────

class TestNullReplicaProvider:
    def test_always_returns_none(self):
        p = NullReplicaProvider()
        assert p.get_replica_count("any-app") is None
        assert p.get_replica_count("") is None

    def test_health_check(self):
        assert NullReplicaProvider().health_check() is True


# ── KubernetesProvider ────────────────────────────────────────────────────────

class TestKubernetesProvider:
    def _make(self, kubeconfig="~/.kube/config", deployments=None):
        return KubernetesProvider(
            kubectl_path = "kubectl",
            kubeconfig   = kubeconfig,
            deployments  = deployments or {"myapp": "myapp-deployment"},
            namespace    = "default",
        )

    def test_no_kubeconfig_returns_none(self):
        p = self._make(kubeconfig="")
        assert p.get_replica_count("myapp") is None

    def test_unknown_app_returns_none(self):
        p = self._make()
        assert p.get_replica_count("unknown-app") is None

    def test_successful_kubectl(self):
        p = self._make()
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "3"

        with patch("providers.replicas.kubernetes.subprocess.run", return_value=mock_result):
            count = p.get_replica_count("myapp")

        assert count == 3

    def test_kubectl_failure_returns_none(self):
        p = self._make()
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stdout = ""

        with patch("providers.replicas.kubernetes.subprocess.run", return_value=mock_result):
            assert p.get_replica_count("myapp") is None

    def test_kubectl_exception_returns_none(self):
        p = self._make()
        with patch("providers.replicas.kubernetes.subprocess.run", side_effect=Exception("timeout")):
            assert p.get_replica_count("myapp") is None

    def test_cache_hit(self):
        p = self._make()
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "2"

        with patch("providers.replicas.kubernetes.subprocess.run", return_value=mock_result) as mock_run:
            p.get_replica_count("myapp")
            p.get_replica_count("myapp")

        assert mock_run.call_count == 1  # second call served from cache

    def test_health_check_true_with_kubeconfig(self):
        assert self._make().health_check() is True

    def test_health_check_false_without_kubeconfig(self):
        assert self._make(kubeconfig="").health_check() is False

    def test_empty_stdout_returns_none(self):
        p = self._make()
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = ""

        with patch("providers.replicas.kubernetes.subprocess.run", return_value=mock_result):
            assert p.get_replica_count("myapp") is None
