# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Conformance suite for execution stores (memory and PostgreSQL).

The same behaviors must hold for both implementations; the Postgres variant is
skipped unless DW_TEST_POSTGRES_DSN is configured.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import timedelta

import pytest
from dw_sdk.contracts.envelopes import InboundEvent, new_id, utcnow
from dw_sdk.errors.base import TechnicalError
from dw_sdk.execution.memory import MemoryExecutionStore
from dw_sdk.execution.models import (
    AttemptStatus,
    CorrelationRecord,
    ExecutionRecord,
    ExecutionStatus,
    InboxStatus,
    OutboxStatus,
    PendingInvocationRecord,
    PendingInvocationStatus,
)
from dw_sdk.observability.tracing import TraceEvent

DSN = os.environ.get("DW_TEST_POSTGRES_DSN", "")


@pytest.fixture(params=["memory", "postgres"])
async def store(request):
    if request.param == "memory":
        backend = MemoryExecutionStore()
    else:
        if not DSN:
            pytest.skip("DW_TEST_POSTGRES_DSN not configured")
        from ai_node_service.persistence.postgres import PostgresExecutionStore

        backend = PostgresExecutionStore(DSN)
    await backend.initialize()
    yield backend
    await backend.close()


def execution_record(execution_id: str) -> ExecutionRecord:
    return ExecutionRecord(
        execution_id=execution_id,
        graph_id="conformance-graph",
        package_id="conformance-package",
        package_version="1.0.0",
        compatibility_id="compat-1",
        status=ExecutionStatus.PENDING,
        thread_id=execution_id,
        metadata={"test": True},
    )


def uid() -> str:
    return f"conf-{uuid.uuid4()}"


async def claim(store, execution_id: str, worker: str = "w"):
    return await store.claim_attempt(
        execution_id,
        attempt_id=new_id("attempt"),
        trigger="test",
        resume_mode=None,
        from_statuses=[ExecutionStatus.PENDING],
        lease_seconds=60,
        worker_id=worker,
    )


async def test_create_is_idempotent_and_listing_works(store):
    execution_id = uid()
    first = await store.create_execution(execution_record(execution_id))
    second = await store.create_execution(execution_record(execution_id))
    assert first.execution_id == execution_id
    assert second.execution_id == execution_id
    assert (await store.get_execution(execution_id)).status == ExecutionStatus.PENDING
    listed = await store.list_executions(limit=100)
    assert any(item.execution_id == execution_id for item in listed)


async def test_only_one_concurrent_claim_wins(store):
    execution_id = uid()
    await store.create_execution(execution_record(execution_id))
    claims = await asyncio.gather(
        *(claim(store, execution_id, worker=f"w-{index}") for index in range(12))
    )
    winners = [item for item in claims if item is not None]
    assert len(winners) == 1
    record = await store.get_execution(execution_id)
    assert record.status == ExecutionStatus.RUNNING
    assert record.attempt_count == 1
    attempts = await store.list_attempts(execution_id)
    assert len(attempts) == 1
    assert attempts[0].attempt_id == winners[0].attempt.attempt_id


async def test_suspend_and_atomic_resume(store):
    execution_id = uid()
    await store.create_execution(execution_record(execution_id))
    first = await claim(store, execution_id)
    assert first is not None
    correlation_id = f"corr-{execution_id}"
    correlation = CorrelationRecord(
        correlation_id=correlation_id,
        event_type="reply",
        execution_id=execution_id,
    )
    assert await store.suspend_execution(
        execution_id,
        first.attempt.attempt_id,
        waiting_status=ExecutionStatus.WAITING_EXTERNAL,
        correlations=[correlation],
        expires_at=None,
    )
    record = await store.get_execution(execution_id)
    assert record.status == ExecutionStatus.WAITING_EXTERNAL
    assert (await store.get_correlation(correlation_id, "reply")).status.value == "WAITING"

    async def resume(index: int):
        return await store.claim_attempt(
            execution_id,
            attempt_id=new_id("attempt"),
            trigger="event",
            resume_mode="event",
            from_statuses=[
                ExecutionStatus.WAITING_EXTERNAL,
                ExecutionStatus.WAITING_HUMAN,
            ],
            lease_seconds=60,
            worker_id=f"r-{index}",
        )

    resumes = await asyncio.gather(*(resume(index) for index in range(10)))
    winners = [item for item in resumes if item is not None]
    assert len(winners) == 1
    record = await store.get_execution(execution_id)
    assert record.attempt_count == 2
    assert record.status == ExecutionStatus.RUNNING


async def test_event_dedupe_and_pending_lifecycle(store):
    event = InboundEvent(
        event_id=uid(),
        correlation_id=uid(),
        event_type="reply",
        payload={"value": 1},
    )
    assert await store.accept_event(event) is True
    assert await store.accept_event(event) is False
    pending = await store.pending_events()
    assert any(item.event_id == event.event_id for item in pending)
    await store.mark_event(event.event_id, InboxStatus.DISPATCHED)
    pending = await store.pending_events()
    assert all(item.event_id != event.event_id for item in pending)


