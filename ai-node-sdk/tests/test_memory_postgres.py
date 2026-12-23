# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Postgres memory-store integration tests (skipped without DW_TEST_POSTGRES_DSN)."""

from __future__ import annotations

import os
import uuid

import pytest
from dw_sdk.memory.models import MemoryEntry, MemoryQuery, MemoryScope
from dw_sdk.memory.store import InMemoryMemoryStore

DSN = os.environ.get("DW_TEST_POSTGRES_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="DW_TEST_POSTGRES_DSN not configured")


@pytest.fixture(params=["memory", "postgres"])
async def memory_store(request):
    if request.param == "memory":
        backend = InMemoryMemoryStore()
    else:
        from ai_node_service.persistence.memory import PostgresMemoryStore

        backend = PostgresMemoryStore(DSN)
    await backend.initialize()
    yield backend
    await backend.close()


async def test_memory_store_conformance_dedupe_scope_and_retention(memory_store):
    scope = MemoryScope(package_id="p", scope_id=f"process:{uuid.uuid4()}")
    other_scope = MemoryScope(package_id="p", scope_id=f"process:{uuid.uuid4()}")
    first = MemoryEntry(
        package_id=scope.package_id,
        scope_id=scope.scope_id,
        namespace="default",
        kind="fact",
        content="Customer prefers email.",
        tags=["customer"],
        importance=0.9,
        dedupe_key="preference",
    )
    saved = await memory_store.remember(first)
    updated = first.model_copy(
        update={
            "content": "Customer prefers phone.",
            "importance": 0.8,
        }
    )
    saved_again = await memory_store.remember(updated)
    assert saved_again.id == saved.id
    loaded = await memory_store.load(scope, MemoryQuery(limit=10))
    assert len(loaded) == 1
    assert loaded[0].content == "Customer prefers phone."

    await memory_store.remember(
        MemoryEntry(
            package_id=other_scope.package_id,
            scope_id=other_scope.scope_id,
            content="Other process memory.",
        )
    )
    assert (await memory_store.load(other_scope))[0].content == "Other process memory."
    assert await memory_store.forget(scope, saved.id) is True
    assert await memory_store.load(scope) == []
    await memory_store.remember(
        MemoryEntry(
            package_id=scope.package_id,
            scope_id=scope.scope_id,
            content="Expired",
            expires_at=first.created_at.replace(year=2000),
        )
    )
    assert await memory_store.prune(retention_days=30) >= 1
