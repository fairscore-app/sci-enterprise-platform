"""
providers/utilities/cache_store.py
===================================
CacheStore — shared disk-persisted cache for provider data.

Both EIAGridIntensityProvider and HistoricalTimeshiftingProvider write through
this store so their caches survive container restarts.

Design
------
- Namespaced: {"eia_grid": {...}, "hist_shifting": {...}} — one file, no collisions.
- Atomic writes: write to .tmp then os.replace() — no corrupt reads on crash.
- Thread-safe: single Lock around writes (each Gunicorn worker has its own process
  and its own in-memory cache; disk is the shared persistent layer).
- Load on __init__: disk data is immediately available to callers before any API hit.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path


class CacheStore:
    def __init__(self, path: str) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()
        self._data = self._load()

    def get(self, namespace: str, key: str):
        return self._data.get(namespace, {}).get(key)

    def set(self, namespace: str, key: str, value) -> None:
        with self._lock:
            self._data.setdefault(namespace, {})[key] = value
            self._save()

    def _load(self) -> dict:
        try:
            return json.loads(self._path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data), encoding="utf-8")
        tmp.replace(self._path)
