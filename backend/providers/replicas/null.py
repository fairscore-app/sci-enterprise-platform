"""
providers/replicas/null.py
==========================
NullReplicaProvider — Null Object pattern. Always returns None so the SCI
engine falls back to the static replica count from config.
"""
from __future__ import annotations

from .base import ReplicaProvider


class NullReplicaProvider(ReplicaProvider):
    """Always returns None — the SCI engine falls back to the static config count."""

    def get_replica_count(self, app_name: str) -> int | None:
        return None
