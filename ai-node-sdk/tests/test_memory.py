# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

from datetime import timedelta

import pytest
from dw_sdk import (
    BaseNode,
    InMemoryMemoryStore,
    MemoryContext,
    MemoryEntry,
    MemoryQuery,
    MemoryScope,
    MemoryService,
    NodeContext,
)
from dw_sdk.config.schemas import MemorySettings
from dw_sdk.contracts.envelopes import ExecutionMetadata, utcnow
from dw_sdk.errors.base import TechnicalError
from dw_sdk.testing import NodeTestHarness
from pydantic import BaseModel


def execution_metadata(
    execution_id: str = "exec-1",
    *,
    process_id: str | None = None,
    metadata: dict | None = None,
) -> ExecutionMetadata:
    return ExecutionMetadata(
        package_id="test-package",
        package_version="0.1.0",
        graph_id="memory-test",
        execution_id=execution_id,
        attempt_id="attempt-1",
        flowable_process_instance_id=process_id,
        metadata=dict(metadata or {}),
    )


def test_memory_scope_resolution_order():
    assert (
        MemoryScope.from_execution(execution_metadata(process_id="proc-1")).scope_id
        == "process:proc-1"
    )
    assert (
        MemoryScope.from_execution(
            execution_metadata(process_id="proc-1", metadata={"memory_scope": "custom-scope"})
        ).scope_id
        == "custom-scope"
    )
    assert (
        MemoryScope.from_execution(
            execution_metadata(metadata={"flowable_process_instance_id": "proc-2"})
        ).scope_id
        == "process:proc-2"
    )
    assert MemoryScope.from_execution(execution_metadata("exec-9")).scope_id == "execution:exec-9"


async def test_memory_service_load_remember_dedupe_and_budget():
    store = InMemoryMemoryStore()
    scope = MemoryScope(package_id="p", scope_id="process:p1")
    service = MemoryService(
        store,
        scope=scope,
        settings=MemorySettings(
            enabled=True,
            max_entries=10,
            max_context_chars=120,
            max_entry_chars=100,
        ),
        source_execution_id="exec-1",
        source_node_id="node-a",
    )
    first = await service.remember(
        "Customer prefers email.",
        kind="fact",
        key="preference",
        tags=["customer", "channel"],
        importance=0.9,
    )
    second = await service.remember(
        "Customer prefers email.",
        kind="fact",
        key="preference",
        tags=["customer"],
        importance=0.8,
    )
    assert first.id == second.id
    assert len(store._entries[(scope.package_id, scope.scope_id)]) == 1

    await service.remember(
        "Refund approved for order ord-1.",
        kind="decision",
        key="refund",
        tags=["customer"],
        importance=0.7,
    )
    context = await service.load()
    assert isinstance(context, MemoryContext)
    assert context.entries
    assert context.truncated is True
    assert len(context.render()) <= 120
    assert context.render().startswith("## Process memory")
    with pytest.raises(TechnicalError) as error:
        await service.remember("A" * 101, kind="fact")
    assert error.value.code == "VALIDATION_ERROR"


async def test_memory_service_missing_filter_and_disabled_behavior():
    store = InMemoryMemoryStore()
    scope = MemoryScope(package_id="p", scope_id="process:p1")
    settings = MemorySettings(enabled=True)
    service = MemoryService(store, scope=scope, settings=settings)
    await service.remember(
        "Order is shipped.",
        kind="fact",
        tags=["order"],
        namespace="orders",
    )
    await service.remember(
        "Customer is gold.",
        kind="fact",
        tags=["customer"],
        namespace="crm",
    )
    loaded = await service.load(namespace="orders", tags=["order"], query="shipped")
    assert [entry.content for entry in loaded.entries] == ["Order is shipped."]
    assert loaded.truncated is False
    assert await service.forget(loaded.entries[0].id) is True
    assert await service.load(namespace="orders") == MemoryContext(
        scope=scope, entries=[], text="", truncated=False, max_chars=settings.max_context_chars
    )

    disabled = MemoryService(
        None,
        scope=scope,
        settings=MemorySettings(enabled=False),
    )
    assert disabled.enabled is False
    assert (await disabled.load()).entries == []
    with pytest.raises(TechnicalError) as error:
        await disabled.remember("should fail")
    assert error.value.code == "MEMORY_DISABLED"


async def test_in_memory_store_filters_expiry_and_prune():
    store = InMemoryMemoryStore()
    scope = MemoryScope(package_id="p", scope_id="process:p1")
    now = utcnow()
    for index in range(3):
        await store.remember(
            MemoryEntry(
                package_id=scope.package_id,
                scope_id=scope.scope_id,
                content=f"entry-{index}",
                kind="fact" if index < 2 else "decision",
                tags=["a"] if index == 0 else [],
                importance=index / 2,
                created_at=now - timedelta(days=index),
                updated_at=now - timedelta(days=index),
                expires_at=now - timedelta(seconds=1) if index == 2 else None,
            )
        )
    loaded = await store.load(scope, MemoryQuery(limit=10))
    assert [entry.content for entry in loaded] == ["entry-1", "entry-0"]
    assert [
        entry.content
        for entry in await store.load(
            scope, MemoryQuery(kinds=["decision"], include_expired=True)
        )
    ] == ["entry-2"]
    assert [
        entry.content for entry in await store.load(scope, MemoryQuery(tags=["a"]))
    ] == ["entry-0"]
    assert [
        entry.content for entry in await store.load(scope, MemoryQuery(include_expired=True))
    ] == ["entry-2", "entry-1", "entry-0"]
    assert await store.prune(retention_days=30) == 1


class MemoryNodeInput(BaseModel):
    text: str


class MemoryNode(BaseNode[MemoryNodeInput, dict]):
    node_id = "memory-node"
    input_schema = MemoryNodeInput

    async def execute(self, input: MemoryNodeInput, context: NodeContext) -> dict:
        previous = await context.memory.load()
        await context.memory.remember(input.text, kind="fact", key="last-message")
        return {
            "scope": context.memory.scope.scope_id,
            "previous": previous.render(),
            "enabled": context.memory.enabled,
        }


async def test_node_context_memory_is_shared_by_flowable_process_scope():
    with NodeTestHarness(memory=InMemoryMemoryStore()) as harness:
        first = await harness.run(
            MemoryNode(),
            {"text": "First AI node wrote this."},
            execution=execution_metadata("exec-1", process_id="process-123"),
        )
        second = await harness.run(
            MemoryNode(),
            {"text": "Second AI node wrote this."},
            execution=execution_metadata("exec-2", process_id="process-123"),
        )
        other = await harness.run(
            MemoryNode(),
            {"text": "Other process."},
            execution=execution_metadata("exec-3", process_id="process-999"),
        )

    assert first["scope"] == "process:process-123"
    assert first["previous"] == ""
    assert "First AI node wrote this." in second["previous"]
    assert "First AI node wrote this." not in other["previous"]
    assert "Second AI node wrote this." not in other["previous"]


async def test_harness_memory_disabled_by_default():
    with NodeTestHarness() as harness:
        context = harness.make_scope().context_for("memory-node")
        assert context.memory.enabled is False
        assert (await context.memory.load()).entries == []
        with pytest.raises(TechnicalError) as error:
            await context.memory.remember("hello")
    assert error.value.code == "MEMORY_DISABLED"
