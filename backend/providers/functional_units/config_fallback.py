"""
providers/functional_units/config_fallback.py
==============================================
ConfigFallbackProvider — static fallback from the app's config.json.

Always returns a value — acts as the last-resort provider in the
priority list so the SCI engine always has a functional unit count.
Mirrors the role of StaticFallbackProvider in the grid provider stack.
"""
from __future__ import annotations

from .base import FunctionalUnitProvider


class ConfigFallbackProvider(FunctionalUnitProvider):

    @property
    def source_label(self) -> str:
        return "config-fallback"

    def get_units_per_hour(self, app_name: str, config: dict) -> float | None:
        return float(config.get("functional_unit", {}).get("average_per_hour", 1000))
