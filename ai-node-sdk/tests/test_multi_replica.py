# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Multi-replica coordination tests (same durable store, multiple engines)."""

from __future__ import annotations

import asyncio
import os
import uuid

from ai_node_service.runtime.engine import ExecutionEngine
from dw_sdk.contracts.envelopes import GraphInvocation, ResultStatus
from dw_sdk.errors.base import TechnicalError


def is_replayed_terminal(result) -> bool:
    return bool((getattr(result, "metadata", None) or {}).get("replayed_terminal_state"))


def executed_once(results) -> list:
    return [
        item
        for item in results
        if getattr(item, "status", None) == ResultStatus.COMPLETED
        and not is_replayed_terminal(item)
    ]


def assert_loser_was_safe(result) -> None:
    assert isinstance(result, TechnicalError) or is_replayed_terminal(result)


def second_engine(harness) -> ExecutionEngine:
    return ExecutionEngine(
        package_id=harness.package.package_id,
        package_version=harness.package.version,
        compatibility_id=harness.package.compute_compatibility_id(),
        graph_specs=harness.package.graphs,
        graphs=harness.engine._graphs,
        store=harness.store,
        settings=harness.settings,
        services=harness.services,
        telemetry=harness.services.telemetry,
        checkpointer=harness.saver,
        worker_id="replica-b",
    )


async def test_two_replica_engines_cannot_both_claim_one_execution(engine_factory):
    harness = await engine_factory()
    replica_b = second_engine(harness)
    invocation = GraphInvocation(
        graph_id="failure-demo",
        execution_id="exec-replica-race",
        input={"mode": "success"},
    )
    results = await asyncio.gather(
        harness.engine.invoke(invocation),
        replica_b.invoke(invocation),
        return_exceptions=True,
    )
    executed = executed_once(results)
    # A loser may observe the winner's terminal state and replay it
    # idempotently; the durable invariant is one owning attempt.
    assert len(executed) == 1
    for result in results:
        if result is not executed[0]:
            assert_loser_was_safe(result)
    record = await harness.store.get_execution("exec-replica-race")
    assert record.attempt_count == 1


async def test_two_replica_engines_resume_only_once(engine_factory):
    harness = await engine_factory()
    replica_b = second_engine(harness)
    invocation = GraphInvocation(
        graph_id="employee-followup",
        execution_id="exec-replica-resume",
        input={"employee_id": "replica-emp", "message": "Ping"},
    )
    suspended = await harness.engine.invoke(invocation)
    assert suspended.status == ResultStatus.SUSPENDED

    async def resume(engine):
        return await engine.resume(
            invocation.execution_id,
            "employee-followup",
            trigger="event",
            resume_mode="event",
            payload={"type": "teams.message.received", "payload": {"text": "reply"}},
        )

    results = await asyncio.gather(
        resume(harness.engine), resume(replica_b), return_exceptions=True
    )
    executed = executed_once(results)
    assert len(executed) == 1
    for result in results:
        if result is not executed[0]:
            assert_loser_was_safe(result)
    record = await harness.store.get_execution(invocation.execution_id)
    assert record.attempt_count == 2


async def test_postgres_replica_race(engine_factory):
    dsn = os.environ.get("DW_TEST_POSTGRES_DSN", "")
    if not dsn:
        import pytest

        pytest.skip("DW_TEST_POSTGRES_DSN not configured")
    from ai_node_service.persistence.postgres import PostgresExecutionStore

    harness = await engine_factory()
    store = PostgresExecutionStore(dsn)
    await store.initialize()
    engines = [
        ExecutionEngine(
            package_id=harness.package.package_id,
            package_version=harness.package.version,
            compatibility_id=harness.package.compute_compatibility_id(),
            graph_specs=harness.package.graphs,
            graphs=harness.engine._graphs,
            store=store,
            settings=harness.settings,
            services=harness.services,
            telemetry=harness.services.telemetry,
            checkpointer=harness.saver,
            worker_id=f"pg-replica-{index}",
        )
        for index in range(2)
    ]
    execution_id = f"exec-pg-replica-race-{uuid.uuid4().hex[:10]}"
    invocation = GraphInvocation(
        graph_id="failure-demo",
        execution_id=execution_id,
        input={"mode": "success"},
    )
    try:
        results = await asyncio.gather(
            *(engine.invoke(invocation) for engine in engines),
            return_exceptions=True,
        )
        executed = executed_once(results)
        assert len(executed) == 1
        for result in results:
            if result is not executed[0]:
                assert_loser_was_safe(result)
        record = await store.get_execution(execution_id)
        assert record.attempt_count == 1
    finally:
        await store.close()
