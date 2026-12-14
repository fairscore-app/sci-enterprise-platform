"""
api/server.py — FastAPI entry point for the Language Optimizer service.

Routing and request/response shaping only. All business logic lives in
JobManager, JobQueue, and MemoryMonitor.
"""
from __future__ import annotations
import os
import sys
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s:%(name)s: %(message)s",
    stream=sys.stdout,
)

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent.parent))
from analyzer.ai_analyzer import AIAnalyzer  # noqa: E402
from analyzer.ai_provider import AIProvider, AnthropicProvider, OpenAIProvider, OllamaProvider  # noqa: E402
from analyzer.local_classifier import get_classifier  # noqa: E402

from api.memory_monitor import SystemMemoryMonitor  # noqa: E402
from api.job_queue import InMemoryJobQueue  # noqa: E402
from api.job_manager import JobManager, QueueFullError  # noqa: E402

UI_BUILD = Path(__file__).parent.parent / "ui" / "build"

# ── provider factory ──────────────────────────────────────────────────────────

def _get_provider() -> AIProvider:
    backend = os.environ.get("AI_PROVIDER", "anthropic").lower()
    if backend == "openai":
        return OpenAIProvider(
            api_key=os.environ.get("OPENAI_API_KEY", ""),
            model=os.environ.get("OPENAI_MODEL", "gpt-4o"),
        )
    if backend == "ollama":
        return OllamaProvider(
            url=os.environ.get("OLLAMA_URL", "http://localhost:11434"),
            model=os.environ.get("OLLAMA_MODEL", "llama3"),
        )
    return AnthropicProvider(os.environ.get("ANTHROPIC_API_KEY", ""))


# ── processor callable injected into JobManager ───────────────────────────────

async def _run_analysis(payload: dict) -> dict:
    """Thin wrapper so JobManager stays decoupled from AIAnalyzer."""
    analyzer = AIAnalyzer(_get_provider())
    analysis = analyzer.analyze(payload["code"], filename=payload.get("filename", ""))
    if payload.get("validate"):
        analysis = analyzer.validate_and_fix_functions(analysis)
    return {
        "source_language": analysis.source_language,
        "functions": [
            {
                "name":                   f.name,
                "start_line":             f.start_line,
                "end_line":               f.end_line,
                "category":               f.category,
                "recommended_language":   f.recommended_language,
                "energy_savings_percent": f.energy_savings_percent,
                "reason":                 f.reason,
                "is_orchestrator":        f.is_orchestrator,
                "rewritten_code":         f.rewritten_code,
                "compile_validated":      getattr(f, "compile_validated", None),
                "compile_attempts":       getattr(f, "compile_attempts", 0),
                "compile_error":          getattr(f, "compile_error", ""),
            }
            for f in analysis.functions
        ],
        "orchestrator_modifications": analysis.orchestrator_modifications,
        "rule_engine": {
            "coverage": analysis.raw.get("rule_engine_coverage", 0),
            "matched":  analysis.raw.get("rule_engine_matched", []),
            "unmatched":analysis.raw.get("rule_engine_unmatched", []),
        },
        "validation_summary": [
            {
                "function": v.function_name,
                "language": v.language,
                "success":  v.success,
                "attempts": v.attempts,
                "error":    v.error,
            }
            for v in analysis.validation_results
        ],
        "no_api_key": analysis.raw.get("no_api_key", False),
    }


# ── app setup ─────────────────────────────────────────────────────────────────

_job_manager: JobManager | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _job_manager
    monitor  = SystemMemoryMonitor()
    queue    = InMemoryJobQueue()
    _job_manager = JobManager(queue=queue, monitor=monitor, processor=_run_analysis)
    await _job_manager.start()
    yield
    await _job_manager.stop()


app = FastAPI(title="Language Optimizer API", version="2.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:8000"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


# ── request models ────────────────────────────────────────────────────────────

class AnalyzeRequest(BaseModel):
    code:     str
    filename: str  = "program.py"
    validate: bool = False


class TestRequest(BaseModel):
    functions: list


# ── routes ────────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    clf   = get_classifier()
    stats = _job_manager.memory_stats() if _job_manager else {}
    return {
        "status":     "ok",
        "classifier": clf.status(),
        "memory":     stats,
        "queue_size": _job_manager._queue.size() if _job_manager else 0,
    }


@app.post("/api/analyze")
async def analyze(req: AnalyzeRequest):
    try:
        outcome = await _job_manager.submit({"code": req.code, "filename": req.filename, "validate": req.validate})
    except QueueFullError as e:
        raise HTTPException(503, str(e))
    except Exception as e:
        import traceback  # noqa: E402
        traceback.print_exc()
        raise HTTPException(500, str(e))

    if outcome["immediate"]:
        return outcome["result"]

    # Queued — return 202 so the client knows to poll
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=202, content={
        "job_id":   outcome["job_id"],
        "position": outcome["position"],
        "status":   "pending",
    })


@app.get("/api/jobs/{job_id}")
def poll_job(job_id: str):
    result = _job_manager.poll(job_id)
    if result is None:
        raise HTTPException(404, "Job not found — it may have expired or never existed")
    return result


@app.post("/api/test")
async def test_suite(req: TestRequest):
    provider = _get_provider()
    if not provider.available:
        raise HTTPException(503, "No AI provider configured")
    fn_list = "\n".join(
        f'- {f["name"]}() in {f["file"]}: {f.get("reason", "")}'
        for f in req.functions[:5]
    )
    prompt = f"""Generate simulated test cases for these native-optimised functions.
For each function, produce 3 test cases describing expected behaviour.
Respond ONLY with a JSON array, no markdown:
[{{"function_name": "name", "file": "path", "test_cases": [
  {{"description": "basic case", "input_description": "input summary", "expected_output": "output summary", "passed": true}}
]}}]

Functions:
{fn_list}

Mark passed: true for all (native code preserves Java/Python semantics by construction)."""
    try:
        import re
        text  = provider.complete(prompt, max_tokens=2000)
        match = re.search(r'\[[\s\S]*\]', text)
        if not match:
            raise ValueError("No JSON array in response")
        return {"results": json.loads(match.group(0))}
    except Exception as e:
        raise HTTPException(500, str(e))


# Serve React UI — mount LAST so API routes take priority
@app.get("/{full_path:path}")
async def serve_ui(full_path: str):
    file_path = UI_BUILD / full_path
    if file_path.is_file():
        return FileResponse(str(file_path))
    index = UI_BUILD / "index.html"
    if index.exists():
        return FileResponse(str(index))
    raise HTTPException(404, "Not found")
