# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Signed event delivery from the mock workspace to the AI Node Service."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx


def sign_body(secret: str, body: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class EventPublisher:
    def __init__(
        self,
        *,
        ai_node_url: str = "http://localhost:8000",
        secret: str = "",
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = ai_node_url.rstrip("/")
        self._secret = secret
        self._client = httpx.AsyncClient(
            base_url=self._base_url, timeout=timeout_seconds, transport=transport
        )

    async def publish(self, event: dict[str, Any]) -> dict[str, Any]:
        delivery_id = f"delivery-{uuid4()}"
        body = json.dumps(event, separators=(",", ":")).encode("utf-8")
        headers = {"content-type": "application/json", "accept": "application/json"}
        if self._secret:
            headers["x-dw-signature"] = sign_body(self._secret, body)
        created_at = datetime.now(UTC).isoformat()
        delivery: dict[str, Any] = {
            "delivery_id": delivery_id,
            "event_id": event.get("event_id"),
            "channel": "email" if str(event.get("event_type", "")).startswith("email.") else "chat",
            "correlation_id": event.get("correlation_id"),
            "event_type": event.get("event_type"),
            "status": "failed",
            "attempts": 0,
            "http_status": None,
            "error": None,
            "response": None,
            "request": event,
            "created_at": created_at,
            "updated_at": created_at,
        }
        try:
            response = await self._client.post("/v1/events", content=body, headers=headers)
            delivery["http_status"] = response.status_code
            delivery["response"] = _safe_response(response)
            if 200 <= response.status_code < 300:
                delivery["status"] = "delivered"
            else:
                delivery["error"] = f"HTTP {response.status_code}"
        except Exception as exc:
            delivery["error"] = f"{type(exc).__name__}: {exc}"[:500]
        return delivery

    async def close(self) -> None:
        await self._client.aclose()


def _safe_response(response: httpx.Response) -> dict[str, Any] | None:
    try:
        data = response.json()
    except Exception:
        return {"text": response.text[:500]}
    if not isinstance(data, dict):
        return {"data": data}
    # Keep the mock UI useful without rendering arbitrary huge responses.
    return {
        key: data[key]
        for key in ("outcome", "event_id", "execution_id", "reason")
        if key in data
    }
