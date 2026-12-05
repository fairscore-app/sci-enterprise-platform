"""
test_job_manager.py — Integration tests for JobManager.

Uses real InMemoryJobQueue + mock MemoryMonitor + mock processor so tests
are fast and deterministic without touching AI APIs or real system memory.
"""
import asyncio
import time
import pytest
from unittest.mock import MagicMock

from api.job_queue import InMemoryJobQueue, JobStatus
from api.memory_monitor import MemoryMonitor
from api.job_manager import JobManager, QueueFullError


# ── helpers ───────────────────────────────────────────────────────────────────

def _mock_monitor(busy: bool) -> MemoryMonitor:
    m = MagicMock(spec=MemoryMonitor)
    m.is_busy.return_value = busy
    m.stats.return_value   = {"percent": 90 if busy else 40, "is_busy": busy}
    return m


async def _fast_processor(payload: dict) -> dict:
    """Instant mock processor — returns payload echoed as result."""
    return {"processed": True, "payload": payload}


async def _slow_processor(payload: dict) -> dict:
    """Simulates a slow operation (100ms)."""
    await asyncio.sleep(0.1)
    return {"processed": True}


async def _failing_processor(payload: dict) -> dict:
    raise RuntimeError("Simulated processing failure")


def _make_manager(busy: bool, max_size: int = 5, processor=None) -> JobManager:
    return JobManager(
        queue     = InMemoryJobQueue(max_size=max_size),
        monitor   = _mock_monitor(busy),
        processor = processor or _fast_processor,
        ttl_seconds = 600,
    )


# ── Scenario 1: Immediate processing when memory is free ─────────────────────

class TestImmediateProcessing:

    @pytest.mark.asyncio
    async def test_returns_result_immediately_when_memory_free(self):
        manager = _make_manager(busy=False)
        await manager.start()
        try:
            outcome = await manager.submit({"code": "print('hi')"})
            assert outcome["immediate"] is True
            assert outcome["result"]["processed"] is True
        finally:
            await manager.stop()

    @pytest.mark.asyncio
    async def test_no_job_id_when_immediate(self):
        manager = _make_manager(busy=False)
        await manager.start()
        try:
            outcome = await manager.submit({})
            assert "job_id" not in outcome
        finally:
            await manager.stop()


# ── Scenario 2: Queuing when memory is busy ───────────────────────────────────

class TestQueueing:

    @pytest.mark.asyncio
    async def test_returns_job_id_when_memory_busy(self):
        manager = _make_manager(busy=True)
        await manager.start()
        try:
            outcome = await manager.submit({"code": "x"})
            assert outcome["immediate"] is False
            assert "job_id" in outcome
            assert outcome["status"] == "pending"
            assert outcome["position"] == 1
        finally:
            await manager.stop()

    @pytest.mark.asyncio
    async def test_positions_increment_per_queued_job(self):
        manager = _make_manager(busy=True)
        await manager.start()
        try:
            o1 = await manager.submit({})
            o2 = await manager.submit({})
            o3 = await manager.submit({})
            assert o1["position"] == 1
            assert o2["position"] == 2
            assert o3["position"] == 3
        finally:
            await manager.stop()


# ── Scenario 3: Queue full → 503 rejection ────────────────────────────────────

class TestQueueFull:

    @pytest.mark.asyncio
    async def test_raises_queue_full_error(self):
        manager = _make_manager(busy=True, max_size=2)
        await manager.start()
        try:
            await manager.submit({})
            await manager.submit({})
            with pytest.raises(QueueFullError):
                await manager.submit({})
        finally:
            await manager.stop()

    @pytest.mark.asyncio
    async def test_no_job_created_when_full(self):
        manager = _make_manager(busy=True, max_size=1)
        await manager.start()
        try:
            await manager.submit({})
            try:
                await manager.submit({})
            except QueueFullError:
                pass
            assert manager._queue.size() == 1
        finally:
            await manager.stop()


# ── Scenario 4: Polling flow — submit → queued → done → consumed ──────────────

