# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Execution coordination contracts (no Graph state is stored here)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from enum import Enum
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from dw_sdk.contracts.envelopes import InboundEvent, new_id, utcnow
from dw_sdk.observability.tracing import TraceEvent


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ExecutionStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_EXTERNAL = "WAITING_EXTERNAL"
    WAITING_HUMAN = "WAITING_HUMAN"
    RESUME_PENDING = "RESUME_PENDING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    BUSINESS_ERROR = "BUSINESS_ERROR"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"

    @property
    def terminal(self) -> bool:
        return self in {
            ExecutionStatus.COMPLETED,
            ExecutionStatus.FAILED,
            ExecutionStatus.BUSINESS_ERROR,
            ExecutionStatus.CANCELLED,
            ExecutionStatus.EXPIRED,
        }

    @property
    def waiting(self) -> bool:
        return self in {
            ExecutionStatus.WAITING_EXTERNAL,
            ExecutionStatus.WAITING_HUMAN,
            ExecutionStatus.RESUME_PENDING,
        }


class AttemptStatus(str, Enum):
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    SUSPENDED = "SUSPENDED"
    BUSINESS_ERROR = "BUSINESS_ERROR"
    TECHNICAL_ERROR = "TECHNICAL_ERROR"
    CANCELLED = "CANCELLED"
    ABANDONED = "ABANDONED"


class CorrelationStatus(str, Enum):
    WAITING = "WAITING"
    CONSUMED = "CONSUMED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class InboxStatus(str, Enum):
    RECEIVED = "RECEIVED"
    DISPATCHED = "DISPATCHED"
    DUPLICATE = "DUPLICATE"
    QUARANTINED = "QUARANTINED"
    FAILED = "FAILED"


class OutboxStatus(str, Enum):
    PENDING = "PENDING"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"


class ExecutionRecord(_Model):
    execution_id: str
    graph_id: str
    package_id: str
    package_version: str
    compatibility_id: str
    status: ExecutionStatus
    thread_id: str
    current_attempt_id: str | None = None
    attempt_count: int = 0
    resume_mode: str | None = None
    last_trigger: str | None = None
    correlation_id: str | None = None
    error_code: str | None = None
    error_retryable: bool | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    final_output: dict[str, Any] | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    suspended_at: datetime | None = None
    expires_at: datetime | None = None
    lease_until: datetime | None = None
    claimed_by: str | None = None

    @property
    def terminal(self) -> bool:
        return self.status.terminal

    @property
    def waiting(self) -> bool:
        return self.status.waiting


class AttemptRecord(_Model):
    attempt_id: str = Field(default_factory=lambda: new_id("attempt"))
    execution_id: str
    attempt_number: int
    status: AttemptStatus
    trigger: str
    resume_mode: str | None = None
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    lease_until: datetime | None = None
    error_code: str | None = None
    error_retryable: bool | None = None


class CorrelationRecord(_Model):
    correlation_id: str
    event_type: str
    execution_id: str
    attempt_id: str | None = None
    status: CorrelationStatus = CorrelationStatus.WAITING
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime | None = None


class InboxEventRecord(_Model):
    event_id: str
    correlation_id: str
    event_type: str
    occurred_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)
    source: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    status: InboxStatus = InboxStatus.RECEIVED
    attempts: int = 0
    last_error: str | None = None
    quarantine_reason: str | None = None
    next_attempt_at: datetime | None = None
    last_attempt_at: datetime | None = None
    received_at: datetime = Field(default_factory=utcnow)
    processed_at: datetime | None = None

    @classmethod
    def from_event(cls, event: InboundEvent) -> InboxEventRecord:
        return cls(
            event_id=event.event_id,
            correlation_id=event.correlation_id,
            event_type=event.event_type,
            occurred_at=event.occurred_at,
            payload=event.payload,
            source=event.source,
            metadata=event.metadata,
        )


class OutboxRecord(_Model):
    id: int
    topic: str
    payload: dict[str, Any]
    status: OutboxStatus = OutboxStatus.PENDING
    attempts: int = 0
    last_error: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    published_at: datetime | None = None


class PendingInvocationStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"


