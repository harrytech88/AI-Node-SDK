"""Background reconciliation: inbox dispatch, expiry, stale leases, outbox."""

from __future__ import annotations

import asyncio
import logging

from dw_sdk.evaluation.runner import EvaluationPublisher
from dw_sdk.execution.models import ExecutionStore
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
    ) -> None:
        self._settings = settings
        self._store = store
        self._ingress = ingress
        self._telemetry = telemetry
        self._evaluation_publisher = evaluation_publisher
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
                published = (
                    await self._evaluation_publisher.publish_pending()
                    if self._evaluation_publisher
                    else 0
                )
                if events or expired or reaped or published:
                    logger.info(
                        "recovery cycle",
                        extra={
                            "events": events,
                            "expired": expired,
                            "reaped": reaped,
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
