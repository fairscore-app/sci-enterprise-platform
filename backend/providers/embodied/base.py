"""
providers/embodied/base.py
==========================
EmbodiedCarbonProvider ABC.
"""
from __future__ import annotations
from abc import ABC, abstractmethod


class EmbodiedCarbonProvider(ABC):
    """
    Provides allocated embodied carbon (gCO2eq) for a cloud instance type.

    Return None when the provider does not support the given cloud/instance
    combination, or when the upstream API call fails. The caller is responsible
    for falling back to a cached or estimated value.
    """

    @abstractmethod
    def get_embodied_carbon(
        self,
        provider: str,
        instance_type: str,
        cpu_utilization_percent: float = 50.0,
    ) -> float | None: ...

    def health_check(self) -> bool:
        """Verify connectivity. Override in providers that require auth."""
        return True

    @property
    def source_label(self) -> str:
        return self.__class__.__name__
