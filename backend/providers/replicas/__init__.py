"""providers/replicas — Kubernetes replica count providers."""
from .base import ReplicaProvider
from .kubernetes import KubernetesProvider
from .null import NullReplicaProvider

__all__ = [
    "ReplicaProvider",
    "KubernetesProvider",
    "NullReplicaProvider",
]
