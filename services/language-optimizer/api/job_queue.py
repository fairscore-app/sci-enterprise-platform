"""
job_queue.py — Job storage and queuing abstractions.

JobQueue is the interface. InMemoryJobQueue is the production implementation
for a single-server deployment. RedisJobQueue is a stub for future horizontal
scaling.
"""
from __future__ import annotations
import asyncio
import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE    = "done"
    FAILED  = "failed"


@dataclass
class Job:
    job_id:       str
    payload:      dict
    status:       JobStatus      = JobStatus.PENDING
    result:       Optional[dict] = None
    error:        Optional[str]  = None
    position:     int            = 0
    created_at:   float          = field(default_factory=time.monotonic)
    completed_at: Optional[float] = None


class JobQueue(ABC):
    """Storage and ordering contract for async jobs."""

    @abstractmethod
    async def enqueue(self, job_id: str, payload: dict) -> int:
        """Add a job. Returns its 1-based queue position."""

    @abstractmethod
    async def next(self) -> Job:
        """Block until a PENDING job is available; returns it marked RUNNING."""

    @abstractmethod
    def get(self, job_id: str) -> Optional[Job]:
        """Return the Job or None if unknown or already consumed."""

    @abstractmethod
    def consume(self, job_id: str) -> Optional[Job]:
        """Return the DONE/FAILED job and immediately remove it from storage."""

    @abstractmethod
    def mark_done(self, job_id: str, result: dict) -> None:
        """Mark a running job as DONE with its result."""

    @abstractmethod
    def mark_failed(self, job_id: str, error: str) -> None:
        """Mark a running job as FAILED with an error message."""

    @abstractmethod
    def size(self) -> int:
        """Number of jobs currently PENDING or RUNNING."""

    @abstractmethod
    def is_full(self) -> bool:
        """True when no more jobs can be accepted."""

    @abstractmethod
    def cleanup_expired(self, ttl_seconds: float) -> int:
        """Remove jobs older than ttl_seconds. Returns count removed."""


class InMemoryJobQueue(JobQueue):
    """
    Single-process asyncio queue backed by an in-memory dict.
    Safe for one Uvicorn worker. Use RedisJobQueue for multi-process deploys.
    """

    def __init__(self, max_size: int | None = None) -> None:
        self._max_size: int = int(
            max_size if max_size is not None
            else os.environ.get("MAX_QUEUE_SIZE", 10)
        )
        self._jobs:  dict[str, Job]    = {}
        self._queue: asyncio.Queue[str] = asyncio.Queue()

    # ── write ─────────────────────────────────────────────────────────────────

    async def enqueue(self, job_id: str, payload: dict) -> int:
        position = self._queue.qsize() + 1
        job = Job(job_id=job_id, payload=payload, position=position)
        self._jobs[job_id] = job
        await self._queue.put(job_id)
        return position

    async def next(self) -> Job:
        while True:
            job_id = await self._queue.get()
            job = self._jobs.get(job_id)
            if job and job.status == JobStatus.PENDING:
                job.status = JobStatus.RUNNING
                return job
            # Job was cleaned up (TTL expired) — skip silently

    def mark_done(self, job_id: str, result: dict) -> None:
        job = self._jobs.get(job_id)
        if job:
            job.status       = JobStatus.DONE
            job.result       = result
            job.completed_at = time.monotonic()

    def mark_failed(self, job_id: str, error: str) -> None:
        job = self._jobs.get(job_id)
        if job:
            job.status       = JobStatus.FAILED
            job.error        = error
            job.completed_at = time.monotonic()

    # ── read / consume ────────────────────────────────────────────────────────

    def get(self, job_id: str) -> Optional[Job]:
        return self._jobs.get(job_id)

    def consume(self, job_id: str) -> Optional[Job]:
        return self._jobs.pop(job_id, None)

    # ── capacity ──────────────────────────────────────────────────────────────

    def size(self) -> int:
        return sum(
            1 for j in self._jobs.values()
            if j.status in (JobStatus.PENDING, JobStatus.RUNNING)
        )

    def is_full(self) -> bool:
        return self.size() >= self._max_size

    # ── maintenance ───────────────────────────────────────────────────────────

    def cleanup_expired(self, ttl_seconds: float = 600) -> int:
        now     = time.monotonic()
        expired = [
            jid for jid, job in self._jobs.items()
            if (now - job.created_at) > ttl_seconds
        ]
        for jid in expired:
            del self._jobs[jid]
        return len(expired)


class RedisJobQueue(JobQueue):
    """Stub for future horizontal scaling. Not yet implemented."""

    async def enqueue(self, job_id: str, payload: dict) -> int:
        raise NotImplementedError("RedisJobQueue not yet implemented")

    async def next(self) -> Job:
        raise NotImplementedError

    def get(self, job_id: str) -> Optional[Job]:
        raise NotImplementedError

    def consume(self, job_id: str) -> Optional[Job]:
        raise NotImplementedError

    def mark_done(self, job_id: str, result: dict) -> None:
        raise NotImplementedError

    def mark_failed(self, job_id: str, error: str) -> None:
        raise NotImplementedError

    def size(self) -> int:
        raise NotImplementedError

    def is_full(self) -> bool:
        raise NotImplementedError

    def cleanup_expired(self, ttl_seconds: float = 600) -> int:
        raise NotImplementedError
