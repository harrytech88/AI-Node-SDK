# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""In-memory execution store for unit tests and local single-process demos.

This store is deliberately non-durable. Production replicas must use a shared
transactional backend (see ``ai_node_service.persistence.postgres``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import datetime, timedelta

from dw_sdk.contracts.envelopes import InboundEvent, utcnow
from dw_sdk.errors.base import concurrency_error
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
from dw_sdk.observability.tracing import TraceEvent


class MemoryExecutionStore:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._executions: dict[str, ExecutionRecord] = {}
        self._attempts: dict[str, AttemptRecord] = {}
        self._correlations: list[CorrelationRecord] = []
        self._inbox: dict[str, InboxEventRecord] = {}
        self._outbox: dict[int, OutboxRecord] = {}
        self._outbox_seq = 0
        self._traces: list[TraceEvent] = []
        self._pending_invocations: dict[str, PendingInvocationRecord] = {}

    async def initialize(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def ping(self) -> bool:
        return True

    async def create_execution(self, record: ExecutionRecord) -> ExecutionRecord:
        async with self._lock:
            existing = self._executions.get(record.execution_id)
            if existing is not None:
                return existing.model_copy(deep=True)
            self._executions[record.execution_id] = record.model_copy(deep=True)
            return record.model_copy(deep=True)

    async def get_execution(self, execution_id: str) -> ExecutionRecord | None:
        async with self._lock:
            record = self._executions.get(execution_id)
            return record.model_copy(deep=True) if record else None

    async def list_executions(
        self, *, status: ExecutionStatus | None = None, limit: int = 100
    ) -> list[ExecutionRecord]:
        async with self._lock:
            records = [
                record.model_copy(deep=True)
                for record in self._executions.values()
                if status is None or record.status == status
            ]
        return sorted(records, key=lambda item: item.created_at, reverse=True)[:limit]

    async def list_attempts(self, execution_id: str, *, limit: int = 100) -> list[AttemptRecord]:
        async with self._lock:
            attempts = [
                attempt.model_copy(deep=True)
                for attempt in self._attempts.values()
                if attempt.execution_id == execution_id
            ]
        return sorted(attempts, key=lambda item: item.started_at)[:limit]

    async def enqueue_invocation(self, record: PendingInvocationRecord) -> None:
        async with self._lock:
            self._pending_invocations.setdefault(
                record.execution_id, record.model_copy(deep=True)
            )

    async def claim_pending_invocations(
        self, *, worker_id: str, lease_seconds: float, limit: int = 20
    ) -> list[PendingInvocationRecord]:
        now = utcnow()
        lease_until = datetime.fromtimestamp(
            now.timestamp() + lease_seconds, tz=now.tzinfo
        )
        claimed: list[PendingInvocationRecord] = []
        async with self._lock:
            records = sorted(
                self._pending_invocations.values(), key=lambda item: item.created_at
            )
            for record in records:
                if len(claimed) >= limit:
                    break
                pending = record.status == PendingInvocationStatus.PENDING and (
                    record.next_attempt_at is None or record.next_attempt_at <= now
                )
                expired = (
                    record.status == PendingInvocationStatus.RUNNING
                    and record.lease_until is not None
                    and record.lease_until <= now
                )
                if not (pending or expired):
                    continue
                record.status = PendingInvocationStatus.RUNNING
                record.claimed_by = worker_id
                record.lease_until = lease_until
                record.attempts += 1
                record.updated_at = now
                claimed.append(record.model_copy(deep=True))
        return claimed

    async def finish_pending_invocation(
        self,
        execution_id: str,
        *,
        status: PendingInvocationStatus,
        error: str | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        now = utcnow()
        async with self._lock:
            record = self._pending_invocations.get(execution_id)
            if record is None:
                return
            record.status = status
            record.last_error = error
            record.updated_at = now
            record.claimed_by = None
            record.lease_until = None
            if status == PendingInvocationStatus.PENDING:
                record.next_attempt_at = now + timedelta(
                    seconds=max(0.0, retry_after_seconds or 0.0)
                )
            else:
                record.next_attempt_at = None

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
        async with self._lock:
            execution = self._executions.get(execution_id)
            if execution is None or execution.status not in set(from_statuses):
                return None
            assert_transition(execution.status, ExecutionStatus.RUNNING)
            now = utcnow()
            if execution.lease_until is not None and execution.lease_until > now:
                return None
            attempt_number = execution.attempt_count + 1
            lease_until = datetime.fromtimestamp(now.timestamp() + lease_seconds, tz=now.tzinfo)
            attempt = AttemptRecord(
                attempt_id=attempt_id,
                execution_id=execution_id,
                attempt_number=attempt_number,
                status=AttemptStatus.RUNNING,
                trigger=trigger,
                resume_mode=resume_mode,
                started_at=now,
                lease_until=lease_until,
            )
            execution.status = ExecutionStatus.RUNNING
            execution.current_attempt_id = attempt_id
            execution.attempt_count = attempt_number
            execution.resume_mode = resume_mode
            execution.last_trigger = trigger
            execution.lease_until = lease_until
            execution.claimed_by = worker_id
            execution.error_code = None
            execution.error_retryable = None
            execution.updated_at = now
            self._attempts[attempt_id] = attempt
            return AttemptClaim(
                execution=execution.model_copy(deep=True), attempt=attempt.model_copy(deep=True)
            )

    async def touch_attempt(
        self, execution_id: str, attempt_id: str, *, lease_seconds: float
    ) -> bool:
        async with self._lock:
            execution = self._executions.get(execution_id)
            attempt = self._attempts.get(attempt_id)
            if (
                execution is None
                or attempt is None
                or execution.current_attempt_id != attempt_id
                or execution.status != ExecutionStatus.RUNNING
                or attempt.status != AttemptStatus.RUNNING
            ):
                return False
            now = utcnow()
            lease_until = datetime.fromtimestamp(now.timestamp() + lease_seconds, tz=now.tzinfo)
            execution.lease_until = lease_until
            execution.updated_at = now
            attempt.lease_until = lease_until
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
        async with self._lock:
            execution = self._executions.get(execution_id)
            attempt = self._attempts.get(attempt_id)
            if execution is None or attempt is None:
                return False
            if attempt.status != AttemptStatus.RUNNING:
                return attempt.status == attempt_status
            if (
                execution.status != ExecutionStatus.RUNNING
                or execution.current_attempt_id != attempt_id
            ):
                return False
            assert_transition(execution.status, execution_status)
            now = utcnow()
            attempt.status = attempt_status
            attempt.finished_at = now
            attempt.error_code = error_code
            attempt.error_retryable = error_retryable
            attempt.lease_until = None
            execution.status = execution_status
            execution.error_code = error_code
            execution.error_retryable = error_retryable
            execution.updated_at = now
            execution.lease_until = None
            execution.claimed_by = None
            if final_output is not None:
                execution.final_output = final_output
            if execution_status.waiting:
                execution.suspended_at = now
                if expires_at is not None:
                    execution.expires_at = expires_at
            else:
                execution.suspended_at = None
                execution.expires_at = None
            if execution_status.terminal:
                for correlation in self._correlations:
                    if (
                        correlation.execution_id == execution_id
                        and correlation.status == CorrelationStatus.WAITING
                    ):
                        correlation.status = (
                            CorrelationStatus.CANCELLED
                            if execution_status
                            in {ExecutionStatus.CANCELLED, ExecutionStatus.EXPIRED}
                            else CorrelationStatus.CONSUMED
                        )
                        correlation.updated_at = now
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
        async with self._lock:
            execution = self._executions.get(execution_id)
            attempt = self._attempts.get(attempt_id)
            if (
                execution is None
                or attempt is None
                or execution.current_attempt_id != attempt_id
                or execution.status != ExecutionStatus.RUNNING
                or attempt.status != AttemptStatus.RUNNING
            ):
                return False
            assert_transition(execution.status, waiting_status)
            now = utcnow()
            for correlation in correlations:
                for existing in self._correlations:
                    if (
                        existing.correlation_id == correlation.correlation_id
                        and existing.event_type == correlation.event_type
                        and existing.status == CorrelationStatus.WAITING
                        and existing.execution_id != execution_id
                    ):
                        raise concurrency_error(
                            "Correlation is already waiting for another execution",
                            correlation_id=correlation.correlation_id,
                            event_type=correlation.event_type,
                        )
            for existing in self._correlations:
                if (
                    existing.execution_id == execution_id
                    and existing.status == CorrelationStatus.WAITING
                ):
                    existing.status = CorrelationStatus.CONSUMED
                    existing.updated_at = now
            for correlation in correlations:
                self._correlations.append(
                    correlation.model_copy(
                        update={
                            "execution_id": execution_id,
                            "attempt_id": attempt_id,
                            "status": CorrelationStatus.WAITING,
                            "updated_at": now,
                        },
                        deep=True,
                    )
                )
            attempt.status = AttemptStatus.SUSPENDED
            attempt.finished_at = now
            attempt.lease_until = None
            execution.status = waiting_status
            execution.suspended_at = now
            execution.expires_at = expires_at
            execution.lease_until = None
            execution.claimed_by = None
            execution.correlation_id = correlations[0].correlation_id if correlations else None
            execution.updated_at = now
            return True

    async def get_correlation(
        self, correlation_id: str, event_type: str
    ) -> CorrelationRecord | None:
        async with self._lock:
            matches = [
                item
                for item in self._correlations
                if item.correlation_id == correlation_id and item.event_type == event_type
            ]
            waiting = [item for item in matches if item.status == CorrelationStatus.WAITING]
            if len(waiting) > 1:
                raise concurrency_error(
                    "Multiple suspended executions use the same correlation",
                    correlation_id=correlation_id,
                    event_type=event_type,
                )
            if waiting:
                return waiting[0].model_copy(deep=True)
            if not matches:
                return None
            return max(matches, key=lambda item: item.created_at).model_copy(deep=True)

    async def accept_event(self, event: InboundEvent) -> bool:
        async with self._lock:
            if event.event_id in self._inbox:
                return False
            record = InboxEventRecord.from_event(event)
            record.next_attempt_at = utcnow()
            self._inbox[event.event_id] = record
            return True

    async def get_inbox_event(self, event_id: str) -> InboxEventRecord | None:
        async with self._lock:
            record = self._inbox.get(event_id)
            return record.model_copy(deep=True) if record else None

    async def pending_events(
        self, *, limit: int = 50, max_attempts: int = 5
    ) -> list[InboxEventRecord]:
        async with self._lock:
            now = utcnow()
            records = [
                record.model_copy(deep=True)
                for record in self._inbox.values()
                if (
                    (
                        record.status == InboxStatus.RECEIVED
                        or (record.status == InboxStatus.FAILED and record.attempts < max_attempts)
                    )
                    and (record.next_attempt_at is None or record.next_attempt_at <= now)
                )
            ]
        return sorted(records, key=lambda item: item.received_at)[:limit]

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
        async with self._lock:
            record = self._inbox.get(event_id)
            if record is None:
                return
            now = utcnow()
            record.status = status
            record.last_error = error
            record.last_attempt_at = now
            record.quarantine_reason = quarantine_reason
            if increment_attempt:
                record.attempts += 1
            if retry_after_seconds is not None:
                record.next_attempt_at = now + timedelta(seconds=max(0.0, retry_after_seconds))
            elif status in {
                InboxStatus.DISPATCHED,
                InboxStatus.DUPLICATE,
                InboxStatus.QUARANTINED,
            }:
                record.next_attempt_at = None
            if status in {
                InboxStatus.DISPATCHED,
                InboxStatus.DUPLICATE,
                InboxStatus.QUARANTINED,
            }:
                record.processed_at = now

    async def expire_due(self, now: datetime | None = None) -> int:
        async with self._lock:
            current = now or utcnow()
            expired = 0
            for execution in self._executions.values():
                if (
                    execution.status.waiting
                    and execution.expires_at is not None
                    and execution.expires_at <= current
                ):
                    assert_transition(execution.status, ExecutionStatus.EXPIRED)
                    execution.status = ExecutionStatus.EXPIRED
                    execution.updated_at = current
                    execution.lease_until = None
                    expired += 1
            for correlation in self._correlations:
                if (
                    correlation.status == CorrelationStatus.WAITING
                    and correlation.expires_at is not None
                    and correlation.expires_at <= current
                ):
                    correlation.status = CorrelationStatus.EXPIRED
                    correlation.updated_at = current
            return expired

    async def reap_stale(self, now: datetime | None = None) -> int:
        async with self._lock:
            current = now or utcnow()
            reaped = 0
            for execution in self._executions.values():
                if (
                    execution.status == ExecutionStatus.RUNNING
                    and execution.lease_until is not None
                    and execution.lease_until <= current
                ):
                    assert_transition(execution.status, ExecutionStatus.FAILED)
                    if execution.current_attempt_id:
                        attempt = self._attempts.get(execution.current_attempt_id)
                        if attempt and attempt.status == AttemptStatus.RUNNING:
                            attempt.status = AttemptStatus.ABANDONED
                            attempt.finished_at = current
                            attempt.lease_until = None
                    execution.status = ExecutionStatus.FAILED
                    execution.error_code = "RECOVERY_ABANDONED"
                    execution.error_retryable = True
                    execution.updated_at = current
                    execution.lease_until = None
                    execution.claimed_by = None
                    reaped += 1
            return reaped

    async def cancel_execution(
        self, execution_id: str, *, reason: str | None = None
    ) -> bool:
        async with self._lock:
            execution = self._executions.get(execution_id)
            if execution is None or execution.status.terminal:
                return False
            assert_transition(execution.status, ExecutionStatus.CANCELLED)
            now = utcnow()
            execution.status = ExecutionStatus.CANCELLED
            execution.error_code = reason or "CANCELLED"
            execution.updated_at = now
            execution.lease_until = None
            if execution.current_attempt_id:
                attempt = self._attempts.get(execution.current_attempt_id)
                if attempt and attempt.status == AttemptStatus.RUNNING:
                    attempt.status = AttemptStatus.CANCELLED
                    attempt.finished_at = now
            for correlation in self._correlations:
                if (
                    correlation.execution_id == execution_id
                    and correlation.status == CorrelationStatus.WAITING
                ):
                    correlation.status = CorrelationStatus.CANCELLED
                    correlation.updated_at = now
            return True

    async def append_trace_events(self, events: Sequence[TraceEvent]) -> None:
        async with self._lock:
            for event in events:
                self._traces.append(event.model_copy(deep=True))

    async def list_trace_events(
        self,
        execution_id: str,
        *,
        attempt_id: str | None = None,
        limit: int = 1000,
    ) -> list[TraceEvent]:
        async with self._lock:
            events = [
                event.model_copy(deep=True)
                for event in self._traces
                if event.execution_id == execution_id
                and (attempt_id is None or event.attempt_id == attempt_id)
            ]
        return events[-limit:]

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
        async with self._lock:
            event_ids = [
                event_id
                for event_id, event in self._inbox.items()
                if event.processed_at is not None and event.processed_at < event_cutoff
            ]
            for event_id in event_ids:
                del self._inbox[event_id]
            outbox_ids = [
                outbox_id
                for outbox_id, outbox in self._outbox.items()
                if outbox.published_at is not None and outbox.published_at < outbox_cutoff
            ]
            for outbox_id in outbox_ids:
                del self._outbox[outbox_id]
            execution_ids = [
                execution_id
                for execution_id, execution in self._executions.items()
                if execution.status.terminal and execution.updated_at < execution_cutoff
            ]
            trace_ids = [
                index
                for index, trace in enumerate(self._traces)
                if trace_cutoff is not None and trace.timestamp < trace_cutoff
            ]
            if trace_ids:
                for index in reversed(trace_ids):
                    del self._traces[index]
            queue_ids = [
                execution_id
                for execution_id, record in self._pending_invocations.items()
                if record.status
                in {PendingInvocationStatus.DONE, PendingInvocationStatus.FAILED}
                and record.updated_at < execution_cutoff
            ]
            for execution_id in queue_ids:
                del self._pending_invocations[execution_id]
            for execution_id in execution_ids:
                del self._executions[execution_id]
                for attempt_id in [
                    attempt_id
                    for attempt_id, attempt in self._attempts.items()
                    if attempt.execution_id == execution_id
                ]:
                    del self._attempts[attempt_id]
                self._correlations = [
                    item for item in self._correlations if item.execution_id != execution_id
                ]
                self._traces = [
                    item for item in self._traces if item.execution_id != execution_id
                ]
        return {
            "events": len(event_ids),
            "outbox": len(outbox_ids),
            "executions": len(execution_ids),
            "pending_invocations": len(queue_ids),
            "traces": len(trace_ids),
        }

    async def fail_execution(
        self,
        execution_id: str,
        *,
        error_code: str,
        error_retryable: bool = False,
        reason: str | None = None,
    ) -> bool:
        async with self._lock:
            execution = self._executions.get(execution_id)
            if execution is None or execution.status.terminal:
                return False
            assert_transition(execution.status, ExecutionStatus.FAILED)
            now = utcnow()
            execution.status = ExecutionStatus.FAILED
            execution.error_code = error_code
            execution.error_retryable = error_retryable
            execution.updated_at = now
            execution.lease_until = None
            execution.claimed_by = None
            if execution.current_attempt_id:
                attempt = self._attempts.get(execution.current_attempt_id)
                if attempt and attempt.status == AttemptStatus.RUNNING:
                    attempt.status = AttemptStatus.TECHNICAL_ERROR
                    attempt.finished_at = now
                    attempt.error_code = error_code
                    attempt.error_retryable = error_retryable
                    attempt.lease_until = None
            for correlation in self._correlations:
                if (
                    correlation.execution_id == execution_id
                    and correlation.status == CorrelationStatus.WAITING
                ):
                    correlation.status = CorrelationStatus.CANCELLED
                    correlation.updated_at = now
            return True

    async def append_outbox(self, topic: str, payload: dict) -> None:
        async with self._lock:
            self._outbox_seq += 1
            self._outbox[self._outbox_seq] = OutboxRecord(
                id=self._outbox_seq, topic=topic, payload=payload
            )

    async def pending_outbox(
        self, *, limit: int = 50, topic: str | None = None
    ) -> list[OutboxRecord]:
        async with self._lock:
            records = [
                record.model_copy(deep=True)
                for record in self._outbox.values()
                if (
                    record.status == OutboxStatus.PENDING
                    or (record.status == OutboxStatus.FAILED and record.attempts < 10)
                )
                and (topic is None or record.topic == topic)
            ]
        return sorted(records, key=lambda item: item.id)[:limit]

    async def mark_outbox(
        self, outbox_id: int, status: OutboxStatus, *, error: str | None = None
    ) -> None:
        async with self._lock:
            record = self._outbox.get(outbox_id)
            if record is None:
                return
            record.status = status
            record.last_error = error
            if status == OutboxStatus.PUBLISHED:
                record.published_at = utcnow()
            else:
                record.attempts += 1
