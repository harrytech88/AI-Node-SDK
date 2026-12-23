# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Offline evaluation runner and durable production evaluation emitter."""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from dw_sdk.artifacts.store import ArtifactStore
from dw_sdk.config.schemas import EvaluationSettings, MemorySettings
from dw_sdk.contracts.envelopes import (
    EvaluationEvent,
    ExecutionMetadata,
    GraphResult,
)
from dw_sdk.errors.base import normalize_exception, redact_mapping
from dw_sdk.execution.models import ExecutionStore, OutboxStatus
from dw_sdk.execution.scope import AttemptScope, GraphServices
from dw_sdk.llm.service import LLMService
from dw_sdk.mcp.client import ToolInvoker
from dw_sdk.memory.store import MemoryStore
from dw_sdk.node.base import BaseNode
from dw_sdk.node.runner import run_node
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.resources.manifest import PackageResourceResolver
from dw_sdk.runtime.concurrency import CancellationHandle, Deadline
from dw_sdk.skills import AgentsInstructions, SkillCatalog


class EvaluationCase(BaseModel):
    id: str
    input: dict[str, Any] = Field(default_factory=dict)
    expected: dict[str, Any] | None = None
    expected_error: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class CaseResult(BaseModel):
    case_id: str
    passed: bool
    output: dict[str, Any] | None = None
    error: str | None = None
    duration_ms: float | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class EvaluationReport(BaseModel):
    total: int
    passed: int
    failed: int
    results: list[CaseResult]

    @property
    def pass_rate(self) -> float:
        return self.passed / self.total if self.total else 0.0


def load_dataset(path: str | Path) -> list[EvaluationCase]:
    cases: list[EvaluationCase] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                cases.append(EvaluationCase.model_validate_json(stripped))
            except Exception as exc:
                raise ValueError(f"Invalid evaluation case at line {line_number}") from exc
    return cases


def _is_subset(expected: Any, actual: Any) -> bool:
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and _is_subset(value, actual[key]) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(actual, list) and len(expected) <= len(actual) and all(
            _is_subset(value, actual[index]) for index, value in enumerate(expected)
        )
    return expected == actual


async def run_graph_cases(
    graph: Any,
    cases: Sequence[EvaluationCase],
    *,
    output_model: type[BaseModel] | None = None,
    thread_prefix: str = "eval",
    config_factory: Callable[[EvaluationCase, str], dict[str, Any]] | None = None,
) -> EvaluationReport:
    """Run a compiled Graph per case. Intended for local/offline use.

    ``config_factory`` can supply an execution-scoped ``dw_scope`` for Graphs
    whose Nodes expect SDK services.
    """

    results: list[CaseResult] = []
    for case in cases:
        started = time.perf_counter()
        thread_id = f"{thread_prefix}-{case.id}"
        config = (
            config_factory(case, thread_id)
            if config_factory is not None
            else {"configurable": {"thread_id": thread_id}}
        )
        try:
            output = await graph.ainvoke(case.input, config)
            if isinstance(output, dict) and output.get("__interrupt__"):
                results.append(
                    CaseResult(
                        case_id=case.id,
                        passed=False,
                        error="Graph suspended and requires an external trigger",
                        duration_ms=(time.perf_counter() - started) * 1000.0,
                    )
                )
                continue
            if output_model is not None and isinstance(output, dict):
                output = output_model.model_validate(output).model_dump(mode="json")
            passed = case.expected is None or _is_subset(case.expected, output)
            results.append(
                CaseResult(
                    case_id=case.id,
                    passed=passed,
                    output=output if isinstance(output, dict) else None,
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                )
            )
        except Exception as exc:
            error_code = normalize_exception(exc).code
            results.append(
                CaseResult(
                    case_id=case.id,
                    passed=case.expected_error == error_code,
                    error=error_code,
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                )
            )
    passed_count = sum(1 for result in results if result.passed)
    return EvaluationReport(
        total=len(results), passed=passed_count, failed=len(results) - passed_count, results=results
    )


