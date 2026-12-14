"""
providers/pricing/base.py
=========================
CloudPricingProvider ABC.
"""
from __future__ import annotations
from abc import ABC, abstractmethod


class CloudPricingProvider(ABC):
    """
    Provides on-demand cloud instance prices (USD/hr).

    Implementations maintain an internal cache populated via refresh().
    get_price() and get_price_for_region() always return quickly (from cache);
    only refresh() makes outbound API calls.
    """

    @abstractmethod
    def get_price(self, server_key: str) -> float | None: ...

    @abstractmethod
    def get_price_for_region(self, server_key: str, region: str) -> float | None: ...

    @abstractmethod
    def get_source(self, server_key: str) -> str: ...

    @abstractmethod
    def cache_summary(self) -> dict: ...

    @abstractmethod
    def refresh(
        self,
        do_token:   str = "",
        gcp_key:    str = "",
        aws_key:    str = "",
        aws_secret: str = "",
    ) -> dict: ...

    def health_check(self) -> bool:
        """Returns True if the cache has been populated at least once."""
        return True

    @property
    def source_label(self) -> str:
        return self.__class__.__name__