async def test_expiry_and_stale_lease_reaping(store):
    run_id = uid()
    await store.create_execution(execution_record(run_id))
    claimed = await store.claim_attempt(
        run_id,
        attempt_id=new_id("attempt"),
        trigger="test",
        resume_mode=None,
        from_statuses=[ExecutionStatus.PENDING],
        lease_seconds=0.01,
        worker_id="w",
    )
    assert claimed is not None
    await asyncio.sleep(0.03)
    assert await store.reap_stale() >= 1
    run_record = await store.get_execution(run_id)
    assert run_record.status == ExecutionStatus.FAILED
    assert run_record.error_code == "RECOVERY_ABANDONED"
    assert run_record.error_retryable is True

    wait_id = uid()
    await store.create_execution(execution_record(wait_id))
    claimed = await claim(store, wait_id)
    assert claimed is not None
    await store.suspend_execution(
        wait_id,
        claimed.attempt.attempt_id,
        waiting_status=ExecutionStatus.WAITING_EXTERNAL,
        correlations=[
            CorrelationRecord(
                correlation_id=f"corr-{wait_id}",
                event_type="reply",
                execution_id=wait_id,
                expires_at=utcnow() - timedelta(seconds=1),
            )
        ],
        expires_at=utcnow() - timedelta(seconds=1),
    )
    assert await store.expire_due() >= 1
    assert (await store.get_execution(wait_id)).status == ExecutionStatus.EXPIRED


async def test_cancel_is_idempotent(store):
    execution_id = uid()
    await store.create_execution(execution_record(execution_id))
    assert await store.claim_attempt(
        execution_id,
        attempt_id=new_id("attempt"),
        trigger="test",
        resume_mode=None,
        from_statuses=[ExecutionStatus.PENDING],
        lease_seconds=60,
        worker_id="w",
    )
    assert await store.cancel_execution(execution_id, reason="test-cancel") is True
    assert await store.cancel_execution(execution_id) is False
    record = await store.get_execution(execution_id)
    assert record.status == ExecutionStatus.CANCELLED


async def test_trace_events_are_ordered_and_filterable(store):
    execution_id = uid()
    await store.create_execution(execution_record(execution_id))
    claimed = await claim(store, execution_id)
    assert claimed is not None
    attempt_id = claimed.attempt.attempt_id

    events = [
        TraceEvent(
            execution_id=execution_id,
            attempt_id=attempt_id,
            graph_id="conformance-graph",
            node_id="node-a",
            event_type="node.start",
            input={"value": 1},
        ),
        TraceEvent(
            execution_id=execution_id,
            attempt_id=attempt_id,
            graph_id="conformance-graph",
            node_id="node-a",
            event_type="node.end",
            output={"value": 2},
        ),
    ]
    await store.append_trace_events(events)
    loaded = await store.list_trace_events(execution_id)
    assert [event.event_type for event in loaded] == ["node.start", "node.end"]
    assert loaded[0].input == {"value": 1}
    assert loaded[1].output == {"value": 2}
    assert await store.list_trace_events(execution_id, attempt_id="other") == []


async def test_outbox_lifecycle(store):
    await store.append_outbox("evaluation", {"event": uid()})
    records = await store.pending_outbox()
    assert len(records) >= 1
    record = records[-1]
    await store.mark_outbox(record.id, OutboxStatus.PUBLISHED)
    remaining = await store.pending_outbox()
    assert all(item.id != record.id for item in remaining)


async def test_fail_execution_cancels_waiting_correlations(store):
    execution_id = uid()
    await store.create_execution(execution_record(execution_id))
    claimed = await claim(store, execution_id)
    assert claimed is not None
    correlation_id = f"corr-{execution_id}"
    await store.suspend_execution(
        execution_id,
        claimed.attempt.attempt_id,
        waiting_status=ExecutionStatus.WAITING_EXTERNAL,
        correlations=[
            CorrelationRecord(
                correlation_id=correlation_id,
                event_type="reply",
                execution_id=execution_id,
            )
        ],
        expires_at=None,
    )
    assert await store.fail_execution(
        execution_id, error_code="CHECKPOINT_MISSING", error_retryable=True
    )
    record = await store.get_execution(execution_id)
    assert record.status == ExecutionStatus.FAILED
    assert record.error_code == "CHECKPOINT_MISSING"
    correlation = await store.get_correlation(correlation_id, "reply")
    assert correlation.status.value == "CANCELLED"
    assert await store.fail_execution(execution_id, error_code="SECOND") is False


