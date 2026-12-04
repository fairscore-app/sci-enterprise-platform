"""
providers/youtube.py
====================
YouTubeProvider — functional unit counts from YouTube Data API v3.

Returns streaming-hours per hour for apps with a youtube_channel_id in
their config.json.  Uses the public Data API (API key only, no OAuth needed).

Methodology
-----------
  1. Fetch the channel's uploads playlist to get the most recent 50 videos
  2. Sum their viewCount
  3. Estimate views/hr = total_views / (28 × 24)   [approximation]
  4. Multiply by avg_watch_duration_hours → streaming-hours/hr

Limitation: viewCount is lifetime total on each video, not last-28-day views.
For active channels with regular uploads this is a reasonable proxy.
The YouTube Analytics API (OAuth) would give exact windowed views.

Config fields (in app's config.json)
-------------------------------------
  youtube_channel_id              — UC... channel identifier (required)
  youtube_avg_watch_duration_hours — kWh coefficient anchor: average minutes
                                     a viewer watches per session, expressed
                                     in hours.  Default: 0.25 (15 min).
                                     Used to convert raw views → streaming-hours.
"""
from __future__ import annotations

import time

import requests as http

from .base import FunctionalUnitProvider

_DATA_API = "https://www.googleapis.com/youtube/v3"


class YouTubeProvider(FunctionalUnitProvider):
    """
    Returns streaming-hours/hr for apps that have youtube_channel_id set.
    Returns None for all other apps — falls through to ConfigEstimateProvider.
    """

    def __init__(self, api_key: str, cache_ttl: int = 3600) -> None:
        self._key       = api_key
        self._cache_ttl = cache_ttl
        self._cache: dict[str, tuple[float, float]] = {}

    @property
    def source_label(self) -> str:
        return "youtube-data-api"

    def get_units_per_hour(self, app_name: str, config: dict) -> float | None:
        if not self._key:
            return None

        channel_id = config.get("youtube_channel_id", "")
        if not channel_id:
            return None

        if app_name in self._cache:
            val, ts = self._cache[app_name]
            if time.time() - ts < self._cache_ttl:
                return val

        avg_watch_h: float = float(config.get("youtube_avg_watch_duration_hours", 0.25))

        try:
            views = self._fetch_recent_views(channel_id)
            if views is None:
                return None

            # views / 28d window → views/hr; then × avg watch duration → streaming-hr/hr
            streaming_hours_per_hr = (views * avg_watch_h) / (28 * 24)
            self._cache[app_name] = (streaming_hours_per_hr, time.time())
            print(
                f"[youtube] {app_name}: {views:,.0f} views on recent uploads "
                f"→ {streaming_hours_per_hr:,.1f} streaming-hr/hr",
                flush=True,
            )
            return streaming_hours_per_hr

        except Exception as exc:
            print(f"[youtube] {app_name} failed: {exc}", flush=True)
            return None

    # ── internals ────────────────────────────────────────────────────────────────

    def _get_uploads_playlist_id(self, channel_id: str) -> str | None:
        """Return the uploads playlist ID for a channel."""
        r = http.get(
            f"{_DATA_API}/channels",
            params={
                "part":  "contentDetails",
                "id":    channel_id,
                "key":   self._key,
            },
            timeout=8,
        )
        r.raise_for_status()
        items = r.json().get("items", [])
        if not items:
            print(f"[youtube] channel not found: {channel_id}", flush=True)
            return None
        return items[0]["contentDetails"]["relatedPlaylists"]["uploads"]

    def _fetch_recent_views(self, channel_id: str) -> float | None:
        """
        Fetch the 50 most recent videos from the channel and sum their view counts.
        Returns None if the channel is inaccessible.
        """
        playlist_id = self._get_uploads_playlist_id(channel_id)
        if not playlist_id:
            return None

        # get most recent 50 video IDs from uploads playlist
        r = http.get(
            f"{_DATA_API}/playlistItems",
            params={
                "part":       "contentDetails",
                "playlistId": playlist_id,
                "maxResults": 50,
                "key":        self._key,
            },
            timeout=8,
        )
        r.raise_for_status()
        video_ids = [
            item["contentDetails"]["videoId"]
            for item in r.json().get("items", [])
        ]

        if not video_ids:
            print(f"[youtube] no videos found for channel {channel_id}", flush=True)
            return 0.0

        # fetch view counts
        r2 = http.get(
            f"{_DATA_API}/videos",
            params={
                "part": "statistics",
                "id":   ",".join(video_ids),
                "key":  self._key,
            },
            timeout=8,
        )
        r2.raise_for_status()
        total_views = sum(
            float(item.get("statistics", {}).get("viewCount", 0))
            for item in r2.json().get("items", [])
        )
        return total_views
