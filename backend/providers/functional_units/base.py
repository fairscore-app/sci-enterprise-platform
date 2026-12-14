"""
providers/functional_units/base.py
===================================
Abstract Base Class for all functional unit providers.

A functional unit is the denominator in the SCI formula:
    SCI = (E × I + M) / R
where R is the functional unit count per hour.

Implementations return None when they cannot provide a value for a given app,
allowing the SCI engine to walk a priority-ordered list and use the first
non-None result.
"""
from __future__ import annotations
from abc import ABC, abstractmethod


class FunctionalUnitProvider(ABC):
    """
    Provides the functional unit count (requests, builds, views…) per hour
    for a named application.

    Return None when:
      - This provider does not cover the given app
      - Credentials are not configured
      - The upstream API call fails

    The SCI engine walks a priority-ordered list of providers and uses the
    first non-None result.
    """

    @abstractmethod
    def get_units_per_hour(self, app_name: str, config: dict) -> float | None: ...

    @property
    def source_label(self) -> str:
        return self.__class__.__name__

    def health_check(self) -> bool:
        """Verify credentials and connectivity. Override in live providers."""
        return True
