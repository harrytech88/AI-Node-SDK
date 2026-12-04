# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json

import pytest
from dw_sdk.contracts import (
    ArtifactRef,
    GraphInvocation,
    GraphResult,
    InboundEvent,
    ResultStatus,
    ResumeMode,
    ResumeRequest,
)
from pydantic import ValidationError


def test_invocation_round_trips_json():
    invocation = GraphInvocation(
        graph_id="document-review",
        execution_id="exec-1",
        input={"document_id": "doc-1"},
        artifacts=[ArtifactRef(uri="s3://bucket/doc.pdf", content_type="application/pdf", size=12)],
        metadata={"flowable_task_id": "task-1"},
    )
    restored = GraphInvocation.model_validate_json(invocation.model_dump_json())
    assert restored == invocation


def test_result_envelope_has_no_intermediate_state():
    result = GraphResult(
        status=ResultStatus.COMPLETED,
        execution_id="exec-1",
        output={"approved": True},
        artifacts=[],
        metadata={},
    )
    payload = json.loads(result.model_dump_json())
    assert payload["status"] == "completed"
    assert payload["output"] == {"approved": True}


def test_invalid_envelope_rejected():
    with pytest.raises(ValidationError):
        GraphInvocation(graph_id="", input={})
    with pytest.raises(ValidationError):
        GraphInvocation(graph_id="x", input=[], artifacts=[])


def test_artifact_requires_scheme():
    with pytest.raises(ValidationError):
        ArtifactRef(uri="not-a-uri")
    with pytest.raises(ValidationError):
        ArtifactRef(uri="file:///x", size=-1)


def test_resume_request_payload_shapes():
    request = ResumeRequest(
        execution_id="exec-1",
        graph_id="employee-followup",
        resume_mode=ResumeMode.FLOWABLE,
        event={"type": "teams.message.received", "payload": {"text": "hi"}},
    )
    assert request.resume_payload() == {
        "type": "teams.message.received",
        "payload": {"text": "hi"},
    }
    request2 = ResumeRequest(
        execution_id="exec-1", graph_id="g", input={"decision": "approved"}
    )
    assert request2.resume_payload() == {"decision": "approved"}


def test_inbound_event_requires_identity():
    event = InboundEvent(correlation_id="corr-1", event_type="x", payload={"a": 1})
    assert event.event_id
    assert event.occurred_at.tzinfo is not None
    with pytest.raises(ValidationError):
        InboundEvent(correlation_id="", event_type="x")
