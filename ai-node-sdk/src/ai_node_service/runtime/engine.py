# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Graph dispatch, durable attempts, suspension, and atomic resume coordination."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from urllib.parse import urlparse

import jsonschema
from dw_sdk.contracts.envelopes import (
    ArtifactRef,
    ErrorInfo,
    ExecutionMetadata,
    GraphInvocation,
    GraphResult,
    ResultStatus,
    ResumeMode,
    SuspensionMode,
    SuspensionReceipt,
    new_id,
)
from dw_sdk.errors.base import (
    BusinessError,
    ErrorCategory,
    TechnicalError,
    concurrency_error,
    correlation_error,
    normalize_exception,
    validation_error,
)
from dw_sdk.execution.models import (
    AttemptClaim,
    AttemptStatus,
    CorrelationRecord,
    ExecutionRecord,
    ExecutionStatus,
    ExecutionStore,
    PendingInvocationRecord,
)
from dw_sdk.execution.scope import AttemptScope, GraphServices
from dw_sdk.integrations.flowable.mapper import FlowableInvocation
from dw_sdk.integrations.langgraph.interrupts import parse_suspensions
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.observability.tracing import ExecutionTracer, NoopTracer
from dw_sdk.package import GraphSpec
from dw_sdk.runtime.concurrency import CancellationHandle, ConcurrencyLimiter, Deadline
from langgraph.types import Command
from pydantic import ValidationError as PydanticValidationError

from ai_node_service.settings import AppSettings

logger = logging.getLogger(__name__)

SuspendedCallback = Callable[[str, list[str]], Awaitable[None]]


