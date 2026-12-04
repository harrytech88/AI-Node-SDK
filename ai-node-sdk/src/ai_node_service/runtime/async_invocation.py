# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Durable async invocation worker.

The API enqueues validated invocations in the execution store. This worker
claims queue entries atomically (SKIP LOCKED on PostgreSQL), runs the Graph, and
records completion. A crashed worker's lease expires and another replica can
safely retry; Graph execution itself is fenced by the normal attempt claim.
"""

from __future__ import annotations

import asyncio
import logging

from dw_sdk.contracts.envelopes import ArtifactRef, GraphInvocation, new_id
from dw_sdk.errors.base import TechnicalError, normalize_exception
from dw_sdk.execution.models import (
    ExecutionStatus,
    ExecutionStore,
    PendingInvocationRecord,
    PendingInvocationStatus,
)
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.runtime.concurrency import GracefulStop

from ai_node_service.runtime.engine import ExecutionEngine
from ai_node_service.settings import AppSettings

logger = logging.getLogger(__name__)


class AsyncInvocationWorker:
    def __init__(
        self,
        *,
        settings: AppSettings,
        store: ExecutionStore,
        engine: ExecutionEngine,
        telemetry: Telemetry,
        worker_id: str | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._engine = engine
        self._telemetry = telemetry
        self._worker_id = worker_id or f"async-{new_id('worker')}"
        self._stop = GracefulStop()

    def request_stop(self) -> None:
        self._stop.request()

    async def run(self) -> None:
        while not self._stop.stopping:
            try:
                await self.process_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Async invocation cycle failed", exc_info=True)
            if await self._stop.sleep(
                self._settings.runtime.async_invocation_poll_seconds
            ):
                break

    async def process_once(self, *, limit: int = 20) -> int:
        if not self._settings.runtime.async_invocation_enabled:
            return 0
        records = await self._store.claim_pending_invocations(
            worker_id=self._worker_id,
            lease_seconds=self._settings.runtime.async_invocation_lease_seconds,
            limit=limit,
        )
        for record in records:
            await self._process(record)
        return len(records)

    async def _process(self, record: PendingInvocationRecord) -> None:
        execution_id = record.execution_id
        try:
            current = await self._store.get_execution(execution_id)
            if current is not None and (current.terminal or current.waiting):
                await self._store.finish_pending_invocation(
                    execution_id, status=PendingInvocationStatus.DONE
                )
                return
            invocation = GraphInvocation(
                graph_id=record.graph_id,
                execution_id=execution_id,
                input=record.input,
                artifacts=[
                    ArtifactRef.model_validate(item) for item in record.artifacts
                ],
                metadata=record.metadata,
            )
            result = await self._engine.invoke(invocation, trigger="async")
            await self._enqueue_webhook(record, result)
            await self._store.finish_pending_invocation(
                execution_id, status=PendingInvocationStatus.DONE
            )
            self._telemetry.increment(
                "async_invocation.completed", attributes={"graph.id": record.graph_id}
            )
        except asyncio.CancelledError:
            raise
        except TechnicalError as exc:
            await self._handle_error(record, exc)
        except Exception as exc:
            await self._handle_error(
                record, normalize_exception(exc, operation="async_invocation")
            )

    async def _enqueue_webhook(self, record: PendingInvocationRecord, result) -> None:
        webhook_url = record.metadata.get("webhook_url")
        if not webhook_url:
            return
        await self._store.append_outbox(
            "async_webhook",
            {
                "execution_id": record.execution_id,
                "graph_id": record.graph_id,
                "webhook_url": webhook_url,
                "event_type": "async.invocation.finished",
                "result": result.model_dump(mode="json"),
            },
        )
        self._telemetry.increment(
            "async_invocation.webhook_queued",
            attributes={"graph.id": record.graph_id},
        )

    async def _handle_error(
        self, record: PendingInvocationRecord, error: TechnicalError
    ) -> None:
        execution_id = record.execution_id
        current = await self._store.get_execution(execution_id)
        if current is not None and (current.terminal or current.waiting):
            await self._store.finish_pending_invocation(
                execution_id, status=PendingInvocationStatus.DONE
            )
            return
        if (
            error.code == "CONCURRENCY_ERROR"
            and current is not None
            and current.status == ExecutionStatus.RUNNING
        ):
            await self._retry(record, error)
            return
        max_attempts = self._settings.runtime.async_invocation_max_attempts
        if not error.retryable or record.attempts >= max_attempts:
            await self._store.finish_pending_invocation(
                execution_id,
                status=PendingInvocationStatus.FAILED,
                error=error.code,
            )
            if current is not None and not current.terminal:
                await self._store.fail_execution(
                    execution_id,
                    error_code=error.code,
                    error_retryable=False,
                    reason=error.message,
                )
            self._telemetry.increment(
                "async_invocation.failed",
                attributes={"graph.id": record.graph_id, "error.code": error.code},
            )
            logger.warning(
                "Async invocation failed permanently",
                extra={"execution_id": execution_id, "error_code": error.code},
            )
            return
        await self._retry(record, error)

    async def _retry(
        self, record: PendingInvocationRecord, error: TechnicalError
    ) -> None:
        runtime = self._settings.runtime
        delay = min(
            runtime.async_invocation_retry_backoff_max_seconds,
            runtime.async_invocation_retry_backoff_seconds
            * (2 ** max(0, record.attempts - 1)),
        )
        await self._store.finish_pending_invocation(
            record.execution_id,
            status=PendingInvocationStatus.PENDING,
            error=error.code,
            retry_after_seconds=delay,
        )
        self._telemetry.increment(
            "async_invocation.retried",
            attributes={"graph.id": record.graph_id, "error.code": error.code},
        )
