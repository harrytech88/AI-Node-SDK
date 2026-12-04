# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from dw_sdk.contracts.envelopes import InboundEvent, new_id, utcnow
from dw_sdk.errors.base import TechnicalError
from dw_sdk.execution.memory import MemoryExecutionStore
from dw_sdk.execution.models import (
    AttemptStatus,
    CorrelationRecord,
    CorrelationStatus,
    ExecutionRecord,
    ExecutionStatus,
    InboxStatus,
)
from dw_sdk.execution.state import assert_transition, can_transition


def record(execution_id: str = "exec-1") -> ExecutionRecord:
    return ExecutionRecord(
        execution_id=execution_id,
        graph_id="g",
        package_id="p",
        package_version="1",
        compatibility_id="c",
        status=ExecutionStatus.PENDING,
        thread_id=execution_id,
    )


def test_legal_state_transitions():
    assert can_transition(ExecutionStatus.PENDING, ExecutionStatus.RUNNING)
    assert can_transition(
        ExecutionStatus.RUNNING, ExecutionStatus.WAITING_EXTERNAL
    )
    assert can_transition(
        ExecutionStatus.WAITING_EXTERNAL, ExecutionStatus.RUNNING
    )
    assert can_transition(ExecutionStatus.FAILED, ExecutionStatus.RUNNING)
    assert can_transition(ExecutionStatus.PENDING, ExecutionStatus.FAILED)
    assert not can_transition(ExecutionStatus.COMPLETED, ExecutionStatus.RUNNING)
    with pytest.raises(TechnicalError):
        assert_transition(ExecutionStatus.COMPLETED, ExecutionStatus.RUNNING)


async def test_create_is_idempotent():
    store = MemoryExecutionStore()
    await store.initialize()
    first = await store.create_execution(record())
    second = await store.create_execution(record())
    assert first.execution_id == second.execution_id
    assert (await store.get_execution("exec-1")).status == ExecutionStatus.PENDING


async def test_only_one_concurrent_claim_wins():
    store = MemoryExecutionStore()
    await store.create_execution(record())

    async def claim():
        return await store.claim_attempt(
            "exec-1",
            attempt_id=new_id("attempt"),
            trigger="test",
            resume_mode=None,
            from_statuses=[ExecutionStatus.PENDING],
            lease_seconds=60,
            worker_id="w",
        )

    claims = await asyncio.gather(*(claim() for _ in range(20)))
    winners = [item for item in claims if item is not None]
    assert len(winners) == 1
    execution = await store.get_execution("exec-1")
    assert execution.status == ExecutionStatus.RUNNING
    assert execution.attempt_count == 1


async def test_suspend_then_atomic_resume_claim():
    store = MemoryExecutionStore()
    await store.create_execution(record())
    claim = await store.claim_attempt(
        "exec-1",
        attempt_id="attempt-1",
        trigger="start",
        resume_mode=None,
        from_statuses=[ExecutionStatus.PENDING],
        lease_seconds=60,
        worker_id="w",
    )
    assert claim
    correlation = CorrelationRecord(
        correlation_id="corr-1", event_type="reply", execution_id="exec-1"
    )
    committed = await store.suspend_execution(
        "exec-1",
        "attempt-1",
        waiting_status=ExecutionStatus.WAITING_EXTERNAL,
        correlations=[correlation],
        expires_at=None,
    )
    assert committed
    execution = await store.get_execution("exec-1")
    assert execution.status == ExecutionStatus.WAITING_EXTERNAL

    async def resume(index: int):
        return await store.claim_attempt(
            "exec-1",
            attempt_id=f"resume-{index}",
            trigger="event",
            resume_mode="event",
            from_statuses=[
                ExecutionStatus.WAITING_EXTERNAL,
                ExecutionStatus.WAITING_HUMAN,
            ],
            lease_seconds=60,
            worker_id="w",
        )

    claims = await asyncio.gather(*(resume(index) for index in range(10)))
    assert len([item for item in claims if item is not None]) == 1
    execution = await store.get_execution("exec-1")
    assert execution.attempt_count == 2
    correlation = await store.get_correlation("corr-1", "reply")
    assert correlation.status == CorrelationStatus.WAITING


