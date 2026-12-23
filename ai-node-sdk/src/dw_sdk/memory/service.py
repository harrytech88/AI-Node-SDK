# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Scope-bound memory service used by NodeContext."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from dw_sdk.config.schemas import MemorySettings
from dw_sdk.contracts.envelopes import utcnow
from dw_sdk.errors.base import ErrorCategory, TechnicalError, validation_error
from dw_sdk.memory.models import (
    MemoryContext,
    MemoryEntry,
    MemoryQuery,
    MemoryScope,
)
from dw_sdk.memory.store import MemoryStore
from dw_sdk.observability.telemetry import Telemetry


class MemoryService:
    """Scoped read/write API exposed as ``NodeContext.memory``.

    A service is bound to one ``MemoryScope`` and one Node execution for
    provenance/idempotency defaults. It does not keep a network connection of
    its own; the service-scoped ``MemoryStore`` is shared.
    """

    def __init__(
        self,
        store: MemoryStore | None,
        *,
        scope: MemoryScope,
        settings: MemorySettings,
        telemetry: Telemetry | None = None,
        source_execution_id: str | None = None,
        source_node_id: str | None = None,
    ) -> None:
        self._store = store
        self._scope = scope
        self._settings = settings
        self._telemetry = telemetry or Telemetry(enabled=False)
        self._source_execution_id = source_execution_id
        self._source_node_id = source_node_id

    @property
    def enabled(self) -> bool:
        return bool(self._settings.enabled and self._store is not None)

    @property
    def scope(self) -> MemoryScope:
        return self._scope

    def _disabled_error(self) -> TechnicalError:
        return TechnicalError(
            ErrorCategory.EXECUTION,
            "Process memory is not enabled for this deployment.",
            details={"reason": "memory_disabled"},
            retryable=False,
            code="MEMORY_DISABLED",
        )

    async def load(
        self,
        *,
        kinds: Sequence[str] | None = None,
        tags: Sequence[str] | None = None,
        namespace: str | None = None,
        query: str | None = None,
        limit: int | None = None,
        max_chars: int | None = None,
    ) -> MemoryContext:
        """Load selected memory entries and render a budgeted context."""

        if limit is not None and limit < 1:
            raise ValueError("limit must be >= 1")
        if max_chars is not None and max_chars < 1:
            raise ValueError("max_chars must be >= 1")
        limit_value = (
            self._settings.max_entries
            if limit is None
            else min(limit, self._settings.max_entries)
        )
        char_budget = (
            self._settings.max_context_chars
            if max_chars is None
            else min(max_chars, self._settings.max_context_chars)
        )
        if not self.enabled:
            return MemoryContext(
                scope=self._scope,
                entries=[],
                text="",
                truncated=False,
                max_chars=char_budget,
            )
        memory_query = MemoryQuery(
            namespace=namespace,
            kinds=list(kinds or []),
            tags=list(tags or []),
            text=query,
            limit=limit_value,
        )
        assert self._store is not None
        with self._telemetry.span(
            "memory.load",
            {
                "memory.scope": self._scope.label,
                "memory.kinds": ",".join(memory_query.kinds),
            },
        ):
            entries = await self._store.load(self._scope, memory_query)
            context = _build_context(self._scope, entries, char_budget)
            self._telemetry.increment(
                "memory.loads",
                attributes={"memory.empty": str(not entries).lower()},
            )
            return context

    async def remember(
        self,
        content: str,
        *,
        kind: str = "note",
        key: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        tags: Sequence[str] = (),
        importance: float = 0.5,
        namespace: str = "default",
        expires_at: datetime | None = None,
        dedupe_key: str | None = None,
    ) -> MemoryEntry:
        """Store or upsert one memory entry in the current scope."""

        if not self.enabled:
            raise self._disabled_error()
        text = content.strip()
        if not text:
            raise validation_error("Memory content is required")
        if len(text) > self._settings.max_entry_chars:
            raise validation_error(
                "Memory content exceeds max_entry_chars",
                length=len(text),
                max_entry_chars=self._settings.max_entry_chars,
            )
        assert self._store is not None
        effective_key = dedupe_key or key
        if effective_key is None and self._source_execution_id:
            digest = hashlib.sha256(
                f"{namespace}\0{kind}\0{text}".encode()
            ).hexdigest()[:24]
            effective_key = (
                f"{self._source_execution_id}:"
                f"{self._source_node_id or 'node'}:{digest}"
            )
        now = utcnow()
        entry = MemoryEntry(
            package_id=self._scope.package_id,
            scope_id=self._scope.scope_id,
            namespace=namespace,
            kind=kind,
            content=text,
            metadata=dict(metadata or {}),
            tags=[str(tag) for tag in tags],
            importance=importance,
            source_execution_id=self._source_execution_id,
            source_node_id=self._source_node_id,
            dedupe_key=effective_key,
            created_at=now,
            updated_at=now,
            expires_at=expires_at,
        )
        with self._telemetry.span(
            "memory.remember",
            {
                "memory.scope": self._scope.label,
                "memory.kind": kind,
            },
        ):
            saved = await self._store.remember(entry)
            self._telemetry.increment("memory.writes")
            return saved

    async def forget(self, entry_id: str) -> bool:
        """Delete one entry in the current scope."""

        if not self.enabled:
            raise self._disabled_error()
        assert self._store is not None
        return await self._store.forget(self._scope, entry_id)


def _render_entry(entry: MemoryEntry) -> str:
    suffix = f" [tags: {', '.join(entry.tags)}]" if entry.tags else ""
    return f"- [{entry.kind}] {entry.content.strip()}{suffix}"


def _build_context(
    scope: MemoryScope,
    entries: Sequence[MemoryEntry],
    max_chars: int,
) -> MemoryContext:
    if not entries:
        return MemoryContext(
            scope=scope,
            entries=[],
            text="",
            truncated=False,
            max_chars=max_chars,
        )
    header = f"## Process memory (scope: {scope.label})"
    if len(header) >= max_chars:
        return MemoryContext(
            scope=scope,
            entries=[],
            text="",
            truncated=True,
            max_chars=max_chars,
        )
    used = len(header)
    selected: list[MemoryEntry] = []
    truncated = False
    for entry in entries:
        line = _render_entry(entry)
        cost = 1 + len(line)
        if used + cost > max_chars:
            truncated = True
            continue
        selected.append(entry)
        used += cost
    if not selected:
        return MemoryContext(
            scope=scope,
            entries=[],
            text="",
            truncated=truncated,
            max_chars=max_chars,
        )
    selected.sort(key=lambda item: item.created_at)
    text = "\n".join([header, *[_render_entry(item) for item in selected]])
    return MemoryContext(
        scope=scope,
        entries=selected,
        text=text,
        truncated=truncated,
        max_chars=max_chars,
    )
