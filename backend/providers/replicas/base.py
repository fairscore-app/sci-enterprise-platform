"""
providers/replicas/base.py
==========================
ReplicaProvider ABC.
"""
from __future__ import annotations
from abc import ABC, abstractmethod


class ReplicaProvider(ABC):
    """
    Provides the current live replica (pod) count for a named application.

    Return None to signal "use the static count from config".
    """

    @abstractmethod
    def get_replica_count(self, app_name: str) -> int | None: ...

    def health_check(self) -> bool:
        """Verify credentials and connectivity. Override in live providers."""
        return True

    @property
    def source_label(self) -> str:
        return self.__class__.__name__
