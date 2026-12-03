"""Authenticated event ingress with durable inbox, correlation, and dedup."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime
from typing import Any

from dw_sdk.contracts.envelopes import GraphResult, InboundEvent
from dw_sdk.errors.base import (
    TechnicalError,
    normalize_exception,
)
from dw_sdk.execution.models import (
    CorrelationStatus,
    ExecutionStatus,
    ExecutionStore,
    InboxEventRecord,
    InboxStatus,
)
from dw_sdk.observability.telemetry import Telemetry
from pydantic import BaseModel, Field
from pydantic import ValidationError as PydanticValidationError

from ai_node_service.events.crypto import PayloadCipher
from ai_node_service.runtime.engine import ExecutionEngine
from ai_node_service.settings import AppSettings

logger = logging.getLogger(__name__)


class EventOutcome(BaseModel):
    outcome: str
    event_id: str | None = None
    execution_id: str | None = None
    reason: str | None = None
    result: GraphResult | None = None
    details: dict[str, Any] = Field(default_factory=dict)


def sign_body(secret: str, body: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(secret: str, body: bytes, signature: str | None) -> bool:
    if not signature:
        return False
    candidate = signature.strip()
    if candidate.startswith("sha256="):
        candidate = candidate[len("sha256=") :]
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(candidate, expected)


class EventIngress:
    def __init__(
        self,
        *,
        settings: AppSettings,
        store: ExecutionStore,
        engine: ExecutionEngine,
        telemetry: Telemetry,
    ) -> None:
        self._settings = settings
        self._store = store
        self._engine = engine
        self._telemetry = telemetry
        key = (
            settings.events.payload_encryption_key.get_secret_value()
            if settings.events.payload_encryption_key
            else None
        )
        self._cipher = PayloadCipher(key)

    @property
    def secrets(self) -> list[str]:
        configured = []
        if self._settings.events.secret:
            configured.append(self._settings.events.secret.get_secret_value())
        configured.extend(
            secret.get_secret_value() for secret in self._settings.events.previous_secrets
        )
        return configured

    @property
    def secret(self) -> str | None:
        return self.secrets[0] if self.secrets else None

    def authenticate(self, body: bytes, signature: str | None) -> bool:
        secrets = self.secrets
        if secrets:
            return any(verify_signature(secret, body, signature) for secret in secrets)
        return self._settings.events.insecure_dev_mode

    async def handle(self, body: bytes, signature: str | None) -> EventOutcome:
        if len(body) > self._settings.events.max_payload_bytes:
            return EventOutcome(outcome="rejected", reason="payload_too_large")
        if not self.authenticate(body, signature):
            self._telemetry.increment("events.rejected", attributes={"reason": "invalid_signature"})
            return EventOutcome(outcome="rejected", reason="invalid_signature")
        try:
            raw = json.loads(body)
            event = InboundEvent.model_validate(raw)
        except (json.JSONDecodeError, PydanticValidationError):
            return EventOutcome(outcome="rejected", reason="invalid_event_schema")

        if self._settings.events.max_skew_seconds > 0:
            occurred = event.occurred_at
            if occurred.tzinfo is None:
                occurred = occurred.replace(tzinfo=UTC)
            delta = abs((datetime.now(UTC) - occurred).total_seconds())
            if delta > self._settings.events.max_skew_seconds:
                self._telemetry.increment("events.rejected", attributes={"reason": "stale_event"})
                return EventOutcome(
                    outcome="rejected", event_id=event.event_id, reason="event_timestamp_outside_window"
                )

        stored_event = event.model_copy(
            update={"payload": self._cipher.encrypt(event.payload)}
        )
        accepted = await self._store.accept_event(stored_event)
        if not accepted:
            self._telemetry.increment("events.duplicate")
            return EventOutcome(outcome="duplicate", event_id=event.event_id, reason="duplicate_event_id")
        record = await self._store.get_inbox_event(event.event_id)
        if record is None:  # pragma: no cover - defensive
            return EventOutcome(outcome="rejected", event_id=event.event_id, reason="inbox_write_failed")
        return await self.process_event_record(record)

    def _backoff_seconds(self, attempts: int) -> float:
        base = self._settings.runtime.event_retry_backoff_seconds
        cap = self._settings.runtime.event_retry_backoff_max_seconds
        if base <= 0:
            return 0.0
        return min(cap, base * (2 ** max(0, attempts - 1)))

    async def _retry_or_quarantine(
        self,
        record: InboxEventRecord,
        *,
        code: str,
        reason: str,
        execution_id: str | None = None,
    ) -> EventOutcome:
        attempts = record.attempts + 1
        now = datetime.now(UTC)
        received = record.received_at
        if received.tzinfo is None:
            received = received.replace(tzinfo=UTC)
        age = (now - received).total_seconds()
        grace = self._settings.runtime.event_grace_seconds
        if attempts >= self._settings.runtime.event_max_attempts and age >= grace:
            await self._store.mark_event(
                record.event_id,
                InboxStatus.QUARANTINED,
                error=code,
                increment_attempt=True,
                quarantine_reason=code,
            )
            self._telemetry.increment(
                "events.quarantined", attributes={"reason": code}
            )
            return EventOutcome(
                outcome="quarantined",
                event_id=record.event_id,
                execution_id=execution_id,
                reason=code.lower(),
            )
        delay = self._backoff_seconds(attempts)
        await self._store.mark_event(
            record.event_id,
            InboxStatus.FAILED,
            error=code,
            increment_attempt=True,
            retry_after_seconds=delay,
        )
        self._telemetry.increment("events.retry_scheduled", attributes={"reason": code})
        return EventOutcome(
            outcome="accepted",
            event_id=record.event_id,
            execution_id=execution_id,
            reason="retry_scheduled",
            details={"retry_after_seconds": delay},
        )

    async def process_event_record(self, record: InboxEventRecord) -> EventOutcome:
        try:
            correlation = await self._store.get_correlation(record.correlation_id, record.event_type)
        except TechnicalError as exc:
            if exc.retryable:
                return await self._retry_or_quarantine(
                    record, code=exc.code, reason=exc.code
                )
            await self._store.mark_event(
                record.event_id,
                InboxStatus.QUARANTINED,
                error=exc.code,
                quarantine_reason=exc.code,
            )
            return EventOutcome(
                outcome="quarantined",
                event_id=record.event_id,
                reason=exc.code,
                details=exc.details,
            )
        if correlation is None:
            return await self._retry_or_quarantine(
                record,
                code="UNKNOWN_CORRELATION",
                reason="correlation_not_committed_yet",
            )
        if correlation.status == CorrelationStatus.CONSUMED:
            await self._store.mark_event(record.event_id, InboxStatus.DUPLICATE)
            return EventOutcome(
                outcome="duplicate", event_id=record.event_id, execution_id=correlation.execution_id
            )
        if correlation.status in {CorrelationStatus.EXPIRED, CorrelationStatus.CANCELLED}:
            await self._store.mark_event(record.event_id, InboxStatus.QUARANTINED)
            return EventOutcome(
                outcome="quarantined",
                event_id=record.event_id,
                execution_id=correlation.execution_id,
                reason=f"correlation_{correlation.status.value.lower()}",
            )
        if correlation.status == CorrelationStatus.CLAIMED:
            await self._store.mark_event(record.event_id, InboxStatus.DUPLICATE)
            return EventOutcome(
                outcome="duplicate", event_id=record.event_id, execution_id=correlation.execution_id
            )

        execution = await self._store.get_execution(correlation.execution_id)
        if execution is None:
            await self._store.mark_event(record.event_id, InboxStatus.QUARANTINED)
            return EventOutcome(
                outcome="quarantined", event_id=record.event_id, reason="execution_missing"
            )
        if execution.status == ExecutionStatus.RUNNING:
            return await self._retry_or_quarantine(
                record,
                code="EXECUTION_RUNNING",
                reason="execution_currently_running",
                execution_id=execution.execution_id,
            )
        if execution.status in {
            ExecutionStatus.EXPIRED,
            ExecutionStatus.CANCELLED,
            ExecutionStatus.COMPLETED,
            ExecutionStatus.BUSINESS_ERROR,
            ExecutionStatus.FAILED,
        }:
            outcome = (
                "quarantined"
                if execution.status in {ExecutionStatus.EXPIRED, ExecutionStatus.CANCELLED}
                else "duplicate"
            )
            await self._store.mark_event(
                record.event_id,
                InboxStatus.QUARANTINED if outcome == "quarantined" else InboxStatus.DUPLICATE,
            )
            return EventOutcome(
                outcome=outcome,
                event_id=record.event_id,
                execution_id=execution.execution_id,
                reason=f"execution_{execution.status.value.lower()}",
            )

        try:
            result = await self._engine.resume(
                execution.execution_id,
                execution.graph_id,
                trigger="event",
                resume_mode="event",
                payload={
                    "type": record.event_type,
                    "payload": self._cipher.decrypt(record.payload),
                },
                event_type=record.event_type,
                metadata=record.metadata,
            )
        except TechnicalError as exc:
            if exc.code == "CONCURRENCY_ERROR":
                await self._store.mark_event(record.event_id, InboxStatus.DUPLICATE)
                return EventOutcome(
                    outcome="duplicate",
                    event_id=record.event_id,
                    execution_id=execution.execution_id,
                    reason="resume_already_claimed",
                )
            if exc.retryable:
                return await self._retry_or_quarantine(
                    record,
                    code=exc.code,
                    reason="resume_retry_scheduled",
                    execution_id=execution.execution_id,
                )
            await self._store.mark_event(record.event_id, InboxStatus.QUARANTINED, error=exc.code)
            return EventOutcome(
                outcome="quarantined",
                event_id=record.event_id,
                execution_id=execution.execution_id,
                reason=exc.code,
            )
        except Exception as exc:
            error = normalize_exception(exc, operation="event.resume")
            if error.retryable:
                return await self._retry_or_quarantine(
                    record,
                    code=error.code,
                    reason="resume_retry_scheduled",
                    execution_id=execution.execution_id,
                )
            await self._store.mark_event(record.event_id, InboxStatus.QUARANTINED, error=error.code)
            return EventOutcome(
                outcome="quarantined",
                event_id=record.event_id,
                execution_id=execution.execution_id,
                reason=error.code,
            )

        await self._store.mark_event(record.event_id, InboxStatus.DISPATCHED)
        self._telemetry.increment("events.dispatched")
        return EventOutcome(
            outcome="dispatched",
            event_id=record.event_id,
            execution_id=execution.execution_id,
            result=result,
        )

    async def process_pending(self, *, limit: int = 50) -> int:
        processed = 0
        for record in await self._store.pending_events(
            limit=limit, max_attempts=self._settings.runtime.event_max_attempts
        ):
            await self.process_event_record(record)
            processed += 1
        return processed