class PendingInvocationRecord(_Model):
    """Durable async-invocation queue entry; deleted/pruned after completion."""

    execution_id: str
    graph_id: str
    input: dict[str, Any] = Field(default_factory=dict)
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    status: PendingInvocationStatus = PendingInvocationStatus.PENDING
    attempts: int = 0
    next_attempt_at: datetime | None = None
    claimed_by: str | None = None
    lease_until: datetime | None = None
    last_error: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class AttemptClaim(_Model):
    execution: ExecutionRecord
    attempt: AttemptRecord


class ExecutionStore(Protocol):
    """Durable coordination store adapter. Graph state lives in LangGraph."""

    async def initialize(self) -> None: ...

    async def close(self) -> None: ...

    async def ping(self) -> bool: ...

    async def create_execution(self, record: ExecutionRecord) -> ExecutionRecord: ...

    async def get_execution(self, execution_id: str) -> ExecutionRecord | None: ...

    async def list_executions(
        self, *, status: ExecutionStatus | None = None, limit: int = 100
    ) -> list[ExecutionRecord]: ...

    async def list_attempts(self, execution_id: str, *, limit: int = 100) -> list[AttemptRecord]: ...

    async def enqueue_invocation(self, record: PendingInvocationRecord) -> None: ...

    async def claim_pending_invocations(
        self, *, worker_id: str, lease_seconds: float, limit: int = 20
    ) -> list[PendingInvocationRecord]: ...

    async def finish_pending_invocation(
        self,
        execution_id: str,
        *,
        status: PendingInvocationStatus,
        error: str | None = None,
        retry_after_seconds: float | None = None,
    ) -> None: ...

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
    ) -> AttemptClaim | None: ...

    async def touch_attempt(
        self, execution_id: str, attempt_id: str, *, lease_seconds: float
    ) -> bool: ...

    async def finish_attempt(
        self,
        execution_id: str,
        attempt_id: str,
        *,
        attempt_status: AttemptStatus,
        execution_status: ExecutionStatus,
        error_code: str | None = None,
        error_retryable: bool | None = None,
        final_output: dict[str, Any] | None = None,
        expires_at: datetime | None = None,
    ) -> bool: ...

    async def suspend_execution(
        self,
        execution_id: str,
        attempt_id: str,
        *,
        waiting_status: ExecutionStatus,
        correlations: Sequence[CorrelationRecord],
        expires_at: datetime | None,
    ) -> bool: ...

    async def get_correlation(
        self, correlation_id: str, event_type: str
    ) -> CorrelationRecord | None: ...

    async def accept_event(self, event: InboundEvent) -> bool: ...

    async def get_inbox_event(self, event_id: str) -> InboxEventRecord | None: ...

    async def pending_events(
        self, *, limit: int = 50, max_attempts: int = 5
    ) -> list[InboxEventRecord]: ...

    async def mark_event(
        self,
        event_id: str,
        status: InboxStatus,
        *,
        error: str | None = None,
        increment_attempt: bool = False,
        retry_after_seconds: float | None = None,
        quarantine_reason: str | None = None,
    ) -> None: ...

    async def expire_due(self, now: datetime | None = None) -> int: ...

    async def reap_stale(self, now: datetime | None = None) -> int: ...

    async def cancel_execution(self, execution_id: str, *, reason: str | None = None) -> bool: ...

    async def prune_retention(
        self,
        *,
        event_retention_days: int,
        outbox_retention_days: int,
        execution_retention_days: int,
        trace_retention_days: int | None = None,
    ) -> dict[str, int]: ...

    async def fail_execution(
        self,
        execution_id: str,
        *,
        error_code: str,
        error_retryable: bool = False,
        reason: str | None = None,
    ) -> bool: ...

    async def append_outbox(self, topic: str, payload: dict[str, Any]) -> None: ...

    async def pending_outbox(
        self, *, limit: int = 50, topic: str | None = None
    ) -> list[OutboxRecord]: ...

    async def mark_outbox(
        self, outbox_id: int, status: OutboxStatus, *, error: str | None = None
    ) -> None: ...

    async def append_trace_events(self, events: Sequence[TraceEvent]) -> None: ...

    async def list_trace_events(
        self,
        execution_id: str,
        *,
        attempt_id: str | None = None,
        limit: int = 1000,
    ) -> list[TraceEvent]: ...
