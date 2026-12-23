# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""PostgreSQL execution coordination store with atomic resume claims."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import datetime, timedelta

import asyncpg
from dw_sdk.contracts.envelopes import InboundEvent, utcnow
from dw_sdk.errors.base import concurrency_error, internal_error
from dw_sdk.execution.models import (
    AttemptClaim,
    AttemptRecord,
    AttemptStatus,
    CorrelationRecord,
    CorrelationStatus,
    ExecutionRecord,
    ExecutionStatus,
    InboxEventRecord,
    InboxStatus,
    OutboxRecord,
    OutboxStatus,
    PendingInvocationRecord,
    PendingInvocationStatus,
)
from dw_sdk.execution.state import assert_transition
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.observability.tracing import TraceEvent

from ai_node_service.metrics import MetricsRegistry

_BOOTSTRAP = """
CREATE TABLE IF NOT EXISTS dw_schema_migrations (
  version integer PRIMARY KEY,
  applied_at timestamptz NOT NULL
);
"""

_BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS dw_executions (
  execution_id text PRIMARY KEY,
  graph_id text NOT NULL,
  package_id text NOT NULL,
  package_version text NOT NULL,
  compatibility_id text NOT NULL,
  status text NOT NULL,
  thread_id text NOT NULL,
  current_attempt_id text,
  attempt_count integer NOT NULL DEFAULT 0,
  resume_mode text,
  last_trigger text,
  correlation_id text,
  error_code text,
  error_retryable boolean,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  final_output jsonb,
  created_at timestamptz NOT NULL,
  updated_at timestamptz NOT NULL,
  suspended_at timestamptz,
  expires_at timestamptz,
  lease_until timestamptz,
  claimed_by text
);
CREATE INDEX IF NOT EXISTS dw_executions_status_idx ON dw_executions(status);
CREATE INDEX IF NOT EXISTS dw_executions_expiry_idx ON dw_executions(expires_at);

CREATE TABLE IF NOT EXISTS dw_attempts (
  attempt_id text PRIMARY KEY,
  execution_id text NOT NULL REFERENCES dw_executions(execution_id) ON DELETE CASCADE,
  attempt_number integer NOT NULL,
  status text NOT NULL,
  trigger text NOT NULL,
  resume_mode text,
  started_at timestamptz NOT NULL,
  finished_at timestamptz,
  lease_until timestamptz,
  error_code text,
  error_retryable boolean
);
CREATE INDEX IF NOT EXISTS dw_attempts_execution_idx ON dw_attempts(execution_id);

