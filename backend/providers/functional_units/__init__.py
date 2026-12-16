"""
providers/functional_units/
============================
Functional unit providers package.

The SCI engine walks a priority-ordered list of providers and uses the first
non-None result:

    ADOProvider → CloudflareFunctionalUnitProvider → YouTubeProvider
    → GA4Provider → ConfigFallbackProvider

Adding a new provider
---------------------
  1. Create a new module in this folder.
  2. Subclass FunctionalUnitProvider and implement get_units_per_hour().
  3. Register it in providers/__init__.py → build_providers().
"""
from .base             import FunctionalUnitProvider
from .ado              import ADOProvider
from .cloudflare       import CloudflareFunctionalUnitProvider
from .config_fallback  import ConfigFallbackProvider
from .ga4              import GA4Provider
from .youtube          import YouTubeProvider

__all__ = [
    "FunctionalUnitProvider",
    "ADOProvider",
    "CloudflareFunctionalUnitProvider",
    "ConfigFallbackProvider",
    "GA4Provider",
    "YouTubeProvider",
]
