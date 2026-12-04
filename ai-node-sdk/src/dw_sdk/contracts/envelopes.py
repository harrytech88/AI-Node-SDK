# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Public data contracts shared by SDK, service, adapters, and DW packages."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4()}"


class ContractModel(BaseModel):
    """Base for wire contracts: strict about unknown fields."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ResultStatus(str, Enum):
    COMPLETED = "completed"
    SUSPENDED = "suspended"
    BUSINESS_ERROR = "business_error"
    TECHNICAL_ERROR = "technical_error"
    CANCELLED = "cancelled"


class ResumeMode(str, Enum):
    FLOWABLE = "flowable"
    EVENT = "event"


class SuspensionMode(str, Enum):
    EXTERNAL = "external"
    HUMAN = "human"


class ArtifactRef(ContractModel):
    """Reference to large/binary content stored outside ordinary JSON payloads."""

    uri: str = Field(min_length=1, max_length=2048)
    content_type: str | None = Field(default=None, max_length=255)
    size: int | None = Field(default=None, ge=0)
    checksum: str | None = Field(default=None, max_length=255)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("uri")
    @classmethod
    def _validate_uri(cls, value: str) -> str:
        if "://" not in value:
            raise ValueError("artifact uri must include a scheme, e.g. file:// or s3://")
        scheme = value.split("://", 1)[0].lower()
        if not scheme or not scheme.replace("-", "").replace("+", "").isalnum():
            raise ValueError("artifact uri scheme is invalid")
        return value


class ExecutionMetadata(ContractModel):
    """Execution identity propagated through Nodes and telemetry.

    Business payloads must not be stored here.
    """

    package_id: str
    package_version: str = "0.0.0"
    graph_id: str
    execution_id: str
    attempt_id: str
    resume_mode: ResumeMode | None = None
    trigger: str = "start"
    correlation_id: str | None = None
    traceparent: str | None = None
    flowable_process_instance_id: str | None = None
    flowable_task_id: str | None = None
    external_task_id: str | None = None
    deadline_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class GraphInvocation(ContractModel):
    """Logical invocation envelope; transport fields are adapted by integrations."""

    graph_id: str = Field(min_length=1, max_length=255)
    execution_id: str = Field(default_factory=lambda: new_id("exec"), min_length=1, max_length=255)
    input: dict[str, Any] = Field(default_factory=dict)
    artifacts: list[ArtifactRef] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("input", "metadata")
    @classmethod
    def _must_be_json_object(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValueError("must be a JSON object")
        return value


class SuspensionReceipt(ContractModel):
    """Safe, public handle for a durable suspension. Contains no Graph state."""

    correlation_id: str
    event_type: str
    mode: SuspensionMode
    reason: str | None = None
    resume_modes: list[ResumeMode] = Field(default_factory=lambda: [ResumeMode.EVENT])
    expires_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ErrorInfo(ContractModel):
    code: str
    message: str
    retryable: bool = False
    category: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    bpmn_error_code: str | None = None


class GraphResult(ContractModel):
    """Final public envelope. Intermediate Graph/Node state is never included."""

    status: ResultStatus
    execution_id: str
    graph_id: str | None = None
    attempt_id: str | None = None
    output: dict[str, Any] | None = None
    artifacts: list[ArtifactRef] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    suspensions: list[SuspensionReceipt] = Field(default_factory=list)
    error: ErrorInfo | None = None
    duration_ms: float | None = None

    @property
    def suspension(self) -> SuspensionReceipt | None:
        return self.suspensions[0] if self.suspensions else None


class ResumeEvent(ContractModel):
    type: str = Field(min_length=1, max_length=255)
    payload: dict[str, Any] = Field(default_factory=dict)


class ResumeRequest(ContractModel):
    execution_id: str = Field(min_length=1, max_length=255)
    graph_id: str = Field(min_length=1, max_length=255)
    resume_mode: ResumeMode = ResumeMode.FLOWABLE
    event: ResumeEvent | None = None
    input: dict[str, Any] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def resume_payload(self) -> dict[str, Any]:
        if self.event is not None:
            return {"type": self.event.type, "payload": self.event.payload}
        return dict(self.input or {})


class InboundEvent(ContractModel):
    """External event envelope accepted by authenticated event ingress."""

    event_id: str = Field(default_factory=lambda: new_id("event"), min_length=1, max_length=255)
    correlation_id: str = Field(min_length=1, max_length=255)
    event_type: str = Field(min_length=1, max_length=255)
    occurred_at: datetime = Field(default_factory=utcnow)
    payload: dict[str, Any] = Field(default_factory=dict)
    source: str | None = Field(default=None, max_length=255)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("occurred_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return value if value.tzinfo else value.replace(tzinfo=UTC)


class EvaluationEvent(ContractModel):
    """Durable, asynchronous production evaluation event (no raw content by default)."""

    event_id: str = Field(default_factory=lambda: new_id("eval"))
    execution_id: str
    graph_id: str
    status: ResultStatus
    attempt_id: str | None = None
    duration_ms: float | None = None
    error_code: str | None = None
    sampled: bool = True
    metrics: dict[str, Any] = Field(default_factory=dict)
    content: dict[str, Any] | None = None
    created_at: datetime = Field(default_factory=utcnow)
