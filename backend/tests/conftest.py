"""
Shared pytest fixtures for all provider tests.
All fixtures mock external I/O so tests run offline and fast.
"""
import pytest


# ── Reusable API response builders ────────────────────────────────────────────

def make_response(json_data, status_code=200, ok=True):
    """Return a mock requests.Response-like object."""
    m = type("MockResp", (), {})()
    m.status_code = status_code
    m.ok          = ok
    m.json        = lambda: json_data
    m.raise_for_status = (lambda: None) if ok else (lambda: (_ for _ in ()).throw(Exception(f"HTTP {status_code}")))
    return m


def err_response(status_code=500):
    return make_response({}, status_code=status_code, ok=False)