CREATE TABLE IF NOT EXISTS dw_correlations (
  id bigserial PRIMARY KEY,
  correlation_id text NOT NULL,
  event_type text NOT NULL,
  execution_id text NOT NULL REFERENCES dw_executions(execution_id) ON DELETE CASCADE,
  attempt_id text,
  status text NOT NULL,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL,
  updated_at timestamptz NOT NULL,
  expires_at timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS dw_correlations_waiting_unique
  ON dw_correlations(correlation_id, event_type) WHERE status = 'WAITING';
CREATE INDEX IF NOT EXISTS dw_correlations_lookup_idx
  ON dw_correlations(correlation_id, event_type, status);

CREATE TABLE IF NOT EXISTS dw_event_inbox (
  event_id text PRIMARY KEY,
  correlation_id text NOT NULL,
  event_type text NOT NULL,
  occurred_at timestamptz NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  source text,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  status text NOT NULL,
  attempts integer NOT NULL DEFAULT 0,
  last_error text,
  quarantine_reason text,
  next_attempt_at timestamptz,
  last_attempt_at timestamptz,
  received_at timestamptz NOT NULL,
  processed_at timestamptz
);
ALTER TABLE dw_event_inbox ADD COLUMN IF NOT EXISTS quarantine_reason text;
ALTER TABLE dw_event_inbox ADD COLUMN IF NOT EXISTS next_attempt_at timestamptz;
ALTER TABLE dw_event_inbox ADD COLUMN IF NOT EXISTS last_attempt_at timestamptz;
CREATE INDEX IF NOT EXISTS dw_event_inbox_status_idx ON dw_event_inbox(status, next_attempt_at, received_at);

CREATE TABLE IF NOT EXISTS dw_outbox (
  id bigserial PRIMARY KEY,
  topic text NOT NULL,
  payload jsonb NOT NULL,
  status text NOT NULL,
  attempts integer NOT NULL DEFAULT 0,
  last_error text,
  created_at timestamptz NOT NULL,
  published_at timestamptz
);
CREATE INDEX IF NOT EXISTS dw_outbox_status_idx ON dw_outbox(status, id);

CREATE TABLE IF NOT EXISTS dw_trace_events (
  id bigserial PRIMARY KEY,
  execution_id text NOT NULL REFERENCES dw_executions(execution_id) ON DELETE CASCADE,
  attempt_id text NOT NULL,
  graph_id text NOT NULL,
  node_id text,
  event_type text NOT NULL,
  status text NOT NULL,
  timestamp timestamptz NOT NULL,
  duration_ms double precision,
  input jsonb,
  output jsonb,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  error_code text
);
CREATE INDEX IF NOT EXISTS dw_trace_events_execution_idx
  ON dw_trace_events(execution_id, id);
"""

_ADDITIVE_MIGRATIONS = """
CREATE INDEX IF NOT EXISTS dw_executions_updated_idx ON dw_executions(updated_at);
CREATE INDEX IF NOT EXISTS dw_event_inbox_received_idx ON dw_event_inbox(received_at);
CREATE INDEX IF NOT EXISTS dw_outbox_created_idx ON dw_outbox(created_at);
"""

_ASYNC_INVOCATION_QUEUE = """
CREATE TABLE IF NOT EXISTS dw_pending_invocations (
  execution_id text PRIMARY KEY REFERENCES dw_executions(execution_id) ON DELETE CASCADE,
  graph_id text NOT NULL,
  input jsonb NOT NULL DEFAULT '{}'::jsonb,
  artifacts jsonb NOT NULL DEFAULT '[]'::jsonb,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  status text NOT NULL,
  attempts integer NOT NULL DEFAULT 0,
  next_attempt_at timestamptz,
  claimed_by text,
  lease_until timestamptz,
  last_error text,
  created_at timestamptz NOT NULL,
  updated_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS dw_pending_invocations_claim_idx
  ON dw_pending_invocations(status, next_attempt_at, created_at);
"""

_MEMORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS dw_memory_entries (
  id text PRIMARY KEY,
  package_id text NOT NULL,
  scope_id text NOT NULL,
  namespace text NOT NULL DEFAULT 'default',
  kind text NOT NULL,
  content text NOT NULL,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  tags jsonb NOT NULL DEFAULT '[]'::jsonb,
  importance double precision NOT NULL DEFAULT 0.5,
  source_execution_id text,
  source_node_id text,
  dedupe_key text,
  created_at timestamptz NOT NULL,
  updated_at timestamptz NOT NULL,
  expires_at timestamptz
);
CREATE INDEX IF NOT EXISTS dw_memory_entries_scope_idx
  ON dw_memory_entries(package_id, scope_id, created_at);
CREATE INDEX IF NOT EXISTS dw_memory_entries_scope_kind_idx
  ON dw_memory_entries(package_id, scope_id, kind);
CREATE INDEX IF NOT EXISTS dw_memory_entries_expiry_idx
  ON dw_memory_entries(expires_at);
CREATE UNIQUE INDEX IF NOT EXISTS dw_memory_entries_dedupe_idx
  ON dw_memory_entries(package_id, scope_id, namespace, dedupe_key)
  WHERE dedupe_key IS NOT NULL;
"""

# Ordered, additive schema migrations. Never edit an already-released entry;
# append a new tuple instead. Every migration runs once inside the bootstrap
# advisory lock and is recorded in dw_schema_migrations.
MIGRATIONS: tuple[tuple[int, str], ...] = (
    (1, _BASE_SCHEMA),
    (2, _ADDITIVE_MIGRATIONS),
    (3, _ASYNC_INVOCATION_QUEUE),
    (4, _MEMORY_SCHEMA),
)
SCHEMA_VERSION = MIGRATIONS[-1][0]


def _dsn(value: str) -> str:
    return value.replace("postgresql+asyncpg://", "postgresql://")


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _schema_name(value: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise ValueError(
            "database.schema_name must be a simple PostgreSQL identifier "
            "(letters, digits, underscore; must not start with a digit)"
        )
    return value


def _quote_identifier(value: str) -> str:
    return f'"{value}"'


def _query_operation(query: str) -> str:
    tokens = query.lstrip().split(None, 1)
    return tokens[0].upper() if tokens and tokens[0].isalpha() else "OTHER"


def _query_logger(
    metrics: MetricsRegistry | None, telemetry: Telemetry | None
):
    def record(logged: asyncpg.LoggedQuery) -> None:
        operation = _query_operation(logged.query)
        status = "error" if logged.exception is not None else "ok"
        labels = {"db.system": "postgresql", "db.operation": operation, "db.status": status}
        try:
            if metrics is not None:
                metrics.increment("db_queries_total", labels)
                metrics.observe(
                    "db_query_duration_seconds",
                    logged.elapsed,
                    {"db.operation": operation},
                )
            if telemetry is not None:
                telemetry.increment("db.queries", attributes=labels)
                telemetry.record_histogram(
                    "db.query.duration_ms", logged.elapsed * 1000.0, attributes=labels
                )
                telemetry.record_completed_span(
                    "db.query",
                    logged.elapsed * 1000.0,
                    {
                        "db.system": "postgresql",
                        "db.operation": operation,
                        "db.status": status,
                    },
                    error=logged.exception is not None,
                )
        except Exception:  # instrumentation must never break the request
            pass

    return record


def _connection_init(
    schema_name: str,
    metrics: MetricsRegistry | None = None,
    telemetry: Telemetry | None = None,
):
    async def init(connection: asyncpg.Connection) -> None:
        if schema_name != "public":
            await connection.execute(
                f"SET search_path TO {_quote_identifier(schema_name)}, public"
            )
        await connection.set_type_codec(
            "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
        )
        if metrics is not None or telemetry is not None:
            connection.add_query_logger(_query_logger(metrics, telemetry))

    return init


def _execution(row: asyncpg.Record) -> ExecutionRecord:
    return ExecutionRecord(
        execution_id=row["execution_id"],
        graph_id=row["graph_id"],
        package_id=row["package_id"],
        package_version=row["package_version"],
        compatibility_id=row["compatibility_id"],
        status=ExecutionStatus(row["status"]),
        thread_id=row["thread_id"],
        current_attempt_id=row["current_attempt_id"],
        attempt_count=row["attempt_count"],
        resume_mode=row["resume_mode"],
        last_trigger=row["last_trigger"],
        correlation_id=row["correlation_id"],
        error_code=row["error_code"],
        error_retryable=row["error_retryable"],
        metadata=row["metadata"] or {},
        final_output=row["final_output"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        suspended_at=row["suspended_at"],
        expires_at=row["expires_at"],
        lease_until=row["lease_until"],
        claimed_by=row["claimed_by"],
    )


def _attempt(row: asyncpg.Record) -> AttemptRecord:
    return AttemptRecord(
        attempt_id=row["attempt_id"],
        execution_id=row["execution_id"],
        attempt_number=row["attempt_number"],
        status=AttemptStatus(row["status"]),
        trigger=row["trigger"],
        resume_mode=row["resume_mode"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        lease_until=row["lease_until"],
        error_code=row["error_code"],
        error_retryable=row["error_retryable"],
    )


def _correlation(row: asyncpg.Record) -> CorrelationRecord:
    return CorrelationRecord(
        correlation_id=row["correlation_id"],
        event_type=row["event_type"],
        execution_id=row["execution_id"],
        attempt_id=row["attempt_id"],
        status=CorrelationStatus(row["status"]),
        metadata=row["metadata"] or {},
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        expires_at=row["expires_at"],
    )


def _inbox(row: asyncpg.Record) -> InboxEventRecord:
    return InboxEventRecord(
        event_id=row["event_id"],
        correlation_id=row["correlation_id"],
        event_type=row["event_type"],
        occurred_at=row["occurred_at"],
        payload=row["payload"] or {},
        source=row["source"],
        metadata=row["metadata"] or {},
        status=InboxStatus(row["status"]),
        attempts=row["attempts"],
        last_error=row["last_error"],
        quarantine_reason=row["quarantine_reason"],
        next_attempt_at=row["next_attempt_at"],
        last_attempt_at=row["last_attempt_at"],
        received_at=row["received_at"],
        processed_at=row["processed_at"],
    )


def _trace(row: asyncpg.Record) -> TraceEvent:
    return TraceEvent(
        id=row["id"],
        execution_id=row["execution_id"],
        attempt_id=row["attempt_id"],
        graph_id=row["graph_id"],
        node_id=row["node_id"],
        event_type=row["event_type"],
        status=row["status"],
        timestamp=row["timestamp"],
        duration_ms=row["duration_ms"],
        input=row["input"],
        output=row["output"],
        metadata=row["metadata"] or {},
        error_code=row["error_code"],
    )


def _pending_invocation(row: asyncpg.Record) -> PendingInvocationRecord:
    return PendingInvocationRecord(
        execution_id=row["execution_id"],
        graph_id=row["graph_id"],
        input=row["input"] or {},
        artifacts=row["artifacts"] or [],
        metadata=row["metadata"] or {},
        status=PendingInvocationStatus(row["status"]),
        attempts=row["attempts"],
        next_attempt_at=row["next_attempt_at"],
        claimed_by=row["claimed_by"],
        lease_until=row["lease_until"],
        last_error=row["last_error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _outbox(row: asyncpg.Record) -> OutboxRecord:
    return OutboxRecord(
        id=row["id"],
        topic=row["topic"],
        payload=row["payload"],
        status=OutboxStatus(row["status"]),
        attempts=row["attempts"],
        last_error=row["last_error"],
        created_at=row["created_at"],
        published_at=row["published_at"],
    )


class PostgresExecutionStore:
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
            raise RuntimeError("PostgresExecutionStore is not initialized")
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
            # Multiple service replicas and the Flowable worker may initialize at
            # the same time. Serialize DDL to avoid PostgreSQL catalog races
            # (CREATE TABLE IF NOT EXISTS is not fully concurrency-safe).
            async with connection.transaction():
                await connection.execute("SELECT pg_advisory_xact_lock($1)", 984321)
                await connection.execute(_BOOTSTRAP)
                rows = await connection.fetch("SELECT version FROM dw_schema_migrations")
                applied = {row["version"] for row in rows}
                for version, migration in MIGRATIONS:
                    if version in applied:
                        continue
                    await connection.execute(migration)
                    await connection.execute(
                        "INSERT INTO dw_schema_migrations(version, applied_at) "
                        "VALUES ($1, $2) ON CONFLICT (version) DO NOTHING",
                        version,
                        utcnow(),
                    )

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

    async def create_execution(self, record: ExecutionRecord) -> ExecutionRecord:
        async with self.pool.acquire() as connection:
            await connection.execute(
                """
                INSERT INTO dw_executions (
                  execution_id, graph_id, package_id, package_version, compatibility_id,
                  status, thread_id, current_attempt_id, attempt_count, resume_mode,
                  last_trigger, correlation_id, error_code, error_retryable, metadata,
                  final_output, created_at, updated_at, suspended_at, expires_at,
                  lease_until, claimed_by
                ) VALUES (
                  $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21,$22
                ) ON CONFLICT (execution_id) DO NOTHING
                """,
                record.execution_id,
                record.graph_id,
                record.package_id,
                record.package_version,
                record.compatibility_id,
                record.status.value,
                record.thread_id,
                record.current_attempt_id,
                record.attempt_count,
                record.resume_mode,
                record.last_trigger,
                record.correlation_id,
                record.error_code,
                record.error_retryable,
                record.metadata,
                record.final_output,
                record.created_at,
                record.updated_at,
                record.suspended_at,
                record.expires_at,
                record.lease_until,
                record.claimed_by,
            )
            row = await connection.fetchrow(
                "SELECT * FROM dw_executions WHERE execution_id = $1", record.execution_id
            )
        if row is None:  # pragma: no cover - defensive
            raise internal_error("Execution could not be created")
        return _execution(row)

    async def get_execution(self, execution_id: str) -> ExecutionRecord | None:
        async with self.pool.acquire() as connection:
            row = await connection.fetchrow(
                "SELECT * FROM dw_executions WHERE execution_id = $1", execution_id
            )
        return _execution(row) if row else None

    async def list_executions(
        self, *, status: ExecutionStatus | None = None, limit: int = 100
    ) -> list[ExecutionRecord]:
        async with self.pool.acquire() as connection:
            if status is None:
                rows = await connection.fetch(
                    "SELECT * FROM dw_executions ORDER BY created_at DESC LIMIT $1", limit
                )
            else:
                rows = await connection.fetch(
                    "SELECT * FROM dw_executions WHERE status=$1 ORDER BY created_at DESC LIMIT $2",
                    status.value,
                    limit,
                )
        return [_execution(row) for row in rows]

    async def list_attempts(self, execution_id: str, *, limit: int = 100) -> list[AttemptRecord]:
        async with self.pool.acquire() as connection:
            rows = await connection.fetch(
                "SELECT * FROM dw_attempts WHERE execution_id=$1 ORDER BY attempt_number ASC LIMIT $2",
                execution_id,
                max(1, min(limit, 500)),
            )
        return [_attempt(row) for row in rows]

    async def enqueue_invocation(self, record: PendingInvocationRecord) -> None:
        async with self.pool.acquire() as connection:
            await connection.execute(
                """
                INSERT INTO dw_pending_invocations (
                  execution_id, graph_id, input, artifacts, metadata, status,
                  attempts, next_attempt_at, created_at, updated_at
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)
                ON CONFLICT (execution_id) DO NOTHING
                """,
                record.execution_id,
                record.graph_id,
                record.input,
                record.artifacts,
                record.metadata,
                record.status.value,
                record.attempts,
                record.next_attempt_at,
                record.created_at,
                record.updated_at,
            )

    async def claim_pending_invocations(
        self, *, worker_id: str, lease_seconds: float, limit: int = 20
    ) -> list[PendingInvocationRecord]:
        now = utcnow()
        lease_until = now + timedelta(seconds=lease_seconds)
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                rows = await connection.fetch(
                    """
                    WITH candidates AS (
                      SELECT execution_id
                      FROM dw_pending_invocations
                      WHERE (
                        status='PENDING'
                        AND (next_attempt_at IS NULL OR next_attempt_at <= $1)
                      ) OR (
                        status='RUNNING'
                        AND lease_until IS NOT NULL
                        AND lease_until <= $1
                      )
                      ORDER BY created_at ASC
                      FOR UPDATE SKIP LOCKED
                      LIMIT $2
                    )
                    UPDATE dw_pending_invocations AS queue
                    SET status='RUNNING', claimed_by=$3, lease_until=$4,
                        attempts=queue.attempts + 1, updated_at=$1
                    FROM candidates
                    WHERE queue.execution_id = candidates.execution_id
                    RETURNING queue.*
                    """,
                    now,
                    max(1, min(limit, 100)),
                    worker_id,
                    lease_until,
                )
        return [_pending_invocation(row) for row in rows]

    async def finish_pending_invocation(
        self,
        execution_id: str,
        *,
        status: PendingInvocationStatus,
        error: str | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        now = utcnow()
        next_attempt = (
            now + timedelta(seconds=max(0.0, retry_after_seconds))
            if status == PendingInvocationStatus.PENDING and retry_after_seconds is not None
            else None
        )
        async with self.pool.acquire() as connection:
            await connection.execute(
                """
                UPDATE dw_pending_invocations SET status=$2, last_error=$3,
                  next_attempt_at=$4, claimed_by=NULL, lease_until=NULL, updated_at=$5
                WHERE execution_id=$1
                """,
                execution_id,
                status.value,
                error,
                next_attempt,
                now,
            )

    async def claim_attempt(
        self,
        execution_id: str,
        *,
        attempt_id: str,
        trigger: str,
        resume_mode: str | None,
        from_statuses: Sequence[ExecutionStatus],
        lease_seconds: float,
        worker_id: str,
    ) -> AttemptClaim | None:
        now = utcnow()
        lease_until = now + timedelta(seconds=lease_seconds)
        statuses = [status.value for status in from_statuses]
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    "SELECT * FROM dw_executions WHERE execution_id=$1 FOR UPDATE",
                    execution_id,
                )
                if row is None or row["status"] not in statuses:
                    return None
                if row["lease_until"] is not None and row["lease_until"] > now:
                    return None
                assert_transition(ExecutionStatus(row["status"]), ExecutionStatus.RUNNING)
                attempt_number = row["attempt_count"] + 1
                updated = await connection.fetchrow(
                    """
                    UPDATE dw_executions SET
                      status='RUNNING', current_attempt_id=$2, attempt_count=$3,
                      resume_mode=$4, last_trigger=$5, lease_until=$6, claimed_by=$7,
                      error_code=NULL, error_retryable=NULL, updated_at=$8
                    WHERE execution_id=$1
                    RETURNING *
                    """,
                    execution_id,
                    attempt_id,
                    attempt_number,
                    resume_mode,
                    trigger,
                    lease_until,
                    worker_id,
                    now,
                )
                await connection.execute(
                    """
                    INSERT INTO dw_attempts (
                      attempt_id, execution_id, attempt_number, status, trigger,
                      resume_mode, started_at, lease_until
                    ) VALUES ($1,$2,$3,'RUNNING',$4,$5,$6,$7)
                    """,
                    attempt_id,
                    execution_id,
                    attempt_number,
                    trigger,
                    resume_mode,
                    now,
                    lease_until,
                )
        return AttemptClaim(execution=_execution(updated), attempt=AttemptRecord(
            attempt_id=attempt_id,
            execution_id=execution_id,
            attempt_number=attempt_number,
            status=AttemptStatus.RUNNING,
            trigger=trigger,
            resume_mode=resume_mode,
            started_at=now,
            lease_until=lease_until,
        ))

    async def touch_attempt(
        self, execution_id: str, attempt_id: str, *, lease_seconds: float
    ) -> bool:
        now = utcnow()
        lease_until = now + timedelta(seconds=lease_seconds)
        async with self.pool.acquire() as connection:
            result = await connection.execute(
                """
                UPDATE dw_executions SET lease_until=$3, updated_at=$4
                WHERE execution_id=$1 AND current_attempt_id=$2 AND status='RUNNING'
                """,
                execution_id,
                attempt_id,
                lease_until,
                now,
            )
            if result == "UPDATE 0":
                return False
            await connection.execute(
                """
                UPDATE dw_attempts SET lease_until=$2
                WHERE attempt_id=$1 AND status='RUNNING'
                """,
                attempt_id,
                lease_until,
            )
        return True

    async def finish_attempt(
        self,
        execution_id: str,
        attempt_id: str,
        *,
        attempt_status: AttemptStatus,
        execution_status: ExecutionStatus,
        error_code: str | None = None,
        error_retryable: bool | None = None,
        final_output: dict | None = None,
        expires_at: datetime | None = None,
    ) -> bool:
        now = utcnow()
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                execution_row = await connection.fetchrow(
                    "SELECT * FROM dw_executions WHERE execution_id=$1 FOR UPDATE",
                    execution_id,
                )
                attempt_row = await connection.fetchrow(
                    "SELECT * FROM dw_attempts WHERE attempt_id=$1 FOR UPDATE", attempt_id
                )
                if attempt_row is None:
                    return False
                if attempt_row["status"] != AttemptStatus.RUNNING.value:
                    return attempt_row["status"] == attempt_status.value
                if (
                    execution_row is None
                    or execution_row["status"] != ExecutionStatus.RUNNING.value
                    or execution_row["current_attempt_id"] != attempt_id
                ):
                    return False
                assert_transition(ExecutionStatus.RUNNING, execution_status)
                await connection.execute(
                    """
                    UPDATE dw_attempts SET status=$2, finished_at=$3, error_code=$4,
                      error_retryable=$5, lease_until=NULL WHERE attempt_id=$1
                    """,
                    attempt_id,
                    attempt_status.value,
                    now,
                    error_code,
                    error_retryable,
                )
                if execution_status.waiting:
                    updated = await connection.execute(
                        """
                        UPDATE dw_executions SET status=$3, error_code=$4, error_retryable=$5,
                          lease_until=NULL, claimed_by=NULL, updated_at=$6,
                          suspended_at=COALESCE(suspended_at,$6),
                          expires_at=COALESCE($7, expires_at)
                        WHERE execution_id=$1 AND current_attempt_id=$2 AND status='RUNNING'
                        """,
                        execution_id,
                        attempt_id,
                        execution_status.value,
                        error_code,
                        error_retryable,
                        now,
                        expires_at,
                    )
                else:
                    updated = await connection.execute(
                        """
                        UPDATE dw_executions SET status=$3, error_code=$4, error_retryable=$5,
                          lease_until=NULL, claimed_by=NULL, updated_at=$6,
                          suspended_at=NULL, expires_at=NULL, final_output=COALESCE($7, final_output)
                        WHERE execution_id=$1 AND current_attempt_id=$2 AND status='RUNNING'
                        """,
                        execution_id,
                        attempt_id,
                        execution_status.value,
                        error_code,
                        error_retryable,
                        now,
                        final_output,
                    )
                if updated == "UPDATE 0":
                    return False
                if execution_status.terminal:
                    correlation_status = (
                        CorrelationStatus.CANCELLED.value
                        if execution_status
                        in {ExecutionStatus.CANCELLED, ExecutionStatus.EXPIRED}
                        else CorrelationStatus.CONSUMED.value
                    )
                    await connection.execute(
                        """
                        UPDATE dw_correlations SET status=$2, updated_at=$3
                        WHERE execution_id=$1 AND status='WAITING'
                        """,
                        execution_id,
                        correlation_status,
                        now,
                    )
        return True

    async def suspend_execution(
        self,
        execution_id: str,
        attempt_id: str,
        *,
        waiting_status: ExecutionStatus,
        correlations: Sequence[CorrelationRecord],
        expires_at: datetime | None,
    ) -> bool:
        now = utcnow()
        try:
            async with self.pool.acquire() as connection:
                async with connection.transaction():
                    row = await connection.fetchrow(
                        "SELECT * FROM dw_executions WHERE execution_id=$1 FOR UPDATE",
                        execution_id,
                    )
                    if (
                        row is None
                        or row["current_attempt_id"] != attempt_id
                        or row["status"] != ExecutionStatus.RUNNING.value
                    ):
                        return False
                    attempt = await connection.fetchrow(
                        "SELECT status FROM dw_attempts WHERE attempt_id=$1 FOR UPDATE", attempt_id
                    )
                    if attempt is None or attempt["status"] != AttemptStatus.RUNNING.value:
                        return False
                    assert_transition(ExecutionStatus.RUNNING, waiting_status)
                    await connection.execute(
                        """
                        UPDATE dw_correlations SET status='CONSUMED', updated_at=$2
                        WHERE execution_id=$1 AND status='WAITING'
                        """,
                        execution_id,
                        now,
                    )
                    for correlation in correlations:
                        await connection.execute(
                            """
                            INSERT INTO dw_correlations (
                              correlation_id, event_type, execution_id, attempt_id,
                              status, metadata, created_at, updated_at, expires_at
                            ) VALUES ($1,$2,$3,$4,'WAITING',$5,$6,$6,$7)
                            """,
                            correlation.correlation_id,
                            correlation.event_type,
                            execution_id,
                            attempt_id,
                            correlation.metadata,
                            now,
                            correlation.expires_at or expires_at,
                        )
                    await connection.execute(
                        """
                        UPDATE dw_attempts SET status='SUSPENDED', finished_at=$2, lease_until=NULL
                        WHERE attempt_id=$1
                        """,
                        attempt_id,
                        now,
                    )
                    await connection.execute(
                        """
                        UPDATE dw_executions SET status=$2, suspended_at=$3, expires_at=$4,
                          lease_until=NULL, claimed_by=NULL, updated_at=$3, correlation_id=$5
                        WHERE execution_id=$1
                        """,
                        execution_id,
                        waiting_status.value,
                        now,
                        expires_at,
                        correlations[0].correlation_id if correlations else None,
                    )
        except asyncpg.UniqueViolationError as exc:
            raise concurrency_error(
                "Correlation is already waiting for another execution"
            ) from exc
        return True

    async def get_correlation(
        self, correlation_id: str, event_type: str
    ) -> CorrelationRecord | None:
        async with self.pool.acquire() as connection:
            waiting = await connection.fetch(
                """
                SELECT * FROM dw_correlations
                WHERE correlation_id=$1 AND event_type=$2 AND status='WAITING'
                ORDER BY created_at DESC LIMIT 2
                """,
                correlation_id,
                event_type,
            )
            if len(waiting) > 1:
                raise concurrency_error(
                    "Multiple suspended executions use the same correlation",
                    correlation_id=correlation_id,
                    event_type=event_type,
                )
            if waiting:
                return _correlation(waiting[0])
            row = await connection.fetchrow(
                """
                SELECT * FROM dw_correlations
                WHERE correlation_id=$1 AND event_type=$2
                ORDER BY created_at DESC LIMIT 1
                """,
                correlation_id,
                event_type,
            )
        return _correlation(row) if row else None

    async def accept_event(self, event: InboundEvent) -> bool:
        async with self.pool.acquire() as connection:
            row = await connection.fetchrow(
                """
                INSERT INTO dw_event_inbox (
                  event_id, correlation_id, event_type, occurred_at, payload, source,
                  metadata, status, received_at, next_attempt_at
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,'RECEIVED',$8,$8)
                ON CONFLICT (event_id) DO NOTHING
                RETURNING event_id
                """,
                event.event_id,
                event.correlation_id,
                event.event_type,
                event.occurred_at,
                event.payload,
                event.source,
                event.metadata,
                utcnow(),
            )
        return row is not None

    async def get_inbox_event(self, event_id: str) -> InboxEventRecord | None:
        async with self.pool.acquire() as connection:
            row = await connection.fetchrow(
                "SELECT * FROM dw_event_inbox WHERE event_id=$1", event_id
            )
        return _inbox(row) if row else None

    async def pending_events(
        self, *, limit: int = 50, max_attempts: int = 5
    ) -> list[InboxEventRecord]:
        async with self.pool.acquire() as connection:
            rows = await connection.fetch(
                """
                SELECT * FROM dw_event_inbox
                WHERE (status='RECEIVED' OR (status='FAILED' AND attempts < $1))
                  AND (next_attempt_at IS NULL OR next_attempt_at <= now())
                ORDER BY received_at ASC LIMIT $2
                """,
                max_attempts,
                limit,
            )
        return [_inbox(row) for row in rows]

    async def mark_event(
        self,
        event_id: str,
        status: InboxStatus,
        *,
        error: str | None = None,
        increment_attempt: bool = False,
        retry_after_seconds: float | None = None,
        quarantine_reason: str | None = None,
    ) -> None:
        processed = status in {
            InboxStatus.DISPATCHED,
            InboxStatus.DUPLICATE,
            InboxStatus.QUARANTINED,
        }
        now = utcnow()
        next_attempt = (
            now + timedelta(seconds=max(0.0, retry_after_seconds))
            if retry_after_seconds is not None
            else None
        )
        async with self.pool.acquire() as connection:
            await connection.execute(
                """
                UPDATE dw_event_inbox SET status=$2, last_error=$3,
                  attempts=attempts + $4,
                  quarantine_reason=$5,
                  last_attempt_at=$6,
                  next_attempt_at=CASE
                    WHEN $7::double precision IS NOT NULL THEN $8
                    WHEN $9 THEN NULL
                    ELSE next_attempt_at
                  END,
                  processed_at=CASE WHEN $9 THEN $10 ELSE processed_at END
                WHERE event_id=$1
                """,
                event_id,
                status.value,
                error,
                1 if increment_attempt else 0,
                quarantine_reason,
                now,
                retry_after_seconds,
                next_attempt,
                processed,
                now if processed else None,
            )

    async def expire_due(self, now: datetime | None = None) -> int:
        current = now or utcnow()
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                rows = await connection.fetch(
                    """
                    UPDATE dw_executions SET status='EXPIRED', updated_at=$1,
                      lease_until=NULL, claimed_by=NULL
                    WHERE status IN ('WAITING_EXTERNAL','WAITING_HUMAN','RESUME_PENDING')
                      AND expires_at IS NOT NULL AND expires_at <= $1
                    RETURNING execution_id
                    """,
                    current,
                )
                await connection.execute(
                    """
                    UPDATE dw_correlations SET status='EXPIRED', updated_at=$1
                    WHERE status='WAITING' AND expires_at IS NOT NULL AND expires_at <= $1
                    """,
                    current,
                )
        return len(rows)

    async def reap_stale(self, now: datetime | None = None) -> int:
        current = now or utcnow()
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                rows = await connection.fetch(
                    """
                    UPDATE dw_executions SET status='FAILED', error_code='RECOVERY_ABANDONED',
                      error_retryable=true, updated_at=$1, lease_until=NULL, claimed_by=NULL
                    WHERE status='RUNNING' AND lease_until IS NOT NULL AND lease_until <= $1
                    RETURNING execution_id, current_attempt_id
                    """,
                    current,
                )
                for row in rows:
                    if row["current_attempt_id"]:
                        await connection.execute(
                            """
                            UPDATE dw_attempts SET status='ABANDONED', finished_at=$2, lease_until=NULL
                            WHERE attempt_id=$1 AND status='RUNNING'
                            """,
                            row["current_attempt_id"],
                            current,
                        )
        return len(rows)

    async def cancel_execution(self, execution_id: str, *, reason: str | None = None) -> bool:
        now = utcnow()
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    "SELECT * FROM dw_executions WHERE execution_id=$1 FOR UPDATE",
                    execution_id,
                )
                if row is None or row["status"] in {
                    "COMPLETED",
                    "FAILED",
                    "BUSINESS_ERROR",
                    "CANCELLED",
                    "EXPIRED",
                }:
                    return False
                assert_transition(ExecutionStatus(row["status"]), ExecutionStatus.CANCELLED)
                await connection.execute(
                    """
                    UPDATE dw_executions SET status='CANCELLED', error_code=$2,
                      updated_at=$3, lease_until=NULL, claimed_by=NULL
                    WHERE execution_id=$1
                    """,
                    execution_id,
                    reason or "CANCELLED",
                    now,
                )
                if row["current_attempt_id"]:
                    await connection.execute(
                        """
                        UPDATE dw_attempts SET status='CANCELLED', finished_at=$2, lease_until=NULL
                        WHERE attempt_id=$1 AND status='RUNNING'
                        """,
                        row["current_attempt_id"],
                        now,
                    )
                await connection.execute(
                    """
                    UPDATE dw_correlations SET status='CANCELLED', updated_at=$2
                    WHERE execution_id=$1 AND status='WAITING'
                    """,
                    execution_id,
                    now,
                )
        return True

    async def append_trace_events(self, events: Sequence[TraceEvent]) -> None:
        if not events:
            return
        rows = [
            (
                event.execution_id,
                event.attempt_id,
                event.graph_id,
                event.node_id,
                event.event_type,
                event.status,
                event.timestamp,
                event.duration_ms,
                event.input,
                event.output,
                event.metadata,
                event.error_code,
            )
            for event in events
        ]
        async with self.pool.acquire() as connection:
            await connection.executemany(
                """
                INSERT INTO dw_trace_events (
                  execution_id, attempt_id, graph_id, node_id, event_type, status,
                  timestamp, duration_ms, input, output, metadata, error_code
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)
                """,
                rows,
            )

    async def list_trace_events(
        self,
        execution_id: str,
        *,
        attempt_id: str | None = None,
        limit: int = 1000,
    ) -> list[TraceEvent]:
        limit = max(1, min(limit, 5000))
        async with self.pool.acquire() as connection:
            if attempt_id is None:
                rows = await connection.fetch(
                    "SELECT * FROM dw_trace_events WHERE execution_id=$1 ORDER BY id ASC LIMIT $2",
                    execution_id,
                    limit,
                )
            else:
                rows = await connection.fetch(
                    "SELECT * FROM dw_trace_events WHERE execution_id=$1 AND attempt_id=$2 "
                    "ORDER BY id ASC LIMIT $3",
                    execution_id,
                    attempt_id,
                    limit,
                )
        return [_trace(row) for row in rows]

    async def prune_retention(
        self,
        *,
        event_retention_days: int,
        outbox_retention_days: int,
        execution_retention_days: int,
        trace_retention_days: int | None = None,
    ) -> dict[str, int]:
        now = utcnow()
        event_cutoff = now - timedelta(days=event_retention_days)
        outbox_cutoff = now - timedelta(days=outbox_retention_days)
        execution_cutoff = now - timedelta(days=execution_retention_days)
        trace_cutoff = (
            now - timedelta(days=trace_retention_days)
            if trace_retention_days is not None
            else None
        )
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                event_result = await connection.execute(
                    "DELETE FROM dw_event_inbox WHERE processed_at IS NOT NULL AND processed_at < $1",
                    event_cutoff,
                )
                outbox_result = await connection.execute(
                    "DELETE FROM dw_outbox WHERE published_at IS NOT NULL AND published_at < $1",
                    outbox_cutoff,
                )
                trace_result = (
                    await connection.execute(
                        "DELETE FROM dw_trace_events WHERE timestamp < $1",
                        trace_cutoff,
                    )
                    if trace_cutoff is not None
                    else "DELETE 0"
                )
                queue_result = await connection.execute(
                    """
                    DELETE FROM dw_pending_invocations
                    WHERE status IN ('DONE','FAILED') AND updated_at < $1
                    """,
                    execution_cutoff,
                )
                execution_result = await connection.execute(
                    """
                    DELETE FROM dw_executions
                    WHERE status IN ('COMPLETED','FAILED','BUSINESS_ERROR','CANCELLED','EXPIRED')
                      AND updated_at < $1
                    """,
                    execution_cutoff,
                )
        def count(result: str) -> int:
            try:
                return int(result.split()[-1])
            except (ValueError, IndexError):
                return 0
        return {
            "events": count(event_result),
            "outbox": count(outbox_result),
            "executions": count(execution_result),
            "pending_invocations": count(queue_result),
            "traces": count(trace_result),
        }

    async def fail_execution(
        self,
        execution_id: str,
        *,
        error_code: str,
        error_retryable: bool = False,
        reason: str | None = None,
    ) -> bool:
        now = utcnow()
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    "SELECT * FROM dw_executions WHERE execution_id=$1 FOR UPDATE",
                    execution_id,
                )
                if row is None or row["status"] in {
                    "COMPLETED",
                    "FAILED",
                    "BUSINESS_ERROR",
                    "CANCELLED",
                    "EXPIRED",
                }:
                    return False
                assert_transition(ExecutionStatus(row["status"]), ExecutionStatus.FAILED)
                await connection.execute(
                    """
                    UPDATE dw_executions SET status='FAILED', error_code=$2,
                      error_retryable=$3, updated_at=$4, lease_until=NULL, claimed_by=NULL
                    WHERE execution_id=$1
                    """,
                    execution_id,
                    error_code,
                    error_retryable,
                    now,
                )
                if row["current_attempt_id"]:
                    await connection.execute(
                        """
                        UPDATE dw_attempts SET status='TECHNICAL_ERROR', finished_at=$2,
                          error_code=$3, error_retryable=$4, lease_until=NULL
                        WHERE attempt_id=$1 AND status='RUNNING'
                        """,
                        row["current_attempt_id"],
                        now,
                        error_code,
                        error_retryable,
                    )
                await connection.execute(
                    """
                    UPDATE dw_correlations SET status='CANCELLED', updated_at=$2
                    WHERE execution_id=$1 AND status='WAITING'
                    """,
                    execution_id,
                    now,
                )
        return True

    async def append_outbox(self, topic: str, payload: dict) -> None:
        async with self.pool.acquire() as connection:
            await connection.execute(
                """
                INSERT INTO dw_outbox (topic, payload, status, created_at)
                VALUES ($1,$2,'PENDING',$3)
                """,
                topic,
                payload,
                utcnow(),
            )

    async def pending_outbox(
        self, *, limit: int = 50, topic: str | None = None
    ) -> list[OutboxRecord]:
        async with self.pool.acquire() as connection:
            rows = await connection.fetch(
                """
                SELECT * FROM dw_outbox
                WHERE (status='PENDING' OR (status='FAILED' AND attempts < 10))
                  AND ($2::text IS NULL OR topic=$2)
                ORDER BY id ASC LIMIT $1
                """,
                limit,
                topic,
            )
        return [_outbox(row) for row in rows]

    async def mark_outbox(
        self, outbox_id: int, status: OutboxStatus, *, error: str | None = None
    ) -> None:
        async with self.pool.acquire() as connection:
            await connection.execute(
                """
                UPDATE dw_outbox SET status=$2, last_error=$3,
                  attempts=attempts + CASE WHEN $2='PUBLISHED' THEN 0 ELSE 1 END,
                  published_at=CASE WHEN $2='PUBLISHED' THEN $4 ELSE published_at END
                WHERE id=$1
                """,
                outbox_id,
                status.value,
                error,
                utcnow(),
            )
