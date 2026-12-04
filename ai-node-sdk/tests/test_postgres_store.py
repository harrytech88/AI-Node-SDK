# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Postgres integration tests (skipped unless DW_TEST_POSTGRES_DSN is set)."""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import timedelta

import pytest
from dw_sdk.contracts.envelopes import InboundEvent, new_id, utcnow
from dw_sdk.execution.models import (
    AttemptStatus,
    CorrelationRecord,
    ExecutionRecord,
    ExecutionStatus,
    InboxStatus,
)

DSN = os.environ.get("DW_TEST_POSTGRES_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="DW_TEST_POSTGRES_DSN not configured")


@pytest.fixture
async def store():
    from ai_node_service.persistence.postgres import PostgresExecutionStore

    store = PostgresExecutionStore(DSN)
    await store.initialize()
    yield store
    await store.close()


def record(execution_id: str) -> ExecutionRecord:
    return ExecutionRecord(
        execution_id=execution_id,
        graph_id="g",
        package_id="p",
        package_version="1",
        compatibility_id="c",
        status=ExecutionStatus.PENDING,
        thread_id=execution_id,
    )


async def test_postgres_atomic_claim_suspend_and_dedupe(store):
    execution_id = f"exec-test-{uuid.uuid4()}"
    await store.create_execution(record(execution_id))

    async def claim(index: int):
        return await store.claim_attempt(
            execution_id,
            attempt_id=new_id("attempt"),
            trigger="test",
            resume_mode=None,
            from_statuses=[ExecutionStatus.PENDING],
            lease_seconds=60,
            worker_id=f"w-{index}",
        )

    claims = await asyncio.gather(*(claim(index) for index in range(10)))
    winners = [claim for claim in claims if claim is not None]
    assert len(winners) == 1
    attempt_id = winners[0].attempt.attempt_id

    committed = await store.suspend_execution(
        execution_id,
        attempt_id,
        waiting_status=ExecutionStatus.WAITING_EXTERNAL,
        correlations=[
            CorrelationRecord(
                correlation_id=f"corr-{execution_id}",
                event_type="reply",
                execution_id=execution_id,
            )
        ],
        expires_at=utcnow() + timedelta(minutes=5),
    )
    assert committed
    assert (await store.get_execution(execution_id)).status == ExecutionStatus.WAITING_EXTERNAL

    event = InboundEvent(
        event_id=f"event-{uuid.uuid4()}",
        correlation_id=f"corr-{execution_id}",
        event_type="reply",
        payload={"text": "ok"},
    )
    assert await store.accept_event(event) is True
    assert await store.accept_event(event) is False
    await store.mark_event(event.event_id, InboxStatus.DISPATCHED)
    assert all(item.event_id != event.event_id for item in await store.pending_events())

    async def resume(index: int):
        return await store.claim_attempt(
            execution_id,
            attempt_id=new_id("attempt"),
            trigger="event",
            resume_mode="event",
            from_statuses=[ExecutionStatus.WAITING_EXTERNAL, ExecutionStatus.WAITING_HUMAN],
            lease_seconds=60,
            worker_id=f"r-{index}",
        )

    resumes = await asyncio.gather(*(resume(index) for index in range(10)))
    assert len([item for item in resumes if item is not None]) == 1
    assert (await store.get_execution(execution_id)).attempt_count == 2
    assert await store.finish_attempt(
        execution_id,
        next(item.attempt.attempt_id for item in resumes if item is not None),
        attempt_status=AttemptStatus.COMPLETED,
        execution_status=ExecutionStatus.COMPLETED,
    )

    await store.initialize()  # initialize is idempotent


async def test_postgres_schema_version_is_recorded(store):
    from ai_node_service.persistence.postgres import SCHEMA_VERSION

    pool = store.pool
    async with pool.acquire() as connection:
        version = await connection.fetchval(
            "SELECT max(version) FROM dw_schema_migrations"
        )
    assert version == SCHEMA_VERSION


async def test_postgres_custom_schema_is_isolated():
    import asyncpg
    from ai_node_service.persistence.postgres import PostgresExecutionStore

    schema = f"dw_test_{uuid.uuid4().hex[:10]}"
    store = PostgresExecutionStore(DSN, schema_name=schema)
    await store.initialize()
    execution_id = f"exec-schema-{uuid.uuid4()}"
    try:
        await store.create_execution(record(execution_id))
        assert (await store.get_execution(execution_id)).execution_id == execution_id
    finally:
        await store.close()
        connection = await asyncpg.connect(DSN)
        try:
            await connection.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        finally:
            await connection.close()


async def test_postgres_query_metrics_are_recorded():
    from ai_node_service.metrics import MetricsRegistry
    from ai_node_service.persistence.postgres import PostgresExecutionStore

    metrics = MetricsRegistry()
    store = PostgresExecutionStore(DSN, metrics=metrics)
    await store.initialize()
    try:
        assert await store.ping()
    finally:
        await store.close()
    rendered = metrics.render()
    assert 'db_queries_total{db.operation=' in rendered
    assert 'db_query_duration_seconds_count' in rendered
