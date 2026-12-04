# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""API authentication, authorization, body limits, and in-process rate limiting."""

from __future__ import annotations

import asyncio
import hmac
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from ai_node_service.settings import APISettings


class APIAuthenticator:
    def __init__(self, settings: APISettings) -> None:
        self.settings = settings

    def check(self, request: Request, scope: str) -> None:
        if self.settings.auth_mode == "none":
            return
        token = request.headers.get(self.settings.token_header)
        expected = self.settings.token.get_secret_value() if self.settings.token else ""
        if not token or not hmac.compare_digest(token, expected):
            raise HTTPException(status_code=401, detail="invalid_api_token")
        if scope not in self.settings.scopes:
            raise HTTPException(status_code=403, detail=f"missing_scope:{scope}")


class RateLimiter:
    """Single-process limiter; use a gateway/distributed limiter for replicas."""

    def __init__(self, settings: APISettings) -> None:
        self._settings = settings
        self._lock = asyncio.Lock()
        self._events: dict[str, deque[float]] = defaultdict(deque)

    async def allow(self, key: str) -> bool:
        if self._settings.rate_limit_per_minute <= 0:
            return True
        now = time.monotonic()
        window = self._settings.rate_limit_window_seconds
        limit = self._settings.rate_limit_per_minute
        async with self._lock:
            events = self._events[key]
            while events and now - events[0] > window:
                events.popleft()
            if len(events) >= limit:
                return False
            events.append(now)
            return True

    def key_for(self, request: Request) -> str:
        token = request.headers.get(self._settings.token_header)
        if token:
            return f"token:{token[:16]}"
        return f"ip:{request.client.host if request.client else 'unknown'}"
