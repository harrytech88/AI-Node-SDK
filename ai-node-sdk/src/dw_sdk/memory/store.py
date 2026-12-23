# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""MemoryStore protocol and an in-memory implementation for tests/local use."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Protocol

from dw_sdk.contracts.envelopes import utcnow
from dw_sdk.memory.models import MemoryEntry, MemoryQuery, MemoryScope


class MemoryStore(Protocol):
    async def initialize(self) -> None: ...

    async def close(self) -> None: ...

    async def ping(self) -> bool: ...

    async def remember(self, entry: MemoryEntry) -> MemoryEntry: ...

    async def load(
        self, scope: MemoryScope, query: MemoryQuery | None = None
    ) -> list[MemoryEntry]: ...

    async def forget(self, scope: MemoryScope, entry_id: str) -> bool: ...

    async def prune(self, *, retention_days: int) -> int: ...


class InMemoryMemoryStore:
    """Non-durable memory store for unit tests and local development."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._entries: dict[tuple[str, str], list[MemoryEntry]] = {}

    async def initialize(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def ping(self) -> bool:
        return True

    @staticmethod
    def _key(scope: MemoryScope) -> tuple[str, str]:
        return (scope.package_id, scope.scope_id)

    async def remember(self, entry: MemoryEntry) -> MemoryEntry:
        async with self._lock:
            entries = self._entries.setdefault(
                self._key(
                    MemoryScope(package_id=entry.package_id, scope_id=entry.scope_id)
                ),
                [],
            )
            if entry.dedupe_key:
                for index, existing in enumerate(entries):
                    if (
                        existing.namespace == entry.namespace
                        and existing.dedupe_key == entry.dedupe_key
                    ):
                        updated = entry.model_copy(
                            update={
                                "id": existing.id,
                                "created_at": existing.created_at,
                            }
                        )
                        entries[index] = updated.model_copy(deep=True)
                        return updated.model_copy(deep=True)
            entries.append(entry.model_copy(deep=True))
            return entry.model_copy(deep=True)

    async def load(
        self, scope: MemoryScope, query: MemoryQuery | None = None
    ) -> list[MemoryEntry]:
        query = query or MemoryQuery()
        now = utcnow()
        text_filter = (query.text or "").casefold()
        async with self._lock:
            entries = [
                entry.model_copy(deep=True)
                for entry in self._entries.get(self._key(scope), [])
            ]
        selected = []
        for entry in entries:
            if query.namespace is not None and entry.namespace != query.namespace:
                continue
            if query.kinds and entry.kind not in query.kinds:
                continue
            if query.tags and not all(tag in entry.tags for tag in query.tags):
                continue
            if text_filter and text_filter not in entry.content.casefold():
                continue
            if not query.include_expired and entry.is_expired(now):
                continue
            selected.append(entry)
        selected.sort(
            key=lambda item: (item.importance, item.created_at),
            reverse=True,
        )
        return selected[: query.limit]

    async def forget(self, scope: MemoryScope, entry_id: str) -> bool:
        async with self._lock:
            entries = self._entries.get(self._key(scope))
            if not entries:
                return False
            for index, entry in enumerate(entries):
                if entry.id == entry_id:
                    del entries[index]
                    return True
            return False

    async def prune(self, *, retention_days: int) -> int:
        now = utcnow()
        cutoff = now - timedelta(days=retention_days)
        removed = 0
        async with self._lock:
            for key in list(self._entries):
                kept = []
                for entry in self._entries[key]:
                    if entry.is_expired(now) or entry.created_at < cutoff:
                        removed += 1
                    else:
                        kept.append(entry)
                self._entries[key] = kept
        return removed
