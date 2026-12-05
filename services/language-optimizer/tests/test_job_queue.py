"""
test_job_queue.py — Unit tests for InMemoryJobQueue.

Tests cover: enqueue, ordering, capacity, consume, mark_done/failed,
TTL cleanup, and skipping of expired jobs in the worker path.
"""
import asyncio
import time
import pytest
from api.job_queue import InMemoryJobQueue, JobStatus


@pytest.fixture
def queue():
    return InMemoryJobQueue(max_size=3)


class TestEnqueue:

    @pytest.mark.asyncio
    async def test_returns_position_1_for_first_job(self, queue):
        pos = await queue.enqueue("job-1", {"code": "x"})
        assert pos == 1

    @pytest.mark.asyncio
    async def test_positions_increment(self, queue):
        p1 = await queue.enqueue("job-1", {})
        p2 = await queue.enqueue("job-2", {})
        p3 = await queue.enqueue("job-3", {})
        assert p1 == 1
        assert p2 == 2
        assert p3 == 3

    @pytest.mark.asyncio
    async def test_job_stored_as_pending(self, queue):
        await queue.enqueue("job-1", {"code": "hello"})
        job = queue.get("job-1")
        assert job is not None
        assert job.status == JobStatus.PENDING
        assert job.payload == {"code": "hello"}


class TestCapacity:

    @pytest.mark.asyncio
    async def test_not_full_when_empty(self, queue):
        assert queue.is_full() is False

    @pytest.mark.asyncio
    async def test_not_full_below_max(self, queue):
        await queue.enqueue("job-1", {})
        await queue.enqueue("job-2", {})
        assert queue.is_full() is False

    @pytest.mark.asyncio
    async def test_full_at_max_size(self, queue):
        await queue.enqueue("job-1", {})
        await queue.enqueue("job-2", {})
        await queue.enqueue("job-3", {})
        assert queue.is_full() is True

    @pytest.mark.asyncio
    async def test_size_counts_pending_and_running(self, queue):
        await queue.enqueue("job-1", {})
        await queue.enqueue("job-2", {})
        assert queue.size() == 2

    @pytest.mark.asyncio
    async def test_size_excludes_done_jobs(self, queue):
        await queue.enqueue("job-1", {})
        queue.mark_done("job-1", {"result": "ok"})
        assert queue.size() == 0


class TestFIFOOrdering:

    @pytest.mark.asyncio
    async def test_next_returns_jobs_in_order(self, queue):
        await queue.enqueue("job-1", {"n": 1})
        await queue.enqueue("job-2", {"n": 2})

        first  = await queue.next()
        second = await queue.next()

        assert first.job_id  == "job-1"
        assert second.job_id == "job-2"

    @pytest.mark.asyncio
    async def test_next_marks_job_as_running(self, queue):
        await queue.enqueue("job-1", {})
        job = await queue.next()
        assert job.status == JobStatus.RUNNING


class TestMarkDoneAndFailed:

    @pytest.mark.asyncio
    async def test_mark_done_sets_result(self, queue):
        await queue.enqueue("job-1", {})
        await queue.next()
        queue.mark_done("job-1", {"answer": 42})
        job = queue.get("job-1")
        assert job.status      == JobStatus.DONE
        assert job.result      == {"answer": 42}
        assert job.completed_at is not None

    @pytest.mark.asyncio
    async def test_mark_failed_sets_error(self, queue):
        await queue.enqueue("job-1", {})
        await queue.next()
        queue.mark_failed("job-1", "something went wrong")
        job = queue.get("job-1")
        assert job.status == JobStatus.FAILED
        assert job.error  == "something went wrong"
        assert job.completed_at is not None

    def test_mark_done_on_unknown_job_is_noop(self, queue):
        queue.mark_done("nonexistent", {})  # should not raise

    def test_mark_failed_on_unknown_job_is_noop(self, queue):
        queue.mark_failed("nonexistent", "err")  # should not raise


class TestConsume:

    @pytest.mark.asyncio
    async def test_consume_removes_job(self, queue):
        await queue.enqueue("job-1", {})
        queue.mark_done("job-1", {})
        job = queue.consume("job-1")
        assert job is not None
        assert queue.get("job-1") is None

    @pytest.mark.asyncio
    async def test_consume_unknown_returns_none(self, queue):
        result = queue.consume("ghost")
        assert result is None

    @pytest.mark.asyncio
    async def test_size_decreases_after_consume(self, queue):
        await queue.enqueue("job-1", {})
        queue.mark_done("job-1", {})
        queue.consume("job-1")
        assert queue.size() == 0


class TestTTLCleanup:

    @pytest.mark.asyncio
    async def test_cleanup_removes_old_jobs(self, queue):
        await queue.enqueue("job-1", {})
        # Backdate the creation time
        queue._jobs["job-1"].created_at = time.monotonic() - 700
        removed = queue.cleanup_expired(ttl_seconds=600)
        assert removed == 1
        assert queue.get("job-1") is None

    @pytest.mark.asyncio
    async def test_cleanup_keeps_recent_jobs(self, queue):
        await queue.enqueue("job-1", {})
        removed = queue.cleanup_expired(ttl_seconds=600)
        assert removed == 0
        assert queue.get("job-1") is not None

    @pytest.mark.asyncio
    async def test_cleanup_removes_only_expired(self, queue):
        await queue.enqueue("job-old", {})
        await queue.enqueue("job-new", {})
        queue._jobs["job-old"].created_at = time.monotonic() - 700
        removed = queue.cleanup_expired(ttl_seconds=600)
        assert removed == 1
        assert queue.get("job-old") is None
        assert queue.get("job-new") is not None

    @pytest.mark.asyncio
    async def test_next_skips_expired_job(self):
        """Worker should skip a job that was cleaned up while waiting in the asyncio.Queue."""
        q = InMemoryJobQueue(max_size=5)
        await q.enqueue("job-stale", {})
        await q.enqueue("job-fresh", {})
        # Expire and clean up the first job before the worker pulls it
        q._jobs["job-stale"].created_at = time.monotonic() - 700
        q.cleanup_expired(600)
        # next() should skip the stale ID and return job-fresh
        job = await asyncio.wait_for(q.next(), timeout=1.0)
        assert job.job_id == "job-fresh"
