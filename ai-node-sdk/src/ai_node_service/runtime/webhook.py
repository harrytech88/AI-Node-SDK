# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Durable async-invocation webhook delivery."""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import urlparse

import httpx
from dw_sdk.execution.models import ExecutionStore, OutboxRecord, OutboxStatus
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.runtime.concurrency import GracefulStop

from ai_node_service.settings import AppSettings

logger = logging.getLogger(__name__)

TOPIC = "async_webhook"


class AsyncWebhookPublisher:
    def __init__(
        self,
        *,
        settings: AppSettings,
        store: ExecutionStore,
        telemetry: Telemetry,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._telemetry = telemetry
        self._client = httpx.AsyncClient(
            timeout=settings.runtime.async_webhook_timeout_seconds,
            transport=transport,
        )
        self._stop = GracefulStop()

    def request_stop(self) -> None:
        self._stop.request()

    async def run(self) -> None:
        while not self._stop.stopping:
            try:
                await self.publish_pending()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Webhook delivery cycle failed", exc_info=True)
            if await self._stop.sleep(self._settings.runtime.async_webhook_poll_seconds):
                break

    async def publish_pending(self, *, limit: int = 50) -> int:
        if not self._settings.runtime.async_webhook_enabled:
            return 0
        published = 0
        for record in await self._store.pending_outbox(limit=limit, topic=TOPIC):
            if await self._publish(record):
                published += 1
        return published

    async def _publish(self, record: OutboxRecord) -> bool:
        url = str(record.payload.get("webhook_url") or "")
        if not self._allowed(url):
            await self._store.mark_outbox(
                record.id, OutboxStatus.FAILED, error="WEBHOOK_NOT_ALLOWED"
            )
            return False
        try:
            response = await self._client.post(
                url,
                json=record.payload,
                headers={
                    "x-dw-idempotency-key": str(
                        record.payload.get("execution_id") or record.id
                    )
                },
            )
            response.raise_for_status()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._store.mark_outbox(
                record.id, OutboxStatus.FAILED, error=type(exc).__name__
            )
            self._telemetry.increment(
                "async_webhook.failed", attributes={"error.type": type(exc).__name__}
            )
            return False
        await self._store.mark_outbox(record.id, OutboxStatus.PUBLISHED)
        self._telemetry.increment("async_webhook.published")
        return True

    def _allowed(self, url: str) -> bool:
        parsed = urlparse(url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username
            or parsed.password
        ):
            return False
        return any(
            url.startswith(prefix)
            for prefix in self._settings.runtime.async_webhook_allowlist
        )

    async def close(self) -> None:
        await self._client.aclose()