async def test_event_deduplication_and_pending_scan():
    store = MemoryExecutionStore()
    event = InboundEvent(correlation_id="c", event_type="e", payload={"x": 1})
    assert await store.accept_event(event) is True
    assert await store.accept_event(event) is False
    pending = await store.pending_events()
    assert len(pending) == 1
    await store.mark_event(event.event_id, InboxStatus.DISPATCHED)
    assert await store.pending_events() == []


async def test_expiry_and_stale_lease_reaping():
    store = MemoryExecutionStore()
    await store.create_execution(record("exec-run"))
    await store.claim_attempt(
        "exec-run",
        attempt_id="a-run",
        trigger="start",
        resume_mode=None,
        from_statuses=[ExecutionStatus.PENDING],
        lease_seconds=0.01,
        worker_id="w",
    )
    await asyncio.sleep(0.02)
    assert await store.reap_stale() == 1
    execution = await store.get_execution("exec-run")
    assert execution.status == ExecutionStatus.FAILED
    assert execution.error_code == "RECOVERY_ABANDONED"
    assert execution.error_retryable is True

    await store.create_execution(record("exec-wait"))
    await store.claim_attempt(
        "exec-wait",
        attempt_id="a-wait",
        trigger="start",
        resume_mode=None,
        from_statuses=[ExecutionStatus.PENDING],
        lease_seconds=60,
        worker_id="w",
    )
    await store.suspend_execution(
        "exec-wait",
        "a-wait",
        waiting_status=ExecutionStatus.WAITING_EXTERNAL,
        correlations=[
            CorrelationRecord(
                correlation_id="c-exp",
                event_type="e",
                execution_id="exec-wait",
                expires_at=utcnow() - timedelta(seconds=1),
            )
        ],
        expires_at=utcnow() - timedelta(seconds=1),
    )
    assert await store.expire_due() == 1
    assert (await store.get_execution("exec-wait")).status == ExecutionStatus.EXPIRED


async def test_cancellation_marks_records():
    store = MemoryExecutionStore()
    await store.create_execution(record())
    await store.claim_attempt(
        "exec-1",
        attempt_id="a1",
        trigger="start",
        resume_mode=None,
        from_statuses=[ExecutionStatus.PENDING],
        lease_seconds=60,
        worker_id="w",
    )
    assert await store.cancel_execution("exec-1", reason="user") is True
    execution = await store.get_execution("exec-1")
    assert execution.status == ExecutionStatus.CANCELLED
    assert await store.cancel_execution("exec-1") is False


async def test_finish_attempt_cannot_overwrite_cancellation():
    store = MemoryExecutionStore()
    await store.create_execution(record("exec-cancel-race"))
    await store.claim_attempt(
        "exec-cancel-race",
        attempt_id="attempt-cancel",
        trigger="test",
        resume_mode=None,
        from_statuses=[ExecutionStatus.PENDING],
        lease_seconds=60,
        worker_id="w",
    )
    assert await store.cancel_execution("exec-cancel-race", reason="user") is True
    completed = await store.finish_attempt(
        "exec-cancel-race",
        "attempt-cancel",
        attempt_status=AttemptStatus.COMPLETED,
        execution_status=ExecutionStatus.COMPLETED,
    )
    assert completed is False
    assert (await store.get_execution("exec-cancel-race")).status == ExecutionStatus.CANCELLED


async def test_finish_attempt_is_idempotent():
    store = MemoryExecutionStore()
    await store.create_execution(record())
    await store.claim_attempt(
        "exec-1",
        attempt_id="a1",
        trigger="start",
        resume_mode=None,
        from_statuses=[ExecutionStatus.PENDING],
        lease_seconds=60,
        worker_id="w",
    )
    assert await store.finish_attempt(
        "exec-1",
        "a1",
        attempt_status=AttemptStatus.COMPLETED,
        execution_status=ExecutionStatus.COMPLETED,
    )
    assert await store.finish_attempt(
        "exec-1",
        "a1",
        attempt_status=AttemptStatus.COMPLETED,
        execution_status=ExecutionStatus.COMPLETED,
    )
    assert await store.finish_attempt(
        "exec-1",
        "a1",
        attempt_status=AttemptStatus.TECHNICAL_ERROR,
        execution_status=ExecutionStatus.FAILED,
    ) is False