async def run_node_case(
    node: BaseNode,
    case: EvaluationCase,
    *,
    execution: ExecutionMetadata,
    llm: LLMService,
    tools: ToolInvoker,
    artifacts: ArtifactStore,
    resources: PackageResourceResolver,
    config: Mapping[str, Any] | None = None,
    telemetry: Telemetry | None = None,
    deadline_seconds: float = 30.0,
    skills: SkillCatalog | None = None,
    agents_md: AgentsInstructions | None = None,
    memory: MemoryStore | None = None,
    memory_settings: MemorySettings | None = None,
) -> CaseResult:
    started = time.perf_counter()
    telemetry = telemetry or Telemetry(enabled=False)
    services = GraphServices(
        llm=llm,
        tools=tools,
        artifacts=artifacts,
        resources=resources,
        telemetry=telemetry,
        config=config or {},
        skills=skills or SkillCatalog(),
        agents_md=agents_md or AgentsInstructions(),
        memory=memory,
        memory_settings=memory_settings or MemorySettings(),
    )
    scope = AttemptScope(
        execution=execution,
        services=services,
        deadline=Deadline.after(deadline_seconds),
        cancellation=CancellationHandle(),
    )
    try:
        output = await run_node(node, case.input, scope.context_for(node))
        passed = case.expected is None or _is_subset(case.expected, output)
        return CaseResult(
            case_id=case.id,
            passed=passed,
            output=output,
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )
    except Exception as exc:
        return CaseResult(
            case_id=case.id,
            passed=False,
            error=normalize_exception(exc).code,
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )


class EvaluationEmitter:
    """Writes sampled evaluation events to a durable outbox.

    Never lets an evaluation failure change the business result.
    """

    def __init__(
        self,
        settings: EvaluationSettings,
        store: ExecutionStore,
        *,
        capture_content: bool = False,
    ) -> None:
        self._settings = settings
        self._store = store
        self._capture_content = capture_content
        self._logger = logging.getLogger(__name__)

    def _sampled(self, execution_id: str) -> bool:
        if not self._settings.enabled or self._settings.sampling_ratio <= 0:
            return False
        if self._settings.sampling_ratio >= 1:
            return True
        bucket = int(hashlib.sha256(execution_id.encode("utf-8")).hexdigest()[:8], 16) % 10_000
        return bucket < int(self._settings.sampling_ratio * 10_000)

    async def emit(
        self,
        result: GraphResult,
        *,
        duration_ms: float | None = None,
        metrics: dict[str, Any] | None = None,
        content: dict[str, Any] | None = None,
    ) -> None:
        try:
            if not self._sampled(result.execution_id):
                return
            event = EvaluationEvent(
                execution_id=result.execution_id,
                graph_id=result.graph_id or "unknown",
                attempt_id=result.attempt_id,
                status=result.status,
                duration_ms=duration_ms if duration_ms is not None else result.duration_ms,
                error_code=result.error.code if result.error else None,
                metrics=redact_mapping(metrics or {}),
                content=redact_mapping(content) if self._capture_content and content else None,
            )
            await self._store.append_outbox("evaluation", event.model_dump(mode="json"))
        except Exception:
            self._logger.warning("evaluation event could not be persisted", exc_info=True)


class EvaluationPublisher:
    """Publishes evaluation outbox records; failures never affect execution."""

    def __init__(
        self,
        settings: EvaluationSettings,
        store: ExecutionStore,
        *,
        transport: Any | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._transport = transport
        self._logger = logging.getLogger(__name__)

    async def publish_pending(self, *, limit: int = 50) -> int:
        if not self._settings.enabled:
            return 0
        published = 0
        for record in await self._store.pending_outbox(
            limit=limit, topic="evaluation"
        ):
            try:
                await self._publish(record.payload)
                await self._store.mark_outbox(record.id, OutboxStatus.PUBLISHED)
                published += 1
            except Exception as exc:
                await self._store.mark_outbox(
                    record.id, OutboxStatus.FAILED, error=type(exc).__name__
                )
        return published

    async def _publish(self, payload: dict[str, Any]) -> None:
        if self._settings.transport == "log":
            self._logger.info("evaluation event", extra={"evaluation_event": True})
            return
        if self._settings.transport == "http":
            if not self._settings.endpoint:
                raise ValueError("evaluation endpoint is required for http transport")
            import httpx

            async with httpx.AsyncClient(timeout=self._settings.timeout_seconds) as client:
                response = await client.post(self._settings.endpoint, json=payload)
                response.raise_for_status()
            return
        if self._settings.transport == "custom" and self._transport is not None:
            await self._transport(payload)
            return
        raise ValueError(f"Unsupported evaluation transport: {self._settings.transport}")
