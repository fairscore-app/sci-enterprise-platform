"""
test_server.py — HTTP route tests for api/server.py

Uses FastAPI TestClient (Starlette's WSGI-wrapped async test runner).
_run_analysis is patched so no AI API calls are made.
JobManager + queue run for real (in-memory) so we test actual routing logic.
"""
import pytest
from unittest.mock import patch, AsyncMock, MagicMock
from fastapi.testclient import TestClient


# ── mock analysis result ──────────────────────────────────────────────────────

MOCK_RESULT = {
    "source_language": "python",
    "functions": [
        {
            "name":                   "merge_sort",
            "start_line":             1,
            "end_line":               10,
            "category":               "sorting",
            "recommended_language":   "C",
            "energy_savings_percent": 52.0,
            "reason":                 "SLE'17 sorting → C",
            "is_orchestrator":        False,
            "rewritten_code":         "",
            "compile_validated":      None,
            "compile_attempts":       0,
            "compile_error":          "",
        }
    ],
    "orchestrator_modifications": "",
    "rule_engine": {
        "coverage": 1.0,
        "matched":  ["merge_sort"],
        "unmatched": [],
    },
    "validation_summary": [],
    "no_api_key": False,
}


@pytest.fixture(scope="module")
def client():
    """TestClient with _run_analysis patched to avoid any AI call."""
    with patch("api.server._run_analysis", new_callable=AsyncMock, return_value=MOCK_RESULT):
        from api.server import app
        with TestClient(app) as c:
            yield c


# ── GET /health ───────────────────────────────────────────────────────────────

class TestHealth:
    def test_returns_200(self, client):
        r = client.get("/health")
        assert r.status_code == 200

    def test_body_has_status_ok(self, client):
        data = client.get("/health").json()
        assert data["status"] == "ok"

    def test_body_has_memory_key(self, client):
        data = client.get("/health").json()
        assert "memory" in data

    def test_body_has_queue_size(self, client):
        data = client.get("/health").json()
        assert "queue_size" in data
        assert isinstance(data["queue_size"], int)

    def test_body_has_classifier_key(self, client):
        data = client.get("/health").json()
        assert "classifier" in data


# ── POST /api/analyze ─────────────────────────────────────────────────────────

ANALYZE_PAYLOAD = {
    "code":     "def merge_sort(arr):\n    return sorted(arr)\n",
    "filename": "sort.py",
    "validate": False,
}


class TestAnalyze:
    def test_immediate_returns_200_or_202(self, client):
        r = client.post("/api/analyze", json=ANALYZE_PAYLOAD)
        assert r.status_code in (200, 202)

    def test_200_body_has_source_language(self, client):
        r = client.post("/api/analyze", json=ANALYZE_PAYLOAD)
        if r.status_code == 200:
            assert "source_language" in r.json()

    def test_200_body_has_functions_list(self, client):
        r = client.post("/api/analyze", json=ANALYZE_PAYLOAD)
        if r.status_code == 200:
            assert "functions" in r.json()
            assert isinstance(r.json()["functions"], list)

    def test_202_body_has_job_id(self, client):
        r = client.post("/api/analyze", json=ANALYZE_PAYLOAD)
        if r.status_code == 202:
            assert "job_id" in r.json()

    def test_202_body_has_position(self, client):
        r = client.post("/api/analyze", json=ANALYZE_PAYLOAD)
        if r.status_code == 202:
            assert "position" in r.json()

    def test_missing_code_returns_422(self, client):
        r = client.post("/api/analyze", json={"filename": "foo.py"})
        assert r.status_code == 422

    def test_queue_full_returns_503(self, client):
        from api.job_manager import QueueFullError
        with patch("api.server._job_manager") as mock_jm:
            mock_jm.submit = AsyncMock(side_effect=QueueFullError("queue is full"))
            r = client.post("/api/analyze", json=ANALYZE_PAYLOAD)
        assert r.status_code == 503

    def test_code_only_is_valid(self, client):
        r = client.post("/api/analyze", json={"code": "x = 1"})
        assert r.status_code in (200, 202)


# ── GET /api/jobs/{job_id} ────────────────────────────────────────────────────

class TestPollJob:
    def test_unknown_job_returns_404(self, client):
        r = client.get("/api/jobs/nonexistent-job-id-xyz")
        assert r.status_code == 404

    def test_404_body_has_detail(self, client):
        r = client.get("/api/jobs/nonexistent-job-id-xyz")
        assert "detail" in r.json()

    def test_queued_job_can_be_polled(self, client):
        # Submit a job that gets queued (202), then poll it
        # Both 200 and 202 from /analyze are valid here — just check poll works
        r = client.post("/api/analyze", json=ANALYZE_PAYLOAD)
        if r.status_code == 202:
            job_id = r.json()["job_id"]
            poll_r = client.get(f"/api/jobs/{job_id}")
            assert poll_r.status_code in (200, 202)
            data = poll_r.json()
            assert "status" in data


# ── POST /api/test ────────────────────────────────────────────────────────────

class TestTestSuite:
    TEST_PAYLOAD = {
        "functions": [
            {"name": "merge_sort", "file": "sort.py", "reason": "SLE'17 sorting"},
        ]
    }

    def test_no_provider_returns_503(self, client):
        from analyzer.ai_provider import AIProvider
        mock_provider = MagicMock(spec=AIProvider)
        mock_provider.available = False
        with patch("api.server._get_provider", return_value=mock_provider):
            r = client.post("/api/test", json=self.TEST_PAYLOAD)
        assert r.status_code == 503

    def test_with_provider_calls_complete(self, client):
        fake_response = '[{"function_name":"merge_sort","file":"sort.py","test_cases":[]}]'
        from analyzer.ai_provider import AIProvider
        mock_provider = MagicMock(spec=AIProvider)
        mock_provider.available = True
        mock_provider.complete.return_value = fake_response
        with patch("api.server._get_provider", return_value=mock_provider):
            r = client.post("/api/test", json=self.TEST_PAYLOAD)
        assert r.status_code == 200
        assert "results" in r.json()

    def test_empty_functions_list_accepted(self, client):
        from analyzer.ai_provider import AIProvider
        mock_provider = MagicMock(spec=AIProvider)
        mock_provider.available = True
        mock_provider.complete.return_value = "[]"
        with patch("api.server._get_provider", return_value=mock_provider):
            r = client.post("/api/test", json={"functions": []})
        assert r.status_code == 200


# ── provider factory ──────────────────────────────────────────────────────────

class TestGetProvider:
    def test_anthropic_is_default(self):
        import os
        from api.server import _get_provider
        from analyzer.ai_provider import AnthropicProvider
        env = {k: v for k, v in os.environ.items() if k != "AI_PROVIDER"}
        with patch.dict(os.environ, env, clear=True):
            provider = _get_provider()
        assert isinstance(provider, AnthropicProvider)

    def test_openai_provider_selected(self):
        import os
        from api.server import _get_provider
        from analyzer.ai_provider import OpenAIProvider
        with patch.dict(os.environ, {"AI_PROVIDER": "openai", "OPENAI_API_KEY": "sk-test"}):
            provider = _get_provider()
        assert isinstance(provider, OpenAIProvider)

    def test_ollama_provider_selected(self):
        import os
        from api.server import _get_provider
        from analyzer.ai_provider import OllamaProvider
        with patch.dict(os.environ, {"AI_PROVIDER": "ollama"}):
            provider = _get_provider()
        assert isinstance(provider, OllamaProvider)
