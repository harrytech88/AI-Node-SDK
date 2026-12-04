# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from ai_node_service.events.ingress import EventIngress, sign_body
from cryptography.fernet import Fernet
from dw_sdk.contracts.envelopes import GraphInvocation, InboundEvent, ResultStatus
from dw_sdk.execution.models import InboxStatus
from pydantic import SecretStr


def make_ingress(harness) -> EventIngress:
    return EventIngress(
        settings=harness.settings,
        store=harness.store,
        engine=harness.engine,
        telemetry=harness.services.telemetry,
    )


def event_body(
    *,
    event_id: str = "event-1",
    correlation_id: str = "thread-1",
    text: str = "Approved",
    occurred_at: datetime | None = None,
) -> bytes:
    return json.dumps(
        {
            "event_id": event_id,
            "correlation_id": correlation_id,
            "event_type": "teams.message.received",
            "occurred_at": (occurred_at or datetime.now(UTC)).isoformat(),
            "payload": {"text": text},
            "source": "mock-teams",
        }
    ).encode()


async def test_signature_authentication_and_rejection(engine_factory):
    def secure(settings):
        settings.events.secret = SecretStr("top-secret")
        settings.events.insecure_dev_mode = False

    harness = await engine_factory(settings_mutator=secure)
    ingress = make_ingress(harness)
    body = event_body()
    rejected = await ingress.handle(body, "sha256=bad")
    assert rejected.outcome == "rejected"
    assert rejected.reason == "invalid_signature"
    accepted = await ingress.handle(body, sign_body("top-secret", body))
    assert accepted.outcome in {"accepted", "quarantined"}


async def test_event_secret_rotation_accepts_previous_secret(engine_factory):
    def rotate(settings):
        settings.events.secret = SecretStr("new-secret")
        settings.events.previous_secrets = [SecretStr("old-secret")]
        settings.events.insecure_dev_mode = False

    harness = await engine_factory(settings_mutator=rotate)
    ingress = make_ingress(harness)
    body = event_body()
    assert (await ingress.handle(body, sign_body("new-secret", body))).outcome != "rejected"
    body = event_body(event_id="event-old")
    assert (await ingress.handle(body, sign_body("old-secret", body))).outcome != "rejected"
    body = event_body(event_id="event-bad")
    assert (await ingress.handle(body, sign_body("bad", body))).outcome == "rejected"


async def test_stale_event_rejected(engine_factory):
    harness = await engine_factory()
    ingress = make_ingress(harness)
    body = event_body(occurred_at=datetime.now(UTC) - timedelta(hours=2))
    outcome = await ingress.handle(body, None)
    assert outcome.outcome == "rejected"
    assert outcome.reason == "event_timestamp_outside_window"


async def test_event_resumes_suspended_execution_and_dedupes(engine_factory):
    harness = await engine_factory()
    ingress = make_ingress(harness)
    invocation = GraphInvocation(
        graph_id="employee-followup", input={"employee_id": "e1", "message": "Ping"}
    )
    await harness.engine.invoke(invocation)

    correlation_id = f"{invocation.execution_id}:thread-1"
    body = event_body(correlation_id=correlation_id)
    first = await ingress.handle(body, None)
    assert first.outcome == "dispatched"
    assert first.result.status == ResultStatus.COMPLETED

    duplicate = await ingress.handle(body, None)
    assert duplicate.outcome == "duplicate"

    # A new event_id with an already-consumed correlation must not resume again.
    second = await ingress.handle(
        event_body(event_id="event-2", correlation_id=correlation_id), None
    )
    assert second.outcome == "duplicate"
    record = await harness.store.get_execution(invocation.execution_id)
    assert record.attempt_count == 2


