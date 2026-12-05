"""
job_manager.py — Orchestrates memory gating, queuing, and processing.

JobManager is the single entry point for the API layer. It decides whether a
request is processed immediately or queued, and runs the background worker
that drains the queue.
"""
from __future__ import annotations
import asyncio
import logging
import os
import uuid
from typing import Awaitable, Callable, Optional

from .job_queue import JobQueue, JobStatus
from .memory_monitor import MemoryMonitor

log = logging.getLogger(__name__)


class QueueFullError(Exception):
    """Raised when a job is submitted but the queue is at capacity."""


class JobManager:
    """
    Coordinates the memory monitor, job queue, and processor.

    processor — async callable(payload: dict) -> dict
        Injected so JobManager stays decoupled from AIAnalyzer and is easy
        to test with a simple mock.
    """

    def __init__(
        self,
        queue:       JobQueue,
        monitor:     MemoryMonitor,
        processor:   Callable[[dict], Awaitable[dict]],
        ttl_seconds: float | None = None,
    ) -> None:
        self._queue     = queue
        self._monitor   = monitor
        self._processor = processor
        self._ttl       = float(
            ttl_seconds if ttl_seconds is not None
            else os.environ.get("JOB_TTL_SECONDS", 600)
        )
        self._worker_task:  Optional[asyncio.Task] = None
        self._cleanup_task: Optional[asyncio.Task] = None

    # ── lifecycle ─────────────────────────────────────────────────────────────

    async def start(self) -> None:
        """Start background worker and TTL cleanup. Call on app startup."""
        self._worker_task  = asyncio.create_task(self._worker_loop(),  name="job-worker")
        self._cleanup_task = asyncio.create_task(self._cleanup_loop(), name="job-cleanup")
        log.info("JobManager started (ttl=%.0fs)", self._ttl)

    async def stop(self) -> None:
        """Cancel background tasks. Call on app shutdown."""
        for task in (self._worker_task, self._cleanup_task):
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        log.info("JobManager stopped")

    # ── public API ────────────────────────────────────────────────────────────

    async def submit(self, payload: dict) -> dict:
        """
        Submit a job for processing.

        Returns one of:
          {"immediate": True,  "result": <dict>}
          {"immediate": False, "job_id": <str>, "position": <int>, "status": "pending"}

        Raises QueueFullError when the queue is at capacity.
        """
        if not self._monitor.is_busy():
            log.info("Memory free — processing request immediately")
            result = await self._processor(payload)
            return {"immediate": True, "result": result}

        if self._queue.is_full():
            log.warning("Memory busy and queue full — rejecting request")
            raise QueueFullError("Queue is full — please try again later")

        job_id   = str(uuid.uuid4())
        position = await self._queue.enqueue(job_id, payload)
        log.info("Job %s queued at position %d", job_id, position)
        return {
            "immediate": False,
            "job_id":    job_id,
            "position":  position,
            "status":    "pending",
        }

    def poll(self, job_id: str) -> Optional[dict]:
        """
        Return the current status of a queued job.

        DONE / FAILED jobs are consumed (deleted) on this call — the client
        reading the result is the signal to clean up immediately.
        Returns None if the job is unknown (expired or never existed).
        """
        job = self._queue.get(job_id)
        if job is None:
            return None

        if job.status == JobStatus.DONE:
            self._queue.consume(job_id)
            return {"status": "done", "result": job.result}

        if job.status == JobStatus.FAILED:
            self._queue.consume(job_id)
            return {"status": "failed", "error": job.error}

        return {
            "status":   job.status.value,
            "position": job.position,
        }

    def memory_stats(self) -> dict:
        """Expose current memory metrics for the /health endpoint."""
        return self._monitor.stats()

    # ── background loops ──────────────────────────────────────────────────────

    async def _worker_loop(self) -> None:
        log.info("Job worker started")
        while True:
            try:
                job = await self._queue.next()
                log.info("Processing job %s", job.job_id)
                try:
                    result = await self._processor(job.payload)
                    self._queue.mark_done(job.job_id, result)
                    log.info("Job %s completed", job.job_id)
                except Exception as exc:
                    self._queue.mark_failed(job.job_id, str(exc))
                    log.error("Job %s failed: %s", job.job_id, exc)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.exception("Worker loop unexpected error: %s", exc)

    async def _cleanup_loop(self) -> None:
        log.info("Cleanup loop started (interval=60s, ttl=%.0fs)", self._ttl)
        while True:
            try:
                await asyncio.sleep(60)
                removed = self._queue.cleanup_expired(self._ttl)
                if removed:
                    log.info("Cleaned up %d expired job(s)", removed)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.exception("Cleanup loop unexpected error: %s", exc)
