# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Bounded, graceful Flowable External Worker loop and outcome mapping."""

from __future__ import annotations

import asyncio
import logging
import time

from dw_sdk.config.schemas import FlowableSettings
from dw_sdk.contracts.envelopes import GraphResult, ResultStatus
from dw_sdk.errors.base import BusinessError, TechnicalError, normalize_exception
from dw_sdk.integrations.flowable.client import FlowableClient, FlowableTask
from dw_sdk.integrations.flowable.mapper import parse_flowable_task
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.runtime.concurrency import GracefulStop

logger = logging.getLogger(__name__)


class FlowableWorker:
    def __init__(
        self,
        client: FlowableClient,
        handler,
        settings: FlowableSettings,
        *,
        telemetry: Telemetry | None = None,
        concurrency: int | None = None,
    ) -> None:
        self._client = client
        self._handler = handler
        self._settings = settings
        self._telemetry = telemetry or Telemetry(enabled=False)
        self._semaphore = asyncio.Semaphore(concurrency or settings.max_tasks)
        self._active: dict[asyncio.Task, FlowableTask] = {}
        self._stop = GracefulStop()

    def request_stop(self) -> None:
        self._stop.request()

    async def run(self) -> None:
        """Acquire and process tasks until stop; drain active tasks gracefully."""

        while not self._stop.stopping:
            try:
                tasks = await self._client.fetch_and_lock()
            except asyncio.CancelledError:
                break
            except Exception:
                logger.warning("Flowable fetch failed", exc_info=True)
                if await self._stop.sleep(self._settings.poll_interval_seconds):
                    break
                continue
            if not tasks:
                if await self._stop.sleep(self._settings.poll_interval_seconds):
                    break
                continue
            for task in tasks:
                worker_task = asyncio.create_task(self._bounded_process(task))
                self._active[worker_task] = task
                worker_task.add_done_callback(
                    lambda finished: self._active.pop(finished, None)
                )
        await self._drain()

    async def _drain(self) -> None:
        if not self._active:
            return
        try:
            await asyncio.wait_for(
                asyncio.gather(*self._active, return_exceptions=True),
                timeout=max(1.0, self._settings.lock_seconds / 2),
            )
        except TimeoutError:
            logger.warning("Flowable drain timeout; unlocking active task attempts")
            active = list(self._active.items())
            for task, flowable_task in active:
                task.cancel()
                await self._safe_unlock(flowable_task.id)
            await asyncio.gather(*(task for task, _ in active), return_exceptions=True)

    async def _bounded_process(self, task: FlowableTask) -> None:
        async with self._semaphore:
            await self.process_task(task)

    async def process_task(self, task: FlowableTask) -> None:
        try:
            invocation = parse_flowable_task(task)
        except Exception as exc:
            error = normalize_exception(exc, operation="flowable.map")
            await self._safe_failure(task.id, error)
            return

        started = time.perf_counter()
        lock_lost = asyncio.Event()
        renewal = asyncio.create_task(self._renew_lock(task.id, lock_lost))
        try:
            with self._telemetry.span(
                "flowable.task",
                {
                    "flowable.task_id": task.id,
                    "flowable.topic": task.topic_name,
                    "graph.id": invocation.graph_id,
                    "execution.id": invocation.execution_id,
                },
            ):
                result = await self._handler(invocation)
            if lock_lost.is_set():
                logger.warning("Flowable lock lost; not completing task %s", task.id)
                return
            await self._map_result(task.id, result)
        except asyncio.CancelledError:
            await self._safe_unlock(task.id)
            raise
        except BusinessError as exc:
            if not lock_lost.is_set():
                await self._client.bpmn_error(
                    task.id,
                    error_code=exc.bpmn_error_code or exc.code,
                    error_message=exc.message,
                    variables={
                        "status": ResultStatus.BUSINESS_ERROR.value,
                        "execution_id": invocation.execution_id,
                        "error_code": exc.code,
                    },
                )
        except Exception as exc:
            error = normalize_exception(exc, operation="flowable.process")
            if not lock_lost.is_set():
                await self._safe_failure(task.id, error, execution_id=invocation.execution_id)
        finally:
            renewal.cancel()
            await asyncio.gather(renewal, return_exceptions=True)
            self._telemetry.record_histogram(
                "flowable.task.duration",
                (time.perf_counter() - started) * 1000.0,
                {"graph.id": invocation.graph_id},
            )

    async def _renew_lock(self, task_id: str, lock_lost: asyncio.Event) -> None:
        if not getattr(self._client, "supports_lock_renewal", True):
            return
        interval = max(1.0, self._settings.lock_seconds / 2)
        while True:
            await asyncio.sleep(interval)
            try:
                await self._client.extend_lock(task_id)
                self._telemetry.increment("flowable.lock.renewed")
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Flowable lock renewal failed for task %s", task_id)
                self._telemetry.increment("flowable.lock.failures")
                lock_lost.set()
                return

    async def _safe_unlock(self, task_id: str) -> None:
        unlock = getattr(self._client, "unlock", None)
        if unlock is None:
            return
        try:
            await unlock(task_id)
            self._telemetry.increment("flowable.lock.unlocked")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Flowable unlock failed for task %s", task_id, exc_info=True)

    async def _safe_failure(
        self, task_id: str, error: TechnicalError, *, execution_id: str | None = None
    ) -> None:
        try:
            await self._client.failure(
                task_id,
                error_message=error.message,
                error_details=None,
                retries=self._settings.retry_count if error.retryable else 0,
                retry_timeout_ms=self._settings.retry_timeout_ms,
                variables={
                    "status": ResultStatus.TECHNICAL_ERROR.value,
                    "execution_id": execution_id,
                    "error_code": error.code,
                },
            )
        except Exception:
            logger.warning("Flowable failure report failed for task %s", task_id, exc_info=True)

    async def _map_result(self, task_id: str, result: GraphResult) -> None:
        base = {
            "execution_id": result.execution_id,
            "attempt_id": result.attempt_id,
            "ai_status": result.status.value,
        }
        if result.status == ResultStatus.COMPLETED:
            await self._client.complete(
                task_id,
                {
                    **base,
                    "output": result.output or {},
                    "artifacts": [item.model_dump(mode="json") for item in result.artifacts],
                },
            )
            return
        if result.status == ResultStatus.SUSPENDED:
            suspension = result.suspensions[0] if result.suspensions else None
            variables = {
                **base,
                "suspension": result.suspensions[0].model_dump(mode="json") if suspension else None,
            }
            if suspension is not None:
                variables["correlation_id"] = suspension.correlation_id
            await self._client.complete(task_id, variables)
            return
        if result.status == ResultStatus.BUSINESS_ERROR and result.error is not None:
            await self._client.bpmn_error(
                task_id,
                error_code=result.error.bpmn_error_code or result.error.code,
                error_message=result.error.message,
                variables={**base, "error_code": result.error.code},
            )
            return
        if result.status == ResultStatus.CANCELLED:
            await self._client.complete(task_id, {**base, "output": {}})
            return

        error = result.error
        await self._client.failure(
            task_id,
            error_message=error.message if error else "Execution failed",
            error_details=None,
            retries=self._settings.retry_count
            if (error is None or error.retryable)
            else 0,
            retry_timeout_ms=self._settings.retry_timeout_ms,
            variables={**base, "error_code": error.code if error else "INTERNAL_ERROR"},
        )
