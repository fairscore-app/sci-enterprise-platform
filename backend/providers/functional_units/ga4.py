"""
providers/functional_units/ga4.py
==================================
GA4Provider — live page views from Google Analytics 4.

Returns the 28-day rolling average page views per hour for apps that have a
``ga_page_title`` field in their config.json. Uses the Google Analytics
Data API v1beta with a service account (GOOGLE_APPLICATION_CREDENTIALS).
"""
from __future__ import annotations

import time

from .base import FunctionalUnitProvider


class GA4Provider(FunctionalUnitProvider):

    def __init__(self, property_id: str, cache_ttl: int = 3600) -> None:
        self._property_id = property_id
        self._cache_ttl   = cache_ttl
        self._cache: dict[str, tuple[float, float]] = {}

    @property
    def source_label(self) -> str:
        return "google-analytics-live"

    def health_check(self) -> bool:
        return bool(self._property_id)

    def get_units_per_hour(self, app_name: str, config: dict) -> float | None:
        if not self._property_id:
            return None

        page_title = config.get("ga_page_title")
        if not page_title:
            return None

        if app_name in self._cache:
            val, ts = self._cache[app_name]
            if time.time() - ts < self._cache_ttl:
                return val

        try:
            from google.analytics.data_v1beta import BetaAnalyticsDataClient
            from google.analytics.data_v1beta.types import (
                DateRange, Dimension, Filter, FilterExpression, Metric,
                RunReportRequest,
            )

            client   = BetaAnalyticsDataClient()
            response = client.run_report(RunReportRequest(
                property    = f"properties/{self._property_id}",
                date_ranges = [DateRange(start_date="28daysAgo", end_date="today")],
                metrics     = [Metric(name="screenPageViews")],
                dimensions  = [Dimension(name="pageTitle")],
                dimension_filter = FilterExpression(filter=Filter(
                    field_name    = "pageTitle",
                    string_filter = Filter.StringFilter(
                        match_type     = Filter.StringFilter.MatchType.CONTAINS,
                        value          = page_title,
                        case_sensitive = False,
                    ),
                )),
            ))

            total_views    = sum(int(row.metric_values[0].value) for row in response.rows)
            views_per_hour = total_views / (28 * 24)
            self._cache[app_name] = (views_per_hour, time.time())
            print(
                f"[ga4] {app_name}: {total_views} views/28d "
                f"→ {views_per_hour:.2f}/hr (pattern='{page_title}')",
                flush=True,
            )
            return views_per_hour

        except Exception as exc:
            print(f"[ga4] {app_name} query failed: {exc}", flush=True)
            return None