class ExecutionEngine:
    def __init__(
        self,
        *,
        package_id: str,
        package_version: str,
        compatibility_id: str,
        graph_specs: Mapping[str, GraphSpec],
        graphs: Mapping[str, Any],
        store: ExecutionStore,
        settings: AppSettings,
        services: GraphServices,
        telemetry: Telemetry,
        checkpointer: Any | None = None,
        limiter: ConcurrencyLimiter | None = None,
        worker_id: str | None = None,
        evaluation: Any | None = None,
        on_suspended: SuspendedCallback | None = None,
    ) -> None:
        self.package_id = package_id
        self.package_version = package_version
        self.compatibility_id = compatibility_id
        self._specs = dict(graph_specs)
        self._graphs = dict(graphs)
        self._store = store
        self._settings = settings
        self._services = services
        self._telemetry = telemetry
        self._checkpointer = checkpointer
        self._limiter = limiter or ConcurrencyLimiter(
            settings.runtime.global_concurrency, settings.runtime.per_graph_concurrency
        )
        self._worker_id = worker_id or f"service-{new_id('worker')}"
        self._evaluation = evaluation
        self._on_suspended = on_suspended
        self._active: dict[str, CancellationHandle] = {}

    # ---- public API -----------------------------------------------------

    async def invoke(
        self,
        invocation: GraphInvocation,
        *,
        trigger: str = "api",
        metadata: dict[str, Any] | None = None,
    ) -> GraphResult:
        spec = self._specs.get(invocation.graph_id)
        if spec is None:
            raise validation_error(
                "Unknown graph_id", graph_id=invocation.graph_id, available=sorted(self._specs)
            )
        graph_input = self._validate_input(spec, invocation.input)
        execution_id = invocation.execution_id
        existing = await self._ensure_execution(
            execution_id=execution_id,
            graph_id=invocation.graph_id,
            metadata={
                **invocation.metadata,
                **(metadata or {}),
                "_artifacts": [
                    artifact.model_dump(mode="json") for artifact in invocation.artifacts
                ],
            },
        )
        existing = self._assert_compatible(existing)
        retryable_failure = (
            existing.status == ExecutionStatus.FAILED
            and bool(existing.error_retryable)
            and trigger in {"flowable", "retry"}
        )
        if retryable_failure:
            if self._settings.runtime.retry_mode == "fail_fast":
                raise TechnicalError(
                    ErrorCategory.EXECUTION,
                    "This execution failed after a partial run; explicit operator retry is required.",
                    details={"execution_id": execution_id, "retry_mode": "fail_fast"},
                    retryable=False,
                    code="RETRY_NOT_ALLOWED",
                )
            await self._reset_checkpoint(execution_id)
        if existing.terminal and not retryable_failure:
            return self._terminal_result(existing)
        if existing.waiting:
            raise concurrency_error(
                "Execution is suspended; use the resume path", execution_id=execution_id
            )
        if existing.status == ExecutionStatus.RUNNING:
            raise concurrency_error("Execution is already running", execution_id=execution_id)

        from_statuses = [ExecutionStatus.PENDING]
        if retryable_failure:
            from_statuses.append(ExecutionStatus.FAILED)

        async with self._limiter.acquire(
            spec.graph_id, timeout=self._settings.runtime.attempt_deadline_seconds
        ):
            claim = await self._store.claim_attempt(
                execution_id,
                attempt_id=new_id("attempt"),
                trigger=trigger,
                resume_mode=None,
                from_statuses=from_statuses,
                lease_seconds=self._settings.runtime.lease_seconds,
                worker_id=self._worker_id,
            )
            if claim is None:
                current = await self._store.get_execution(execution_id)
                if current is not None and current.terminal:
                    return self._terminal_result(current)
                raise concurrency_error(
                    "Execution could not be claimed for a new attempt",
                    execution_id=execution_id,
                )
            return await self._execute(
                spec=spec,
                claim=claim,
                graph_input=graph_input,
                resume_payload=None,
                trigger=trigger,
            )

    async def prepare_async(
        self,
        invocation: GraphInvocation,
        *,
        trigger: str = "api",
    ) -> ExecutionRecord:
        """Validate and durably enqueue an invocation for the async worker."""

        spec = self._specs.get(invocation.graph_id)
        if spec is None:
            raise validation_error(
                "Unknown graph_id", graph_id=invocation.graph_id, available=sorted(self._specs)
            )
        graph_input = self._validate_input(spec, invocation.input)
        metadata = {
            **invocation.metadata,
            "_artifacts": [
                artifact.model_dump(mode="json") for artifact in invocation.artifacts
            ],
        }
        self._validate_webhook(metadata.get("webhook_url"))
        existing = await self._ensure_execution(
            execution_id=invocation.execution_id,
            graph_id=invocation.graph_id,
            metadata=metadata,
        )
        existing = self._assert_compatible(existing)
        if existing.terminal or existing.waiting or existing.status == ExecutionStatus.RUNNING:
            return existing
        await self._store.enqueue_invocation(
            PendingInvocationRecord(
                execution_id=existing.execution_id,
                graph_id=existing.graph_id,
                input=graph_input,
                artifacts=[
                    artifact.model_dump(mode="json") for artifact in invocation.artifacts
                ],
                metadata=metadata,
            )
        )
        return existing

    def _validate_webhook(self, value: Any) -> None:
        if value is None:
            return
        if not self._settings.runtime.async_webhook_enabled:
            raise validation_error(
                "Webhook delivery is not enabled for this deployment",
                webhook="disabled",
            )
        url = str(value)
        parsed = urlparse(url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username
            or parsed.password
        ):
            raise validation_error("webhook_url must be an http(s) URL", webhook="invalid")
        if not any(
            url.startswith(prefix)
            for prefix in self._settings.runtime.async_webhook_allowlist
        ):
            raise validation_error(
                "webhook_url is not in the configured allowlist", webhook="not_allowed"
            )

    async def resume(
        self,
        execution_id: str,
        graph_id: str,
        *,
        trigger: str,
        resume_mode: ResumeMode | str,
        payload: dict[str, Any],
        event_type: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> GraphResult:
        existing = await self._store.get_execution(execution_id)
        if existing is None:
            raise correlation_error(
                "No execution exists for this resume request", execution_id=execution_id
            )
        if existing.graph_id != graph_id:
            raise validation_error(
                "graph_id does not match the suspended execution",
                execution_id=execution_id,
                graph_id=graph_id,
            )
        existing = self._assert_compatible(existing)
        spec = self._specs.get(graph_id)
        if spec is None:
            raise validation_error("Unknown graph_id", graph_id=graph_id)
        if existing.terminal:
            return self._terminal_result(existing)
        if existing.status == ExecutionStatus.RUNNING:
            raise concurrency_error(
                "Execution is already running; resume was already claimed",
                execution_id=execution_id,
            )
        if not existing.waiting:
            raise concurrency_error(
                "Execution is not waiting for a resume",
                execution_id=execution_id,
                status=existing.status.value,
            )
        resume_mode_value = ResumeMode(resume_mode)
        if resume_mode_value not in spec.allowed_resume_modes:
            raise validation_error(
                "Resume mode is not allowed for this Graph",
                execution_id=execution_id,
                resume_mode=resume_mode_value.value,
            )

        async with self._limiter.acquire(
            spec.graph_id, timeout=self._settings.runtime.attempt_deadline_seconds
        ):
            claim = await self._store.claim_attempt(
                execution_id,
                attempt_id=new_id("attempt"),
                trigger=trigger,
                resume_mode=resume_mode_value.value,
                from_statuses=[
                    ExecutionStatus.WAITING_EXTERNAL,
                    ExecutionStatus.WAITING_HUMAN,
                    ExecutionStatus.RESUME_PENDING,
                ],
                lease_seconds=self._settings.runtime.lease_seconds,
                worker_id=self._worker_id,
            )
            if claim is None:
                current = await self._store.get_execution(execution_id)
                if current is not None and current.terminal:
                    return self._terminal_result(current)
                raise concurrency_error(
                    "Resume was already claimed or the execution is running",
                    execution_id=execution_id,
                )
            return await self._execute(
                spec=spec,
                claim=claim,
                graph_input=None,
                resume_payload=payload,
                trigger=trigger,
                resume_mode=resume_mode_value,
                event_type=event_type,
            )

    async def invoke_flowable(self, invocation: FlowableInvocation) -> GraphResult:
        metadata = {
            **invocation.metadata,
            "flowable_topic": invocation.metadata.get("flowable_topic"),
        }
        existing = (
            await self._store.get_execution(invocation.execution_id)
            if invocation.execution_id
            else None
        )
        should_resume = invocation.is_resume or (existing is not None and existing.waiting)
        if should_resume:
            if not invocation.execution_id:
                raise validation_error("Flowable resume task is missing execution_id")
            payload = invocation.resume_event or {
                "type": "flowable.resume",
                "payload": invocation.input,
            }
            return await self.resume(
                invocation.execution_id,
                invocation.graph_id,
                trigger="flowable",
                resume_mode=ResumeMode.FLOWABLE,
                payload=payload,
                metadata=metadata,
            )
        graph_invocation = GraphInvocation(
            graph_id=invocation.graph_id,
            execution_id=invocation.execution_id or new_id("exec"),
            input=invocation.input,
            artifacts=invocation.artifacts,
            metadata=metadata,
        )
        return await self.invoke(graph_invocation, trigger="flowable", metadata=metadata)

    async def cancel(self, execution_id: str, *, reason: str = "CANCELLED") -> bool:
        handle = self._active.get(execution_id)
        if handle is not None:
            handle.cancel()
        return await self._store.cancel_execution(execution_id, reason=reason)

    async def get_execution(self, execution_id: str) -> ExecutionRecord | None:
        return await self._store.get_execution(execution_id)

    async def debug_snapshot(self, execution_id: str) -> dict[str, Any] | None:
        """Return the LangGraph checkpoint snapshot for debug UIs.

        This is intentionally exposed only through token-protected debug routes.
        """

        record = await self._store.get_execution(execution_id)
        if record is None:
            return None
        graph = self._graphs.get(record.graph_id)
        if graph is None:
            return {"execution_id": execution_id, "error": "graph_not_loaded"}
        try:
            snapshot = await graph.aget_state(
                {"configurable": {"thread_id": record.execution_id}}
            )
            interrupts = [
                getattr(item, "value", item) for item in (snapshot.interrupts or [])
            ]
            raw = {
                "execution_id": execution_id,
                "thread_id": record.execution_id,
                "values": snapshot.values,
                "next": list(snapshot.next or []),
                "interrupts": interrupts,
                "metadata": snapshot.metadata or {},
                "checkpoint_id": (snapshot.config or {})
                .get("configurable", {})
                .get("checkpoint_id"),
                "created_at": snapshot.created_at,
            }
            return json.loads(json.dumps(raw, default=str))
        except Exception as exc:
            logger.warning(
                "debug graph snapshot failed",
                extra={"execution_id": execution_id, "error": type(exc).__name__},
            )
            return {"execution_id": execution_id, "error": type(exc).__name__}

    # ---- execution ------------------------------------------------------

    async def _execute(
        self,
        *,
        spec: GraphSpec,
        claim: AttemptClaim,
        graph_input: dict[str, Any] | None,
        resume_payload: dict[str, Any] | None,
        trigger: str,
        resume_mode: ResumeMode | None = None,
        event_type: str | None = None,
    ) -> GraphResult:
        execution_id = claim.execution.execution_id
        attempt_id = claim.attempt.attempt_id
        started = time.perf_counter()
        deadline = Deadline.after(self._settings.runtime.attempt_deadline_seconds)
        cancellation = CancellationHandle()
        tracer = (
            ExecutionTracer(
                self._store.append_trace_events,
                execution_id=execution_id,
                attempt_id=attempt_id,
                graph_id=spec.graph_id,
                capture_io=self._settings.debug.capture_io,
                max_payload_chars=self._settings.debug.max_payload_chars,
            )
            if self._settings.debug.enabled
            else NoopTracer()
        )
        self._active[execution_id] = cancellation
        execution_metadata = ExecutionMetadata(
            package_id=self.package_id,
            package_version=self.package_version,
            graph_id=spec.graph_id,
            execution_id=execution_id,
            attempt_id=attempt_id,
            resume_mode=resume_mode,
            trigger=trigger,
            correlation_id=claim.execution.correlation_id,
            deadline_at=deadline.deadline_at,
            flowable_process_instance_id=claim.execution.metadata.get(
                "flowable_process_instance_id"
            ),
            flowable_task_id=claim.execution.metadata.get("flowable_task_id"),
            external_task_id=claim.execution.metadata.get("external_task_id"),
            metadata=claim.execution.metadata,
        )
        scope = AttemptScope(
            execution=execution_metadata,
            services=self._services,
            deadline=deadline,
            cancellation=cancellation,
            tracer=tracer,
            input_artifacts=[
                ArtifactRef.model_validate(item)
                for item in claim.execution.metadata.get("_artifacts", [])
            ],
        )
        graph = self._graphs[spec.graph_id]
        config: dict[str, Any] = {
            "configurable": {
                "thread_id": execution_id,
                "dw_scope": scope,
                "checkpoint_ns": "",
            },
            "recursion_limit": 100,
        }
        heartbeat = asyncio.create_task(self._heartbeat(execution_id, attempt_id))
        cancel_watch = asyncio.create_task(
            self._watch_cancellation(execution_id, attempt_id, cancellation)
        )
        try:
            with self._telemetry.span(
                "graph.attempt",
                {
                    "graph.id": spec.graph_id,
                    "execution.id": execution_id,
                    "attempt.id": attempt_id,
                    "trigger": trigger,
                    "resume_mode": resume_mode.value if resume_mode else "start",
                },
            ):
                await tracer.emit(
                    "graph.start",
                    input=graph_input
                    if graph_input is not None
                    else {"resume": resume_payload},
                    metadata={
                        "trigger": trigger,
                        "resume_mode": resume_mode.value if resume_mode else "start",
                    },
                )
                try:
                    async with asyncio.timeout(self._settings.runtime.attempt_deadline_seconds):
                        result = await graph.ainvoke(
                            Command(resume=resume_payload) if resume_payload is not None else graph_input,
                            config,
                        )
                except asyncio.CancelledError:
                    await tracer.emit(
                        "graph.cancelled", status="cancelled", error_code="CANCELLED"
                    )
                    await self._store.finish_attempt(
                        execution_id,
                        attempt_id,
                        attempt_status=AttemptStatus.CANCELLED,
                        execution_status=ExecutionStatus.CANCELLED,
                        error_code="CANCELLED",
                        error_retryable=False,
                    )
                    raise
                except BusinessError as exc:
                    await tracer.emit(
                        "graph.error",
                        status="error",
                        error_code=exc.code,
                        metadata={"business_error": True},
                    )
                    await self._store.finish_attempt(
                        execution_id,
                        attempt_id,
                        attempt_status=AttemptStatus.BUSINESS_ERROR,
                        execution_status=ExecutionStatus.BUSINESS_ERROR,
                        error_code=exc.code,
                        error_retryable=False,
                    )
                    business_result = self._business_result(claim, exc, started)
                    await self._emit_evaluation(business_result)
                    return business_result
                except Exception as exc:
                    error = normalize_exception(exc, operation="graph.execute")
                    if isinstance(error, BusinessError):  # defensive
                        await self._store.finish_attempt(
                            execution_id,
                            attempt_id,
                            attempt_status=AttemptStatus.BUSINESS_ERROR,
                            execution_status=ExecutionStatus.BUSINESS_ERROR,
                            error_code=error.code,
                            error_retryable=False,
                        )
                        business_result = self._business_result(claim, error, started)
                        await self._emit_evaluation(business_result)
                        return business_result
                    if error.category == ErrorCategory.CANCELLATION:
                        cancelled_result = self._cancelled_result(claim, started)
                        await tracer.emit(
                            "graph.cancelled",
                            status="cancelled",
                            error_code=error.code,
                        )
                        await self._emit_evaluation(cancelled_result)
                        return cancelled_result
                    await tracer.emit(
                        "graph.error",
                        status="error",
                        error_code=error.code,
                        metadata={"retryable": error.retryable},
                    )
                    await self._record_failure(claim, error, resume_mode=resume_mode)
                    technical_result = self._technical_result(claim, error, started)
                    await self._emit_evaluation(technical_result)
                    return technical_result

                if cancellation.cancelled:
                    cancelled_result = self._cancelled_result(claim, started)
                    await self._emit_evaluation(cancelled_result)
                    return cancelled_result

                suspensions = parse_suspensions(result)
                if suspensions:
                    suspended_result = await self._record_suspension(
                        claim, suspensions, started, trigger=trigger
                    )
                    await tracer.emit(
                        "graph.suspend",
                        status="suspended",
                        output={
                            "suspensions": [
                                receipt.model_dump(mode="json")
                                for receipt in suspended_result.suspensions
                            ]
                        },
                    )
                    return suspended_result

                try:
                    output = self._validate_output(spec, result)
                except Exception as exc:
                    error = normalize_exception(exc, operation="graph.output")
                    await tracer.emit(
                        "graph.error",
                        status="error",
                        error_code=error.code,
                        metadata={"retryable": error.retryable},
                    )
                    await self._record_failure(claim, error, resume_mode=resume_mode)
                    technical_result = self._technical_result(claim, error, started)
                    await self._emit_evaluation(technical_result)
                    return technical_result
                artifacts: list[ArtifactRef] = []
                if spec.artifact_extractor is not None:
                    try:
                        artifacts = list(spec.artifact_extractor(output))
                    except Exception as exc:
                        raise normalize_exception(exc, operation="graph.artifacts") from exc
                replay_output = (
                    self._settings.runtime.persist_final_output
                    or self._settings.runtime.output_replay_mode == "ledger"
                )
                final_output = output if replay_output else None
                stored = await self._store.finish_attempt(
                    execution_id,
                    attempt_id,
                    attempt_status=AttemptStatus.COMPLETED,
                    execution_status=ExecutionStatus.COMPLETED,
                    final_output=final_output,
                )
                if not stored:
                    raise concurrency_error(
                        "Completed attempt no longer owns the execution",
                        execution_id=execution_id,
                        attempt_id=attempt_id,
                    )
                await tracer.emit(
                    "graph.end",
                    output=output,
                    status="ok",
                    metadata={"artifacts": len(artifacts)},
                )
                graph_result = GraphResult(
                    status=ResultStatus.COMPLETED,
                    execution_id=execution_id,
                    graph_id=spec.graph_id,
                    attempt_id=attempt_id,
                    output=output,
                    artifacts=artifacts,
                    metadata={"package_id": self.package_id},
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                )
                await self._emit_evaluation(graph_result)
                return graph_result
        finally:
            heartbeat.cancel()
            cancel_watch.cancel()
            await asyncio.gather(
                heartbeat, cancel_watch, return_exceptions=True
            )
            self._active.pop(execution_id, None)
            self._telemetry.record_histogram(
                "graph.attempt.duration",
                (time.perf_counter() - started) * 1000.0,
                {"graph.id": spec.graph_id},
            )

    async def _watch_cancellation(
        self,
        execution_id: str,
        attempt_id: str,
        cancellation: CancellationHandle,
    ) -> None:
        interval = max(0.1, self._settings.runtime.cancel_poll_seconds)
        while True:
            await asyncio.sleep(interval)
            try:
                record = await self._store.get_execution(execution_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("cancellation poll failed", exc_info=True)
                continue
            if (
                record is None
                or record.status != ExecutionStatus.RUNNING
                or record.current_attempt_id != attempt_id
            ):
                cancellation.cancel()
                return

    async def _heartbeat(self, execution_id: str, attempt_id: str) -> None:
        interval = max(1.0, self._settings.runtime.heartbeat_seconds)
        while True:
            await asyncio.sleep(interval)
            try:
                maintained = await self._store.touch_attempt(
                    execution_id, attempt_id, lease_seconds=self._settings.runtime.lease_seconds
                )
                if not maintained:
                    logger.warning(
                        "Attempt lease is no longer owned; stopping heartbeat",
                        extra={"execution_id": execution_id, "attempt_id": attempt_id},
                    )
                    return
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Attempt heartbeat failed", exc_info=True)

    async def _record_suspension(
        self,
        claim: AttemptClaim,
        suspensions,
        started: float,
        *,
        trigger: str,
    ) -> GraphResult:
        execution_id = claim.execution.execution_id
        attempt_id = claim.attempt.attempt_id
        expires_candidates = [item.expires_at for item in suspensions if item.expires_at]
        expires_at = min(expires_candidates) if expires_candidates else None
        if expires_at is None and self._settings.runtime.lease_seconds:
            # No implicit expiry: config controls this via explicit request values.
            expires_at = None
        waiting_status = (
            ExecutionStatus.WAITING_HUMAN
            if any(item.mode == SuspensionMode.HUMAN for item in suspensions)
            else ExecutionStatus.WAITING_EXTERNAL
        )
        correlations = [
            CorrelationRecord(
                correlation_id=item.correlation_id,
                event_type=item.event_type,
                execution_id=execution_id,
                attempt_id=attempt_id,
                expires_at=item.expires_at or expires_at,
                metadata={"reason": item.reason, **item.metadata} if item.reason else item.metadata,
            )
            for item in suspensions
        ]
        committed = await self._store.suspend_execution(
            execution_id,
            attempt_id,
            waiting_status=waiting_status,
            correlations=correlations,
            expires_at=expires_at,
        )
        if not committed:
            raise concurrency_error(
                "Suspension could not be committed durably; execution ownership changed",
                execution_id=execution_id,
                attempt_id=attempt_id,
            )
        receipts = [
            SuspensionReceipt(
                correlation_id=item.correlation_id,
                event_type=item.event_type,
                mode=item.mode,
                reason=item.reason,
                resume_modes=item.resume_modes,
                expires_at=item.expires_at or expires_at,
                metadata=item.metadata,
            )
            for item in suspensions
        ]
        result = GraphResult(
            status=ResultStatus.SUSPENDED,
            execution_id=execution_id,
            graph_id=claim.execution.graph_id,
            attempt_id=attempt_id,
            suspensions=receipts,
            metadata={"package_id": self.package_id, "waiting_status": waiting_status.value},
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )
        self._telemetry.increment(
            "execution.suspended", attributes={"graph.id": claim.execution.graph_id}
        )
        await self._emit_evaluation(result)
        if self._on_suspended is not None:
            try:
                await self._on_suspended(
                    execution_id, [item.correlation_id for item in suspensions]
                )
            except Exception:
                logger.warning("Post-suspension event scan failed", exc_info=True)
        return result

    async def _record_failure(
        self,
        claim: AttemptClaim,
        error: TechnicalError,
        *,
        resume_mode: ResumeMode | None,
    ) -> None:
        previous_status = claim.execution.status
        if resume_mode is not None and error.retryable and previous_status.waiting:
            execution_status = (
                ExecutionStatus.WAITING_HUMAN
                if previous_status == ExecutionStatus.WAITING_HUMAN
                else ExecutionStatus.WAITING_EXTERNAL
            )
            expires_at = claim.execution.expires_at
        else:
            execution_status = ExecutionStatus.FAILED
            expires_at = None
        await self._store.finish_attempt(
            claim.execution.execution_id,
            claim.attempt.attempt_id,
            attempt_status=AttemptStatus.TECHNICAL_ERROR,
            execution_status=execution_status,
            error_code=error.code,
            error_retryable=error.retryable,
            expires_at=expires_at,
        )

    # ---- helpers --------------------------------------------------------

    async def _reset_checkpoint(self, execution_id: str) -> None:
        delete = getattr(self._checkpointer, "adelete_thread", None)
        if delete is None:
            raise TechnicalError(
                ErrorCategory.CHECKPOINT,
                "Checkpoint restart was requested but the checkpointer cannot delete a thread.",
                details={"execution_id": execution_id},
                retryable=False,
                code="RETRY_NOT_ALLOWED",
            )
        await delete(execution_id)

    async def _ensure_execution(
        self, *, execution_id: str, graph_id: str, metadata: dict[str, Any]
    ) -> ExecutionRecord:
        existing = await self._store.get_execution(execution_id)
        if existing is not None:
            return existing
        record = ExecutionRecord(
            execution_id=execution_id,
            graph_id=graph_id,
            package_id=self.package_id,
            package_version=self.package_version,
            compatibility_id=self.compatibility_id,
            status=ExecutionStatus.PENDING,
            thread_id=execution_id,
            metadata=metadata,
        )
        return await self._store.create_execution(record)

    def _assert_compatible(self, execution: ExecutionRecord) -> ExecutionRecord:
        if execution.compatibility_id != self.compatibility_id:
            raise TechnicalError(
                ErrorCategory.CORRELATION,
                "Suspended execution belongs to an incompatible package deployment.",
                details={
                    "execution_id": execution.execution_id,
                    "execution_package_version": execution.package_version,
                    "deployed_package_version": self.package_version,
                },
                retryable=False,
                code="PACKAGE_INCOMPATIBLE",
            )
        return execution

    def _validate_input(self, spec: GraphSpec, value: dict[str, Any]) -> dict[str, Any]:
        if spec.input_model is None:
            normalized = value
        else:
            try:
                normalized = spec.input_model.model_validate(value).model_dump(mode="json")
            except PydanticValidationError as exc:
                raise normalize_exception(exc, operation="graph.input") from exc
        self._validate_schema(spec.input_schema_resource, normalized, "input")
        return normalized

    def _validate_output(self, spec: GraphSpec, value: Any) -> dict[str, Any]:
        if spec.output_model is not None:
            try:
                validated = spec.output_model.model_validate(value)
                normalized = validated.model_dump(mode="json")
            except PydanticValidationError as exc:
                raise normalize_exception(exc, operation="graph.output") from exc
        else:
            if not isinstance(value, dict):
                raise validation_error(
                    "Graph output must be a JSON object", output_type=type(value).__name__
                )
            normalized = value
        self._validate_schema(spec.output_schema_resource, normalized, "output")
        return normalized

    def _validate_schema(self, ref, value: Any, direction: str) -> None:
        if ref is None:
            return
        schema = self._services.resources.get_schema(
            ref.capability_id, ref.resource_id, ref.version
        )
        try:
            jsonschema.validate(instance=value, schema=schema)
        except jsonschema.ValidationError as exc:
            raise validation_error(
                f"Graph {direction} does not match its declared JSON Schema",
                direction=direction,
                path=list(exc.absolute_path),
                validator=exc.validator,
            ) from exc

    def _terminal_result(self, execution: ExecutionRecord) -> GraphResult:
        status = {
            ExecutionStatus.COMPLETED: ResultStatus.COMPLETED,
            ExecutionStatus.BUSINESS_ERROR: ResultStatus.BUSINESS_ERROR,
            ExecutionStatus.CANCELLED: ResultStatus.CANCELLED,
            ExecutionStatus.EXPIRED: ResultStatus.TECHNICAL_ERROR,
        }.get(execution.status, ResultStatus.TECHNICAL_ERROR)
        error = None
        if execution.status == ExecutionStatus.BUSINESS_ERROR:
            error = ErrorInfo(
                code=execution.error_code or "BUSINESS_ERROR",
                message="The execution ended with a business outcome.",
                retryable=False,
                category="business",
            )
        elif execution.status in {ExecutionStatus.FAILED, ExecutionStatus.EXPIRED}:
            error = ErrorInfo(
                code=execution.error_code or "EXECUTION_ERROR",
                message="The execution is no longer active.",
                retryable=bool(execution.error_retryable),
                category="execution",
            )
        return GraphResult(
            status=status,
            execution_id=execution.execution_id,
            graph_id=execution.graph_id,
            attempt_id=execution.current_attempt_id,
            output=execution.final_output,
            error=error,
            metadata={"replayed_terminal_state": True},
        )

    def _business_result(
        self, claim: AttemptClaim, error: BusinessError, started: float
    ) -> GraphResult:
        result = GraphResult(
            status=ResultStatus.BUSINESS_ERROR,
            execution_id=claim.execution.execution_id,
            graph_id=claim.execution.graph_id,
            attempt_id=claim.attempt.attempt_id,
            error=error.to_error_info(),
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )
        return result

    def _cancelled_result(self, claim: AttemptClaim, started: float) -> GraphResult:
        return GraphResult(
            status=ResultStatus.CANCELLED,
            execution_id=claim.execution.execution_id,
            graph_id=claim.execution.graph_id,
            attempt_id=claim.attempt.attempt_id,
            error=ErrorInfo(
                code="CANCELLED",
                message="Execution was cancelled.",
                retryable=False,
                category="cancellation",
            ),
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )

    def _technical_result(
        self, claim: AttemptClaim, error: TechnicalError, started: float
    ) -> GraphResult:
        return GraphResult(
            status=ResultStatus.TECHNICAL_ERROR,
            execution_id=claim.execution.execution_id,
            graph_id=claim.execution.graph_id,
            attempt_id=claim.attempt.attempt_id,
            error=error.to_error_info(),
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )

    async def _emit_evaluation(self, result: GraphResult) -> None:
        if self._evaluation is None:
            return
        try:
            await self._evaluation.emit(result)
        except Exception:
            logger.warning("Evaluation emission failed", exc_info=True)
