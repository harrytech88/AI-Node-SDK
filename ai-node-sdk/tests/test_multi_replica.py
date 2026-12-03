"""Multi-replica coordination tests (same durable store, multiple engines)."""

from __future__ import annotations

import asyncio
import os

from ai_node_service.runtime.engine import ExecutionEngine
from dw_sdk.contracts.envelopes import GraphInvocation, ResultStatus
from dw_sdk.errors.base import TechnicalError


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
    completed = [
        item for item in results if getattr(item, "status", None) == ResultStatus.COMPLETED
    ]
    errors = [item for item in results if isinstance(item, TechnicalError)]
    assert len(completed) == 1
    assert len(errors) == 1
    assert errors[0].code == "CONCURRENCY_ERROR"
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
    completed = [
        item for item in results if getattr(item, "status", None) == ResultStatus.COMPLETED
    ]
    assert len(completed) == 1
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
    invocation = GraphInvocation(
        graph_id="failure-demo",
        execution_id="exec-pg-replica-race",
        input={"mode": "success"},
    )
    try:
        results = await asyncio.gather(
            *(engine.invoke(invocation) for engine in engines),
            return_exceptions=True,
        )
        assert len(
            [item for item in results if getattr(item, "status", None) == ResultStatus.COMPLETED]
        ) == 1
        record = await store.get_execution("exec-pg-replica-race")
        assert record.attempt_count == 1
    finally:
        await store.close()
