# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Automatic retry of failed signed event deliveries."""

from __future__ import annotations

from mock_workspace.publisher import EventPublisher
from mock_workspace.store import WorkspaceStore


async def retry_failed_deliveries(
    store: WorkspaceStore,
    publisher: EventPublisher,
    *,
    limit: int = 20,
    max_attempts: int = 5,
) -> int:
    retried = 0
    for delivery in await store.failed_deliveries(
        limit=limit, max_attempts=max_attempts
    ):
        result = await publisher.publish(delivery["request"])
        await store.update_delivery(
            delivery["delivery_id"],
            status=result["status"],
            http_status=result["http_status"],
            error=result["error"],
            response=result["response"],
            attempts=int(delivery.get("attempts", 0)) + 1,
        )
        retried += 1
    return retried