class TestPollingFlow:

    @pytest.mark.asyncio
    async def test_poll_returns_pending_then_done(self):
        manager = _make_manager(busy=True, processor=_slow_processor)
        await manager.start()
        try:
            outcome = await manager.submit({"code": "x"})
            job_id  = outcome["job_id"]

            # Poll while still pending or running
            status = manager.poll(job_id)
            assert status["status"] in ("pending", "running", "done")

            # Wait for the worker to finish
            for _ in range(20):
                await asyncio.sleep(0.05)
                status = manager.poll(job_id)
                if status is None or status["status"] == "done":
                    break

            # Result consumed — job deleted
            assert status is not None
            assert status["status"] == "done"
            assert manager._queue.get(job_id) is None
        finally:
            await manager.stop()

    @pytest.mark.asyncio
    async def test_poll_deletes_job_after_reading_result(self):
        manager = _make_manager(busy=True)
        await manager.start()
        try:
            outcome = await manager.submit({})
            job_id  = outcome["job_id"]

            # Wait for processing
            await asyncio.sleep(0.2)
            result = manager.poll(job_id)
            assert result["status"] == "done"

            # Second poll — job should be gone
            assert manager.poll(job_id) is None
        finally:
            await manager.stop()


# ── Scenario 5: Abandoned job expires after TTL ───────────────────────────────

class TestAbandonedJobTTL:

    @pytest.mark.asyncio
    async def test_expired_job_removed_by_cleanup(self):
        manager = _make_manager(busy=True, max_size=5)
        await manager.start()
        try:
            outcome = await manager.submit({})
            job_id  = outcome["job_id"]

            # Backdate the job's creation time past TTL
            manager._queue._jobs[job_id].created_at = time.monotonic() - 700
            removed = manager._queue.cleanup_expired(600)
            assert removed == 1
            assert manager._queue.get(job_id) is None
        finally:
            await manager.stop()

    @pytest.mark.asyncio
    async def test_poll_returns_none_for_expired_job(self):
        manager = _make_manager(busy=True, max_size=5)
        await manager.start()
        try:
            outcome = await manager.submit({})
            job_id  = outcome["job_id"]

            manager._queue._jobs[job_id].created_at = time.monotonic() - 700
            manager._queue.cleanup_expired(600)

            assert manager.poll(job_id) is None
        finally:
            await manager.stop()


# ── Scenario 6: Unknown job ID ────────────────────────────────────────────────

class TestUnknownJob:

    @pytest.mark.asyncio
    async def test_poll_unknown_job_returns_none(self):
        manager = _make_manager(busy=False)
        await manager.start()
        try:
            assert manager.poll("does-not-exist") is None
        finally:
            await manager.stop()


# ── Scenario 7: FIFO ordering ─────────────────────────────────────────────────

class TestFIFOOrdering:

    @pytest.mark.asyncio
    async def test_jobs_processed_in_order(self):
        processed_order = []

        async def ordered_processor(payload: dict) -> dict:
            processed_order.append(payload["n"])
            return {"n": payload["n"]}

        manager = _make_manager(busy=True, max_size=10, processor=ordered_processor)
        await manager.start()
        try:
            await manager.submit({"n": 1})
            await manager.submit({"n": 2})
            await manager.submit({"n": 3})
            await asyncio.sleep(0.3)
            assert processed_order == [1, 2, 3]
        finally:
            await manager.stop()


# ── Scenario 8: Failed job ────────────────────────────────────────────────────

class TestFailedJob:

    @pytest.mark.asyncio
    async def test_failed_job_status_returned_to_poller(self):
        manager = _make_manager(busy=True, processor=_failing_processor)
        await manager.start()
        try:
            outcome = await manager.submit({})
            job_id  = outcome["job_id"]

            await asyncio.sleep(0.2)
            result = manager.poll(job_id)
            assert result["status"] == "failed"
            assert "Simulated processing failure" in result["error"]
        finally:
            await manager.stop()

    @pytest.mark.asyncio
    async def test_failed_job_deleted_after_polling(self):
        manager = _make_manager(busy=True, processor=_failing_processor)
        await manager.start()
        try:
            outcome = await manager.submit({})
            job_id  = outcome["job_id"]

            await asyncio.sleep(0.2)
            manager.poll(job_id)
            assert manager.poll(job_id) is None
        finally:
            await manager.stop()
