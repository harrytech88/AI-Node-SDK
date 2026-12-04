# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Tests for the mock chat web app + email inbox service."""

from __future__ import annotations

import json
import re

import httpx
from mock_workspace.app import create_app
from mock_workspace.publisher import EventPublisher, sign_body
from mock_workspace.retry import retry_failed_deliveries
from mock_workspace.store import WorkspaceStore


def make_client(handler, *, secret: str = "test-secret"):
    store = WorkspaceStore()
    store.seed()
    publisher = EventPublisher(
        ai_node_url="http://ai-node-service",
        secret=secret,
        transport=httpx.MockTransport(handler),
    )
    app = create_app(store=store, publisher=publisher)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://workspace"
    ), publisher


async def test_chat_outbound_is_idempotent_and_reply_publishes_signed_event():
    calls: list[tuple[httpx.Request, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append((request, body))
        return httpx.Response(
            200,
            json={"outcome": "dispatched", "event_id": body["event_id"], "execution_id": "exec-1"},
        )

    client, publisher = make_client(handler)
    try:
        threads = (await client.get("/api/chat/threads")).json()["threads"]
        assert threads[0]["thread_id"] == "thread-demo"

        outbound = {
            "thread_id": "thread-1",
            "message_id": "msg-1",
            "employee_id": "emp-1",
            "text": "Please confirm your availability",
            "title": "Chat with emp-1",
        }
        first = await client.post("/api/chat/messages", json=outbound)
        second = await client.post("/api/chat/messages", json=outbound)
        assert first.status_code == 200
        assert first.json()["created"] is True
        assert second.json()["created"] is False
        assert len(second.json()["thread"]["messages"]) == 1

        reply = await client.post(
            "/api/chat/threads/thread-1/reply", json={"text": "Confirmed", "sender": "emp-1"}
        )
        assert reply.status_code == 200, reply.text
        delivery = reply.json()["delivery"]
        assert delivery["status"] == "delivered"
        assert delivery["event_type"] == "teams.message.received"
        assert delivery["correlation_id"] == "thread-1"

        request, event = calls[0]
        assert event["event_type"] == "teams.message.received"
        assert event["payload"]["text"] == "Confirmed"
        assert request.headers["x-dw-signature"] == sign_body("test-secret", request.content)
    finally:
        await client.aclose()
        await publisher.close()


async def test_failed_event_can_be_retried_with_same_event_id():
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return httpx.Response(503, json={"detail": "temporarily unavailable"})
        return httpx.Response(200, json={"outcome": "dispatched", "event_id": body["event_id"]})

    client, publisher = make_client(handler)
    try:
        reply = await client.post(
            "/api/chat/threads/thread-demo/reply", json={"text": "Hello"}
        )
        delivery = reply.json()["delivery"]
        assert delivery["status"] == "failed"
        assert delivery["error"] == "HTTP 503"

        deliveries = (await client.get("/api/deliveries")).json()["deliveries"]
        assert deliveries[0]["delivery_id"] == delivery["delivery_id"]

        retried = await client.post(f"/api/deliveries/{delivery['delivery_id']}/retry")
        assert retried.status_code == 200
        assert retried.json()["status"] == "delivered"
        assert calls[0]["event_id"] == calls[1]["event_id"]
    finally:
        await client.aclose()
        await publisher.close()


async def test_email_reply_publishes_email_event():
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        return httpx.Response(200, json={"outcome": "dispatched", "event_id": body["event_id"]})

    client, publisher = make_client(handler)
    try:
        outbound = await client.post(
            "/api/email/messages",
            json={
                "thread_id": "email-thread-1",
                "email_id": "email-1",
                "to": ["demo@example.test"],
                "subject": "Please reply",
                "body": "Hello from the Digital Worker",
            },
        )
        assert outbound.status_code == 200
        reply = await client.post(
            "/api/email/threads/email-thread-1/reply",
            json={"body": "Reply from the mailbox", "sender": "demo@example.test"},
        )
        assert reply.status_code == 200, reply.text
        delivery = reply.json()["delivery"]
        assert delivery["status"] == "delivered"
        assert calls[0]["event_type"] == "email.reply.received"
        assert calls[0]["payload"]["body"] == "Reply from the mailbox"
        assert reply.json()["thread"]["messages"][-1]["direction"] == "inbound"
    finally:
        await client.aclose()
        await publisher.close()


async def test_ui_and_health_are_served():
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - unused
        return httpx.Response(200, json={})

    client, publisher = make_client(handler)
    try:
        health = await client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["chat_threads"] >= 1
        page = await client.get("/")
        assert page.status_code == 200
        assert "DW Mock Workspace" in page.text
        assert "email inbox" in page.text
        assert re.search(r"data-channel=\"chat\"", page.text)
    finally:
        await client.aclose()
        await publisher.close()


async def test_outbound_scoped_correlation_is_used_for_reply_events():
    calls: list[tuple[httpx.Request, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append((request, body))
        return httpx.Response(200, json={"outcome": "dispatched"})

    client, publisher = make_client(handler)
    try:
        outbound = {
            "thread_id": "thread-scoped",
            "correlation_id": "exec-123:thread-scoped",
            "message_id": "msg-scoped",
            "employee_id": "emp-1",
            "text": "Scoped message",
        }
        assert (await client.post("/api/chat/messages", json=outbound)).status_code == 200
        reply = await client.post(
            "/api/chat/threads/thread-scoped/reply",
            json={"text": "Scoped reply", "sender": "emp-1"},
        )
        assert reply.status_code == 200
        assert reply.json()["delivery"]["correlation_id"] == "exec-123:thread-scoped"
        assert calls[0][1]["correlation_id"] == "exec-123:thread-scoped"
    finally:
        await client.aclose()
        await publisher.close()


async def test_workspace_store_file_durability(tmp_path):
    state_file = tmp_path / "workspace.json"
    store = WorkspaceStore(state_file=state_file)
    store.seed()
    await store.upsert_chat_outbound(
        thread_id="thread-persist",
        correlation_id="exec-persist:thread-persist",
        message_id="msg-persist",
        participant="emp-persist",
        text="Persist me",
    )
    reloaded = WorkspaceStore(state_file=state_file)
    thread = await reloaded.get_chat_thread("thread-persist")
    assert thread["correlation_id"] == "exec-persist:thread-persist"
    assert thread["messages"][0]["text"] == "Persist me"


async def test_failed_delivery_is_retried_with_same_event():
    store = WorkspaceStore()
    await store.add_delivery(
        {
            "delivery_id": "delivery-1",
            "event_id": "event-1",
            "status": "failed",
            "attempts": 0,
            "http_status": 503,
            "error": "HTTP 503",
            "response": None,
            "request": {
                "event_id": "event-1",
                "correlation_id": "c1",
                "event_type": "teams.message.received",
                "payload": {"text": "hello"},
            },
            "created_at": "2026-12-03T00:00:00+00:00",
            "updated_at": "2026-12-03T00:00:00+00:00",
        }
    )

    class FakePublisher:
        def __init__(self) -> None:
            self.events = []

        async def publish(self, event):
            self.events.append(event)
            return {
                "status": "delivered",
                "http_status": 200,
                "error": None,
                "response": {"outcome": "dispatched"},
            }

    publisher = FakePublisher()
    assert await retry_failed_deliveries(store, publisher) == 1
    assert publisher.events[0]["event_id"] == "event-1"
    delivery = await store.get_delivery("delivery-1")
    assert delivery["status"] == "delivered"
    assert delivery["attempts"] == 1


async def test_workspace_token_auth_is_optional(monkeypatch):
    monkeypatch.setenv("WORKSPACE_API_TOKEN", "workspace-secret")
    client, publisher = make_client(lambda request: httpx.Response(200, json={}))
    try:
        assert (await client.get("/healthz")).status_code == 200
        assert (await client.get("/api/chat/threads")).status_code == 401
        authorized = await client.get(
            "/api/chat/threads", headers={"x-api-token": "workspace-secret"}
        )
        assert authorized.status_code == 200
    finally:
        await client.aclose()
        await publisher.close()
