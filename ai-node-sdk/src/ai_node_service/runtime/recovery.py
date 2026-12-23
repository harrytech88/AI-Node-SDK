# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Background reconciliation: inbox dispatch, expiry, stale leases, outbox."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime
from typing import Any

from dw_sdk.evaluation.runner import EvaluationPublisher
from dw_sdk.execution.models import ExecutionStatus, ExecutionStore
from dw_sdk.memory.store import MemoryStore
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
        memory_store: MemoryStore | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._ingress = ingress
        self._telemetry = telemetry
        self._evaluation_publisher = evaluation_publisher
        self._checkpointer = checkpointer
        self._memory_store = memory_store
        self.last_orphan_count = 0
        self.last_orphan_deleted = 0
        self._last_retention_cleanup = 0.0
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
                deleted = await self.cleanup_orphan_checkpoints()
                orphaned = self.last_orphan_count
                pruned = await self.retention_once()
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
                            "orphaned_checkpoints_deleted": deleted,
                            "pruned": pruned,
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

    async def _orphan_threads(self) -> list[tuple[str, datetime]]:
        limit = self._settings.runtime.orphan_checkpoint_scan_limit
        if (
            limit <= 0
            or self._checkpointer is None
            or not hasattr(self._checkpointer, "alist")
        ):
            return []
        latest: dict[str, datetime] = {}
        known: set[str] = set()
        seen_threads: set[str] = set()
        try:
            async for checkpoint in self._checkpointer.alist(None, limit=limit * 3):
                config = getattr(checkpoint, "config", None) or {}
                thread_id = (config.get("configurable") or {}).get("thread_id")
                if not thread_id or thread_id == "__readiness_probe__":
                    continue
                if thread_id in known:
                    continue
                if await self._store.get_execution(thread_id) is not None:
                    known.add(thread_id)
                    latest.pop(thread_id, None)  # known active/terminal; never orphan
                    continue
                payload = getattr(checkpoint, "checkpoint", None) or {}
                raw_ts = payload.get("ts") if isinstance(payload, dict) else None
                timestamp = None
                if isinstance(raw_ts, str):
                    try:
                        timestamp = datetime.fromisoformat(
                            raw_ts.replace("Z", "+00:00")
                        )
                    except ValueError:
                        timestamp = None
                elif isinstance(raw_ts, datetime):
                    timestamp = raw_ts
                if timestamp is not None:
                    previous = latest.get(thread_id)
                    if previous is None or timestamp > previous:
                        latest[thread_id] = timestamp
                seen_threads.add(thread_id)
                if len(seen_threads) >= limit:
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("orphan checkpoint scan failed", exc_info=True)
        return list(latest.items())

    async def retention_once(self) -> dict[str, int]:
        interval = self._settings.runtime.retention_cleanup_interval_seconds
        now = time.monotonic()
        if self._last_retention_cleanup and now - self._last_retention_cleanup < interval:
            return {}
        self._last_retention_cleanup = now
        pruned = await self._store.prune_retention(
            event_retention_days=self._settings.events.retention_days,
            outbox_retention_days=self._settings.evaluation.retention_days,
            execution_retention_days=self._settings.runtime.execution_retention_days,
            trace_retention_days=self._settings.debug.retention_days,
        )
        if self._settings.memory.enabled and self._memory_store is not None:
            pruned["memory_entries"] = await self._memory_store.prune(
                retention_days=self._settings.memory.retention_days
            )
        if any(pruned.values()):
            self._telemetry.increment("recovery.retention_pruned")
            logger.info("retention cleanup", extra=pruned)
        return pruned

    async def scan_orphan_checkpoints(self) -> int:
        """Detect checkpoint threads that have no ledger record (read-only)."""

        orphans = await self._orphan_threads()
        for thread_id, _ in orphans:
            self._telemetry.increment("recovery.orphan_checkpoints")
            logger.warning(
                "orphan checkpoint has no execution ledger record",
                extra={"execution_id": thread_id},
            )
        self.last_orphan_count = len(orphans)
        self.last_orphan_deleted = 0
        return len(orphans)

    async def cleanup_orphan_checkpoints(self) -> int:
        """Delete old orphan checkpoints when cleanup is explicitly enabled.

        Safety rules:
        - cleanup is disabled by default;
        - only checkpoints older than the configured retention are removed;
        - the ledger is checked again immediately before deletion;
        - a checkpoint with any execution record is never deleted here.
        """

        orphans = await self._orphan_threads()
        self.last_orphan_count = len(orphans)
        deleted = 0
        if not self._settings.runtime.orphan_checkpoint_cleanup_enabled:
            for thread_id, _ in orphans:
                self._telemetry.increment("recovery.orphan_checkpoints")
                logger.warning(
                    "orphan checkpoint detected; cleanup disabled",
                    extra={"execution_id": thread_id},
                )
            self.last_orphan_deleted = 0
            return 0
        delete_thread = getattr(self._checkpointer, "adelete_thread", None)
        retention = self._settings.runtime.orphan_checkpoint_retention_seconds
        now = datetime.now(UTC)
        for thread_id, timestamp in orphans:
            self._telemetry.increment("recovery.orphan_checkpoints")
            age = (now - timestamp).total_seconds()
            if age < retention:
                logger.info(
                    "orphan checkpoint retained until retention window",
                    extra={"execution_id": thread_id, "age_seconds": age},
                )
                continue
            # Re-check after scanning to avoid deleting a checkpoint whose
            # execution record was created concurrently.
            if await self._store.get_execution(thread_id) is not None:
                continue
            if delete_thread is None:
                logger.warning(
                    "checkpointer has no delete capability; orphan retained",
                    extra={"execution_id": thread_id},
                )
                continue
            try:
                result = delete_thread(thread_id)
                if hasattr(result, "__await__"):
                    await result
                deleted += 1
                self._telemetry.increment("recovery.orphan_checkpoints_deleted")
                logger.warning(
                    "deleted orphan checkpoint",
                    extra={"execution_id": thread_id, "age_seconds": age},
                )
            except Exception:
                logger.warning(
                    "orphan checkpoint deletion failed",
                    extra={"execution_id": thread_id},
                    exc_info=True,
                )
        self.last_orphan_deleted = deleted
        return deleted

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
