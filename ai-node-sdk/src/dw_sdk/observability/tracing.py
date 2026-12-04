# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Execution tracing primitives for the debugger (node/graph input/output).

Tracing is opt-in. When disabled the service uses :class:`NoopTracer`, so normal
execution does not persist or copy business payloads.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from dw_sdk.contracts.envelopes import utcnow
from dw_sdk.errors.base import redact_mapping

logger = logging.getLogger(__name__)


class TraceEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | None = None
    execution_id: str
    attempt_id: str
    graph_id: str
    node_id: str | None = None
    event_type: str
    status: str = "ok"  # ok | error | suspended | cancelled
    timestamp: datetime = Field(default_factory=utcnow)
    duration_ms: float | None = None
    input: Any = None
    output: Any = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None


class TraceSink(Protocol):
    async def __call__(self, events: Sequence[TraceEvent]) -> None: ...


class TraceRecorder(Protocol):
    async def emit(
        self,
        event_type: str,
        *,
        node_id: str | None = None,
        status: str = "ok",
        input: Any = None,
        output: Any = None,
        metadata: dict[str, Any] | None = None,
        duration_ms: float | None = None,
        error_code: str | None = None,
    ) -> None: ...


class NoopTracer:
    async def emit(self, event_type: str, **_: Any) -> None:
        return None


class ExecutionTracer:
    """Builds trace events and sends them to a durable sink.

    The sink call must never break business execution; failures are logged and
    swallowed by the tracer.
    """

    def __init__(
        self,
        sink: TraceSink,
        *,
        execution_id: str,
        attempt_id: str,
        graph_id: str,
        capture_io: bool = False,
        max_payload_chars: int = 20_000,
    ) -> None:
        self._sink = sink
        self._execution_id = execution_id
        self._attempt_id = attempt_id
        self._graph_id = graph_id
        self._capture_io = capture_io
        self._max_payload_chars = max_payload_chars

    def _bounded(self, value: Any) -> Any:
        if value is None:
            return None
        try:
            if hasattr(value, "model_dump"):
                value = value.model_dump(mode="json")
            safe = redact_mapping(value, max_string_length=self._max_payload_chars)
            text = json.dumps(safe, default=str, ensure_ascii=False)
        except Exception:
            return {"_truncated": True, "preview": str(value)[: self._max_payload_chars]}
        if len(text) <= self._max_payload_chars:
            return safe
        return {"_truncated": True, "preview": text[: self._max_payload_chars]}

    async def emit(
        self,
        event_type: str,
        *,
        node_id: str | None = None,
        status: str = "ok",
        input: Any = None,
        output: Any = None,
        metadata: dict[str, Any] | None = None,
        duration_ms: float | None = None,
        error_code: str | None = None,
    ) -> None:
        try:
            event = TraceEvent(
                execution_id=self._execution_id,
                attempt_id=self._attempt_id,
                graph_id=self._graph_id,
                node_id=node_id,
                event_type=event_type,
                status=status,
                duration_ms=duration_ms,
                input=self._bounded(input) if self._capture_io else None,
                output=self._bounded(output) if self._capture_io else None,
                metadata=metadata or {},
                error_code=error_code,
            )
            await self._sink([event])
        except Exception:
            logger.warning("execution trace write failed", exc_info=True)


__all__ = [
    "ExecutionTracer",
    "NoopTracer",
    "TraceEvent",
    "TraceRecorder",
    "TraceSink",
]
