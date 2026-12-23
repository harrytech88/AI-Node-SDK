# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""PostgreSQL process-memory store."""

from __future__ import annotations

from datetime import timedelta

import asyncpg
from dw_sdk.contracts.envelopes import utcnow
from dw_sdk.memory.models import MemoryEntry, MemoryQuery, MemoryScope
from dw_sdk.observability.telemetry import Telemetry

from ai_node_service.metrics import MetricsRegistry
from ai_node_service.persistence.postgres import (
    _MEMORY_SCHEMA,
    _connection_init,
    _dsn,
    _quote_identifier,
    _schema_name,
)


def _entry(row: asyncpg.Record) -> MemoryEntry:
    return MemoryEntry(
        id=row["id"],
        package_id=row["package_id"],
        scope_id=row["scope_id"],
        namespace=row["namespace"],
        kind=row["kind"],
        content=row["content"],
        metadata=row["metadata"] or {},
        tags=list(row["tags"] or []),
        importance=row["importance"],
        source_execution_id=row["source_execution_id"],
        source_node_id=row["source_node_id"],
        dedupe_key=row["dedupe_key"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        expires_at=row["expires_at"],
    )


def _count(result: str) -> int:
    try:
        return int(result.split()[-1])
    except (ValueError, IndexError):
        return 0


class PostgresMemoryStore:
    """Shared, durable memory store backed by ``dw_memory_entries``."""

    def __init__(
        self,
        dsn: str,
        *,
        min_size: int = 1,
        max_size: int = 10,
        command_timeout: float | None = None,
        schema_name: str = "public",
        metrics: MetricsRegistry | None = None,
        telemetry: Telemetry | None = None,
    ) -> None:
        if not dsn:
            raise ValueError("PostgreSQL DSN is required")
        self._dsn = _dsn(dsn)
        self._min_size = min_size
        self._max_size = max_size
        self._command_timeout = command_timeout
        self._schema_name = _schema_name(schema_name)
        self._metrics = metrics
        self._telemetry = telemetry
        self._pool: asyncpg.Pool | None = None

    @property
    def pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("PostgresMemoryStore is not initialized")
        return self._pool

    async def initialize(self) -> None:
        if self._schema_name != "public":
            bootstrap = await asyncpg.connect(self._dsn)
            try:
                await bootstrap.execute(
                    f"CREATE SCHEMA IF NOT EXISTS {_quote_identifier(self._schema_name)}"
                )
            finally:
                await bootstrap.close()
        self._pool = await asyncpg.create_pool(
            self._dsn,
            min_size=self._min_size,
            max_size=self._max_size,
            command_timeout=self._command_timeout,
            init=_connection_init(self._schema_name, self._metrics, self._telemetry),
        )
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                await connection.execute("SELECT pg_advisory_xact_lock($1)", 984323)
                await connection.execute(_MEMORY_SCHEMA)

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def ping(self) -> bool:
        try:
            async with self.pool.acquire() as connection:
                return (await connection.fetchval("SELECT 1")) == 1
        except Exception:
            return False

    async def remember(self, entry: MemoryEntry) -> MemoryEntry:
        async with self.pool.acquire() as connection:
            if entry.dedupe_key:
                row = await connection.fetchrow(
                    """
                    INSERT INTO dw_memory_entries (
                      id, package_id, scope_id, namespace, kind, content,
                      metadata, tags, importance, source_execution_id,
                      source_node_id, dedupe_key, created_at, updated_at, expires_at
                    ) VALUES (
                      $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15
                    )
                    ON CONFLICT (package_id, scope_id, namespace, dedupe_key)
                    WHERE dedupe_key IS NOT NULL
                    DO UPDATE SET
                      kind = EXCLUDED.kind,
                      content = EXCLUDED.content,
                      metadata = EXCLUDED.metadata,
                      tags = EXCLUDED.tags,
                      importance = EXCLUDED.importance,
                      source_execution_id = EXCLUDED.source_execution_id,
                      source_node_id = EXCLUDED.source_node_id,
                      updated_at = EXCLUDED.updated_at,
                      expires_at = EXCLUDED.expires_at
                    RETURNING *
                    """,
                    entry.id,
                    entry.package_id,
                    entry.scope_id,
                    entry.namespace,
                    entry.kind,
                    entry.content,
                    entry.metadata,
                    entry.tags,
                    entry.importance,
                    entry.source_execution_id,
                    entry.source_node_id,
                    entry.dedupe_key,
                    entry.created_at,
                    entry.updated_at,
                    entry.expires_at,
                )
            else:
                row = await connection.fetchrow(
                    """
                    INSERT INTO dw_memory_entries (
                      id, package_id, scope_id, namespace, kind, content,
                      metadata, tags, importance, source_execution_id,
                      source_node_id, dedupe_key, created_at, updated_at, expires_at
                    ) VALUES (
                      $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15
                    )
                    RETURNING *
                    """,
                    entry.id,
                    entry.package_id,
                    entry.scope_id,
                    entry.namespace,
                    entry.kind,
                    entry.content,
                    entry.metadata,
                    entry.tags,
                    entry.importance,
                    entry.source_execution_id,
                    entry.source_node_id,
                    entry.dedupe_key,
                    entry.created_at,
                    entry.updated_at,
                    entry.expires_at,
                )
        if row is None:  # pragma: no cover - defensive
            raise RuntimeError("Memory entry was not persisted")
        return _entry(row)

    async def load(
        self, scope: MemoryScope, query: MemoryQuery | None = None
    ) -> list[MemoryEntry]:
        query = query or MemoryQuery()
        conditions = ["package_id = $1", "scope_id = $2"]
        args: list[object] = [scope.package_id, scope.scope_id]
        if query.namespace is not None:
            args.append(query.namespace)
            conditions.append(f"namespace = ${len(args)}")
        if query.kinds:
            args.append(list(query.kinds))
            conditions.append(f"kind = ANY(${len(args)})")
        if query.tags:
            args.append(list(query.tags))
            conditions.append(f"tags @> ${len(args)}::jsonb")
        if query.text:
            args.append(f"%{query.text}%")
            conditions.append(f"content ILIKE ${len(args)}")
        if not query.include_expired:
            args.append(utcnow())
            conditions.append(
                f"(expires_at IS NULL OR expires_at > ${len(args)})"
            )
        args.append(query.limit)
        sql = (
            "SELECT * FROM dw_memory_entries WHERE "
            + " AND ".join(conditions)
            + " ORDER BY importance DESC, created_at DESC LIMIT "
            + f"${len(args)}"
        )
        async with self.pool.acquire() as connection:
            rows = await connection.fetch(sql, *args)
        return [_entry(row) for row in rows]

    async def forget(self, scope: MemoryScope, entry_id: str) -> bool:
        async with self.pool.acquire() as connection:
            result = await connection.execute(
                """
                DELETE FROM dw_memory_entries
                WHERE package_id = $1 AND scope_id = $2 AND id = $3
                """,
                scope.package_id,
                scope.scope_id,
                entry_id,
            )
        return _count(result) > 0

    async def prune(self, *, retention_days: int) -> int:
        now = utcnow()
        cutoff = now - timedelta(days=retention_days)
        async with self.pool.acquire() as connection:
            result = await connection.execute(
                """
                DELETE FROM dw_memory_entries
                WHERE (expires_at IS NOT NULL AND expires_at <= $1)
                   OR created_at < $2
                """,
                now,
                cutoff,
            )
        return _count(result)