async def test_event_before_suspension_commit_is_not_lost(engine_factory):
    harness = await engine_factory()
    ingress = make_ingress(harness)

    early_event = InboundEvent(
        event_id="event-early",
        correlation_id="exec-early:thread-1",
        event_type="teams.message.received",
        payload={"text": "Early reply"},
    )
    assert await harness.store.accept_event(early_event) is True
    early = await ingress.process_pending()
    assert early == 1
    stored = await harness.store.get_inbox_event("event-early")
    assert stored.status == InboxStatus.FAILED

    invocation = GraphInvocation(
        graph_id="employee-followup",
        execution_id="exec-early",
        input={"employee_id": "e9", "message": "Ping"},
    )
    suspended = await harness.engine.invoke(invocation)
    assert suspended.status == ResultStatus.SUSPENDED

    # Node/Service on_suspended callback would normally scan; simulate it here.
    processed = await ingress.process_pending()
    assert processed == 1
    record = await harness.store.get_execution(invocation.execution_id)
    assert record.status.value == "COMPLETED"
    stored = await harness.store.get_inbox_event("event-early")
    assert stored.status == InboxStatus.DISPATCHED


async def test_unknown_correlation_quarantined_after_attempts(engine_factory):
    def one_attempt(settings):
        settings.runtime.event_max_attempts = 1
        settings.runtime.event_grace_seconds = 0

    harness = await engine_factory(settings_mutator=one_attempt)
    ingress = make_ingress(harness)
    outcome = await ingress.handle(event_body(correlation_id="unknown"), None)
    assert outcome.outcome == "quarantined"
    assert outcome.reason == "unknown_correlation"


async def test_unknown_correlation_retries_with_backoff_before_quarantine(engine_factory):
    def retry_policy(settings):
        settings.runtime.event_max_attempts = 3
        settings.runtime.event_grace_seconds = 300
        settings.runtime.event_retry_backoff_seconds = 5

    harness = await engine_factory(settings_mutator=retry_policy)
    ingress = make_ingress(harness)
    outcome = await ingress.handle(event_body(correlation_id="not-yet"), None)
    assert outcome.outcome == "accepted"
    assert outcome.reason == "retry_scheduled"
    stored = await harness.store.get_inbox_event("event-1")
    assert stored.status == InboxStatus.FAILED
    assert stored.next_attempt_at is not None
    assert stored.next_attempt_at > stored.last_attempt_at
    # Not due yet, so the recovery scan must not process it.
    assert await ingress.process_pending() == 0


async def test_unknown_correlation_quarantines_after_grace(engine_factory):
    def retry_policy(settings):
        settings.runtime.event_max_attempts = 2
        settings.runtime.event_grace_seconds = 0
        settings.runtime.event_retry_backoff_seconds = 0

    harness = await engine_factory(settings_mutator=retry_policy)
    ingress = make_ingress(harness)
    first = await ingress.handle(event_body(correlation_id="still-unknown"), None)
    assert first.outcome == "accepted"
    assert first.reason == "retry_scheduled"
    second = await ingress.process_pending()
    assert second == 1
    stored = await harness.store.get_inbox_event("event-1")
    assert stored.status == InboxStatus.QUARANTINED
    assert stored.quarantine_reason == "UNKNOWN_CORRELATION"


async def test_unauthorized_event_is_not_persisted(engine_factory):
    def secure(settings):
        settings.events.secret = SecretStr("top-secret")
        settings.events.insecure_dev_mode = False

    harness = await engine_factory(settings_mutator=secure)
    ingress = make_ingress(harness)
    outcome = await ingress.handle(event_body(), "sha256=deadbeef")
    assert outcome.outcome == "rejected"
    assert await harness.store.get_inbox_event("event-1") is None


async def test_event_payload_is_encrypted_at_rest_and_decrypted_for_resume(engine_factory):
    key = Fernet.generate_key().decode()

    def encrypt(settings):
        settings.events.payload_encryption_key = SecretStr(key)

    harness = await engine_factory(settings_mutator=encrypt)
    ingress = make_ingress(harness)
    invocation = GraphInvocation(
        graph_id="employee-followup", input={"employee_id": "e-enc", "message": "Ping"}
    )
    suspended = await harness.engine.invoke(invocation)
    corr = suspended.suspensions[0].correlation_id
    outcome = await ingress.handle(event_body(correlation_id=corr, text="Secret reply"), None)
    assert outcome.outcome == "dispatched"
    stored = await harness.store.get_inbox_event("event-1")
    assert stored is not None
    assert "__dw_encrypted__" in stored.payload
    assert "Secret reply" not in str(stored.payload)
    record = await harness.store.get_execution(invocation.execution_id)
    assert record.final_output["reply_text"] == "Secret reply"
