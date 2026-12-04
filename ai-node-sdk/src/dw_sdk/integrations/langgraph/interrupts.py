# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Standard LangGraph suspension/resume helpers.

LangGraph owns interrupt and checkpoint semantics. The SDK only standardizes the
payload so the service can persist correlation metadata and later route events.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any
from uuid import uuid4

from langgraph.types import Command, interrupt
from pydantic import BaseModel, ConfigDict, Field

from dw_sdk.contracts.envelopes import ResumeMode, SuspensionMode
from dw_sdk.errors.base import execution_error


class SuspensionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    correlation_id: str = Field(default_factory=lambda: f"corr-{uuid4()}", min_length=1)
    event_type: str = Field(min_length=1)
    mode: SuspensionMode = SuspensionMode.EXTERNAL
    reason: str | None = None
    resume_modes: list[ResumeMode] = Field(
        default_factory=lambda: [ResumeMode.EVENT, ResumeMode.FLOWABLE]
    )
    expires_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


def suspend(request: SuspensionRequest) -> Any:
    """Durably interrupt the current Graph and return the resume payload later.

    Call this only after any non-idempotent outbound side effect has completed in
    a prior Node: LangGraph re-executes the interrupting Node from its start when
    it resumes.
    """

    return interrupt(request.model_dump(mode="json"))


def request_human_decision(
    correlation_id: str,
    *,
    reason: str = "Human decision required",
    event_type: str = "human.decision",
    expires_at: datetime | None = None,
    metadata: dict[str, Any] | None = None,
) -> Any:
    return suspend(
        SuspensionRequest(
            correlation_id=correlation_id,
            event_type=event_type,
            mode=SuspensionMode.HUMAN,
            reason=reason,
            resume_modes=[ResumeMode.EVENT],
            expires_at=expires_at,
            metadata=metadata or {},
        )
    )


def _value_of(item: Any) -> Any:
    value = getattr(item, "value", None)
    if value is not None:
        return value
    if isinstance(item, dict):
        return item.get("value", item)
    return item


def unwrap_resume(value: Any) -> dict[str, Any]:
    """Normalize the service's ``{"type","payload"}`` wrapper to the payload."""

    if isinstance(value, dict) and "payload" in value and isinstance(value["payload"], dict):
        if "type" in value:
            return dict(value["payload"])
    return dict(value or {})


def parse_suspensions(result: Any) -> list[SuspensionRequest]:
    """Extract standardized suspensions from an ``ainvoke`` result or snapshot."""

    interrupts: Iterable[Any] = ()
    if isinstance(result, dict):
        interrupts = result.get("__interrupt__") or ()
    elif hasattr(result, "interrupts"):
        interrupts = result.interrupts or ()
    requests: list[SuspensionRequest] = []
    for item in interrupts:
        value = _value_of(item)
        try:
            requests.append(SuspensionRequest.model_validate(value))
        except Exception as exc:
            raise execution_error(
                "Graph interrupted with an unrecognized suspension payload",
                reason="suspension_payload_invalid",
                payload_type=type(value).__name__,
            ) from exc
    return requests


__all__ = [
    "Command",
    "SuspensionRequest",
    "parse_suspensions",
    "request_human_decision",
    "suspend",
    "unwrap_resume",
]