async def test_event_retry_backoff_is_respected(store):
    event = InboundEvent(
        event_id=uid(),
        correlation_id=uid(),
        event_type="reply",
        payload={},
    )
    assert await store.accept_event(event)
    await store.mark_event(
        event.event_id,
        InboxStatus.FAILED,
        error="UNKNOWN_CORRELATION",
        increment_attempt=True,
        retry_after_seconds=30,
    )
    assert all(item.event_id != event.event_id for item in await store.pending_events())
    stored = await store.get_inbox_event(event.event_id)
    assert stored is not None
    assert stored.next_attempt_at is not None
    assert stored.quarantine_reason is None

    await store.mark_event(
        event.event_id,
        InboxStatus.FAILED,
        error="UNKNOWN_CORRELATION",
        increment_attempt=True,
        retry_after_seconds=0,
    )
    assert any(item.event_id == event.event_id for item in await store.pending_events())


async def test_retention_prunes_processed_inbox_outbox_and_terminal_executions(store):
    execution_id = uid()
    await store.create_execution(execution_record(execution_id))
    claimed = await claim(store, execution_id)
    assert claimed is not None
    await store.finish_attempt(
        execution_id,
        claimed.attempt.attempt_id,
        attempt_status=AttemptStatus.COMPLETED,
        execution_status=ExecutionStatus.COMPLETED,
        final_output={"ok": True},
    )
    event = InboundEvent(
        event_id=uid(),
        correlation_id=uid(),
        event_type="reply",
        payload={},
    )
    assert await store.accept_event(event)
    await store.mark_event(event.event_id, InboxStatus.DISPATCHED)
    await store.append_outbox("evaluation", {"event": uid()})
    outbox = (await store.pending_outbox())[-1]
    await store.mark_outbox(outbox.id, OutboxStatus.PUBLISHED)
    await store.append_trace_events(
        [
            TraceEvent(
                execution_id=execution_id,
                attempt_id=claimed.attempt.attempt_id,
                graph_id="conformance-graph",
                event_type="node.end",
                timestamp=utcnow() - timedelta(days=2),
            )
        ]
    )

    pruned = await store.prune_retention(
        event_retention_days=0,
        outbox_retention_days=0,
        execution_retention_days=0,
        trace_retention_days=0,
    )
    assert pruned["events"] >= 1
    assert pruned["outbox"] >= 1
    assert pruned["executions"] >= 1
    assert pruned["traces"] >= 1
    assert await store.get_execution(execution_id) is None
    assert await store.get_inbox_event(event.event_id) is None
    assert all(item.id != outbox.id for item in await store.pending_outbox())


async def test_illegal_execution_transition_is_rejected(store):
    execution_id = uid()
    await store.create_execution(execution_record(execution_id))
    claimed = await claim(store, execution_id)
    assert claimed is not None
    with pytest.raises(TechnicalError) as error:
        await store.finish_attempt(
            execution_id,
            claimed.attempt.attempt_id,
            attempt_status=AttemptStatus.COMPLETED,
            execution_status=ExecutionStatus.PENDING,
        )
    assert error.value.code == "CONCURRENCY_ERROR"


async def test_async_invocation_queue_claim_retry_and_complete(store):
    execution_id = uid()
    await store.create_execution(execution_record(execution_id))
    await store.enqueue_invocation(
        PendingInvocationRecord(
            execution_id=execution_id,
            graph_id="conformance-graph",
            input={"x": 1},
            metadata={"source": "test"},
        )
    )
    await store.enqueue_invocation(
        PendingInvocationRecord(
            execution_id=execution_id,
            graph_id="conformance-graph",
            input={"x": 2},
        )
    )
    claimed = await store.claim_pending_invocations(
        worker_id="w-1", lease_seconds=60, limit=10
    )
    assert len(claimed) == 1
    assert claimed[0].execution_id == execution_id
    assert claimed[0].attempts == 1
    assert claimed[0].status == PendingInvocationStatus.RUNNING
    assert claimed[0].input == {"x": 1}

    assert (
        await store.claim_pending_invocations(
            worker_id="w-2", lease_seconds=60, limit=10
        )
        == []
    )
    await store.finish_pending_invocation(
        execution_id,
        status=PendingInvocationStatus.PENDING,
        error="TRANSIENT",
        retry_after_seconds=0,
    )
    retried = await store.claim_pending_invocations(
        worker_id="w-2", lease_seconds=60, limit=10
    )
    assert len(retried) == 1
    assert retried[0].attempts == 2
    await store.finish_pending_invocation(
        execution_id, status=PendingInvocationStatus.DONE
    )
    assert (
        await store.claim_pending_invocations(
            worker_id="w-3", lease_seconds=60, limit=10
        )
        == []
    )


async def test_outbox_can_be_filtered_by_topic(store):
    await store.append_outbox("evaluation", {"kind": "eval"})
    await store.append_outbox("async_webhook", {"kind": "hook"})
    evaluation = await store.pending_outbox(topic="evaluation")
    webhook = await store.pending_outbox(topic="async_webhook")
    assert evaluation and all(item.topic == "evaluation" for item in evaluation)
    assert webhook and all(item.topic == "async_webhook" for item in webhook)
