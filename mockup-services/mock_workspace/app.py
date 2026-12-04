# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Mock chat web app and email inbox wired to the AI Node Service event ingress."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from mock_workspace.publisher import EventPublisher
from mock_workspace.retry import retry_failed_deliveries
from mock_workspace.store import WorkspaceStore

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"


class OutboundChat(BaseModel):
    thread_id: str | None = None
    correlation_id: str | None = None
    message_id: str | None = None
    employee_id: str = "demo-employee"
    text: str = Field(min_length=1)
    title: str | None = None


class ChatReply(BaseModel):
    text: str = Field(min_length=1)
    sender: str = "Demo Employee"


class OutboundEmail(BaseModel):
    thread_id: str | None = None
    correlation_id: str | None = None
    email_id: str | None = None
    to: list[str] = Field(default_factory=lambda: ["demo@example.test"])
    subject: str = Field(min_length=1)
    body: str = Field(min_length=1)


class EmailReply(BaseModel):
    body: str = Field(min_length=1)
    sender: str = "demo@example.test"


def _event(
    *,
    correlation_id: str,
    event_type: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "event_id": f"event-{uuid4()}",
        "correlation_id": correlation_id,
        "event_type": event_type,
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": payload,
        "source": "mock-workspace",
    }


def create_app(
    *,
    store: WorkspaceStore | None = None,
    publisher: EventPublisher | None = None,
) -> FastAPI:
    store = store or WorkspaceStore(
        state_file=os.environ.get("WORKSPACE_STATE_FILE")
    )
    store.seed()
    publisher = publisher or EventPublisher(
        ai_node_url=os.environ.get("AI_NODE_URL", "http://localhost:8000"),
        secret=os.environ.get("DW_EVENT_SECRET", ""),
        timeout_seconds=float(os.environ.get("WORKSPACE_EVENT_TIMEOUT_SECONDS", "15")),
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        retry_interval = float(os.environ.get("WORKSPACE_RETRY_INTERVAL_SECONDS", "0"))
        max_attempts = int(os.environ.get("WORKSPACE_RETRY_MAX_ATTEMPTS", "5"))
        retry_task: asyncio.Task | None = None
        if retry_interval > 0:
            async def _retry_loop() -> None:
                while True:
                    await asyncio.sleep(retry_interval)
                    try:
                        await retry_failed_deliveries(
                            store,
                            publisher,
                            max_attempts=max_attempts,
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.warning("delivery retry cycle failed", exc_info=True)

            retry_task = asyncio.create_task(_retry_loop())
        try:
            yield
        finally:
            if retry_task is not None:
                retry_task.cancel()
                await asyncio.gather(retry_task, return_exceptions=True)
            await publisher.close()

    app = FastAPI(
        title="DW Mock Workspace",
        description="Mock chat web app + email inbox that publishes signed events.",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.store = store
    app.state.publisher = publisher

    @app.middleware("http")
    async def _auth(request, call_next):
        expected = os.environ.get("WORKSPACE_API_TOKEN", "")
        if not expected or request.url.path in {"/", "/healthz"}:
            return await call_next(request)
        supplied = request.headers.get("x-api-token")
        authorization = request.headers.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            supplied = supplied or authorization[7:]
        if supplied != expected:
            return JSONResponse(
                status_code=401, content={"detail": "invalid_workspace_token"}
            )
        return await call_next(request)

    @app.get("/healthz")
    async def healthz():
        return {
            "status": "ok",
            "chat_threads": len(store.chat_threads),
            "email_threads": len(store.email_threads),
            "ai_node_url": publisher._base_url,  # mock-only introspection
        }

    @app.get("/")
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    # ---- chat ----------------------------------------------------------

    @app.get("/api/chat/threads")
    async def list_chat_threads():
        return {"threads": await store.list_chat_threads()}

    @app.get("/api/chat/threads/{thread_id}")
    async def get_chat_thread(thread_id: str):
        thread = await store.get_chat_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="chat_thread_not_found")
        return thread

    @app.post("/api/chat/messages")
    async def create_chat_message(request: OutboundChat):
        thread, created = await store.upsert_chat_outbound(
            thread_id=request.thread_id,
            correlation_id=request.correlation_id,
            message_id=request.message_id,
            participant=request.employee_id,
            text=request.text,
            title=request.title,
        )
        return {"thread": thread, "created": created}

    @app.post("/api/chat/threads/{thread_id}/reply")
    async def reply_chat(thread_id: str, request: ChatReply):
        try:
            thread, message = await store.add_chat_inbound(
                thread_id, text=request.text, sender=request.sender
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="chat_thread_not_found") from exc
        event = _event(
            correlation_id=str(thread.get("correlation_id") or thread_id),
            event_type="teams.message.received",
            payload={
                "text": request.text,
                "sender_id": request.sender,
                "message_id": message["message_id"],
                "thread_id": thread_id,
            },
        )
        delivery = await publisher.publish(event)
        await store.add_delivery(delivery)
        return {"thread": thread, "message": message, "delivery": delivery}

    # ---- email ---------------------------------------------------------

    @app.get("/api/email/threads")
    async def list_email_threads():
        return {"threads": await store.list_email_threads()}

    @app.get("/api/email/threads/{thread_id}")
    async def get_email_thread(thread_id: str):
        thread = await store.get_email_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="email_thread_not_found")
        return thread

    @app.post("/api/email/messages")
    async def create_email_message(request: OutboundEmail):
        thread, created = await store.upsert_email_outbound(
            thread_id=request.thread_id,
            correlation_id=request.correlation_id,
            email_id=request.email_id,
            recipients=request.to,
            subject=request.subject,
            body=request.body,
        )
        return {"thread": thread, "created": created}

    @app.post("/api/email/threads/{thread_id}/reply")
    async def reply_email(thread_id: str, request: EmailReply):
        try:
            thread, message = await store.add_email_inbound(
                thread_id, body=request.body, sender=request.sender
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="email_thread_not_found") from exc
        event = _event(
            correlation_id=str(thread.get("correlation_id") or thread_id),
            event_type="email.reply.received",
            payload={
                "body": request.body,
                "text": request.body,
                "sender": request.sender,
                "subject": thread["subject"],
                "message_id": message["message_id"],
                "thread_id": thread_id,
            },
        )
        delivery = await publisher.publish(event)
        await store.add_delivery(delivery)
        return {"thread": thread, "message": message, "delivery": delivery}

    # ---- event deliveries ---------------------------------------------

    @app.get("/api/deliveries")
    async def list_deliveries(limit: int = 20):
        return {"deliveries": await store.list_deliveries(limit=max(1, min(limit, 100)))}

    @app.post("/api/deliveries/{delivery_id}/retry")
    async def retry_delivery(delivery_id: str):
        delivery = await store.get_delivery(delivery_id)
        if delivery is None:
            raise HTTPException(status_code=404, detail="delivery_not_found")
        # Reuse the same event_id so the service deduplicates a partially accepted
        # event instead of executing the resume twice.
        retried = await publisher.publish(delivery["request"])
        updated = await store.update_delivery(
            delivery_id,
            status=retried["status"],
            http_status=retried["http_status"],
            error=retried["error"],
            response=retried["response"],
        )
        return updated

    return app


app = create_app()

__all__ = ["app", "create_app"]
