"""Background reconciliation: inbox dispatch, expiry, stale leases, outbox."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from dw_sdk.evaluation.runner import EvaluationPublisher
from dw_sdk.execution.models import ExecutionStatus, ExecutionStore
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.runtime.concurrency import GracefulStop

from ai_node_service.events.ingress import EventIngress
from ai_node_service.settings import AppSettings

logger = logging.getLogger(__name__)


class RecoveryWorker:
    def __init__(
        self,
        *,
        settings: AppSettings,
        store: ExecutionStore,
        ingress: EventIngress,
        telemetry: Telemetry,
        evaluation_publisher: EvaluationPublisher | None = None,
        checkpointer: Any | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._ingress = ingress
        self._telemetry = telemetry
        self._evaluation_publisher = evaluation_publisher
        self._checkpointer = checkpointer
        self._stop = GracefulStop()

    def request_stop(self) -> None:
        self._stop.request()

    async def run(self) -> None:
        interval = self._settings.runtime.recovery_interval_seconds
        while not self._stop.stopping:
            try:
                events = await self._ingress.process_pending()
                expired = await self._store.expire_due()
                reaped = await self._store.reap_stale()
                reconciled = await self.reconcile_once()
                orphaned = await self.scan_orphan_checkpoints()
                published = (
                    await self._evaluation_publisher.publish_pending()
                    if self._evaluation_publisher
                    else 0
                )
                if events or expired or reaped or reconciled or published:
                    logger.info(
                        "recovery cycle",
                        extra={
                            "events": events,
                            "expired": expired,
                            "reaped": reaped,
                            "reconciled": reconciled,
                            "orphaned_checkpoints": orphaned,
                            "published": published,
                        },
                    )
                    self._telemetry.increment("recovery.cycle")
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Recovery cycle failed", exc_info=True)
            if await self._stop.sleep(interval):
                break

    async def scan_orphan_checkpoints(self) -> int:
        """Detect checkpoint threads that have no ledger record.

        Detection is read-only. Deleting checkpoints remains an explicit
        retention/cleanup operation so an active or manually recovered execution
        is never lost automatically.
        """

        limit = self._settings.runtime.orphan_checkpoint_scan_limit
        if (
            limit <= 0
            or self._checkpointer is None
            or not hasattr(self._checkpointer, "alist")
        ):
            return 0
        seen: set[str] = set()
        orphans = 0
        try:
            async for checkpoint in self._checkpointer.alist(None, limit=limit * 2):
                config = getattr(checkpoint, "config", None) or {}
                thread_id = (config.get("configurable") or {}).get("thread_id")
                if not thread_id or thread_id == "__readiness_probe__":
                    continue
                if thread_id in seen:
                    continue
                seen.add(thread_id)
                if await self._store.get_execution(thread_id) is None:
                    orphans += 1
                    self._telemetry.increment("recovery.orphan_checkpoints")
                    logger.warning(
                        "orphan checkpoint has no execution ledger record",
                        extra={"execution_id": thread_id},
                    )
                if len(seen) >= limit:
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("orphan checkpoint scan failed", exc_info=True)
        return orphans

    async def reconcile_once(self) -> int:
        """Fail waiting executions whose LangGraph checkpoint is missing.

        Checkpoint read errors are treated as transient and do not mutate state.
        Orphan checkpoints without a ledger record are intentionally not deleted.
        """

        if self._checkpointer is None or not hasattr(self._checkpointer, "aget_tuple"):
            return 0
        reconciled = 0
        for status in (ExecutionStatus.WAITING_EXTERNAL, ExecutionStatus.WAITING_HUMAN):
            for execution in await self._store.list_executions(status=status, limit=100):
                try:
                    snapshot = await self._checkpointer.aget_tuple(
                        {"configurable": {"thread_id": execution.execution_id}}
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.warning(
                        "checkpoint reconciliation probe failed",
                        extra={"execution_id": execution.execution_id},
                        exc_info=True,
                    )
                    continue
                if snapshot is None:
                    failed = await self._store.fail_execution(
                        execution.execution_id,
                        error_code="CHECKPOINT_MISSING",
                        error_retryable=True,
                        reason="reconciliation",
                    )
                    if failed:
                        reconciled += 1
                        self._telemetry.increment(
                            "recovery.checkpoint_missing",
                            attributes={"graph.id": execution.graph_id},
                        )
                        logger.error(
                            "waiting execution has no checkpoint; marked failed",
                            extra={"execution_id": execution.execution_id},
                        )
        return reconciled
