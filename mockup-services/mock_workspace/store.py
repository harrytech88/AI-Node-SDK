"""In-memory state for the mock chat workspace and email inbox."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4


def utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4()}"


class WorkspaceStore:
    """Development-only in-memory store. Restarting the process resets state."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.chat_threads: dict[str, dict[str, Any]] = {}
        self.email_threads: dict[str, dict[str, Any]] = {}
        self.deliveries: dict[str, dict[str, Any]] = {}

    # ---- seed ----------------------------------------------------------

    def seed(self) -> None:
        if not self.chat_threads:
            thread_id = "thread-demo"
            self.chat_threads[thread_id] = {
                "thread_id": thread_id,
                "title": "Onboarding — Demo Employee",
                "participant": "Demo Employee",
                "created_at": utcnow_iso(),
                "updated_at": utcnow_iso(),
                "messages": [
                    {
                        "message_id": "msg-demo-1",
                        "thread_id": thread_id,
                        "direction": "outbound",
                        "sender": "Digital Worker",
                        "text": "Welcome! This thread is connected to the mock MCP chat service. "
                        "Replies are signed and sent to the AI Node Service.",
                        "created_at": utcnow_iso(),
                    }
                ],
            }
        if not self.email_threads:
            thread_id = "email-thread-demo"
            self.email_threads[thread_id] = {
                "thread_id": thread_id,
                "subject": "Welcome to the Digital Worker email demo",
                "participants": ["digital-worker@example.test", "demo@example.test"],
                "created_at": utcnow_iso(),
                "updated_at": utcnow_iso(),
                "messages": [
                    {
                        "message_id": "email-demo-1",
                        "thread_id": thread_id,
                        "direction": "outbound",
                        "sender": "digital-worker@example.test",
                        "recipients": ["demo@example.test"],
                        "subject": "Welcome to the Digital Worker email demo",
                        "body": "Reply in this mailbox to send an authenticated "
                        "email.reply.received event to the AI Node Service.",
                        "created_at": utcnow_iso(),
                    }
                ],
            }

    # ---- chat ----------------------------------------------------------

    async def upsert_chat_outbound(
        self,
        *,
        thread_id: str | None,
        correlation_id: str | None = None,
        message_id: str | None,
        participant: str,
        text: str,
        title: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        async with self._lock:
            thread_id = thread_id or new_id("thread")
            message_id = message_id or new_id("msg")
            thread = self.chat_threads.get(thread_id)
            created = False
            if thread is None:
                thread = {
                    "thread_id": thread_id,
                    "correlation_id": correlation_id or thread_id,
                    "title": title or f"Chat with {participant}",
                    "participant": participant,
                    "created_at": utcnow_iso(),
                    "updated_at": utcnow_iso(),
                    "messages": [],
                }
                self.chat_threads[thread_id] = thread
                created = True
            if correlation_id:
                thread["correlation_id"] = correlation_id
            existing = next(
                (item for item in thread["messages"] if item["message_id"] == message_id),
                None,
            )
            if existing is not None:
                return self._copy_thread(thread), False
            thread["messages"].append(
                {
                    "message_id": message_id,
                    "thread_id": thread_id,
                    "direction": "outbound",
                    "sender": "Digital Worker",
                    "text": text,
                    "created_at": utcnow_iso(),
                }
            )
            thread["updated_at"] = utcnow_iso()
            return self._copy_thread(thread), created

    async def add_chat_inbound(
        self, thread_id: str, *, text: str, sender: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        async with self._lock:
            thread = self.chat_threads.get(thread_id)
            if thread is None:
                raise KeyError(thread_id)
            message = {
                "message_id": new_id("msg"),
                "thread_id": thread_id,
                "direction": "inbound",
                "sender": sender,
                "text": text,
                "created_at": utcnow_iso(),
            }
            thread["messages"].append(message)
            thread["updated_at"] = utcnow_iso()
            return self._copy_thread(thread), message

    async def list_chat_threads(self) -> list[dict[str, Any]]:
        async with self._lock:
            return [
                self._copy_thread(thread)
                for thread in sorted(
                    self.chat_threads.values(), key=lambda item: item["updated_at"], reverse=True
                )
            ]

    async def get_chat_thread(self, thread_id: str) -> dict[str, Any] | None:
        async with self._lock:
            thread = self.chat_threads.get(thread_id)
            return self._copy_thread(thread) if thread else None

    # ---- email ---------------------------------------------------------

    async def upsert_email_outbound(
        self,
        *,
        thread_id: str | None,
        correlation_id: str | None = None,
        email_id: str | None,
        recipients: list[str],
        subject: str,
        body: str,
    ) -> tuple[dict[str, Any], bool]:
        async with self._lock:
            thread_id = thread_id or new_id("email-thread")
            email_id = email_id or new_id("email")
            thread = self.email_threads.get(thread_id)
            created = False
            if thread is None:
                thread = {
                    "thread_id": thread_id,
                    "correlation_id": correlation_id or thread_id,
                    "subject": subject,
                    "participants": ["digital-worker@example.test", *recipients],
                    "created_at": utcnow_iso(),
                    "updated_at": utcnow_iso(),
                    "messages": [],
                }
                self.email_threads[thread_id] = thread
                created = True
            if correlation_id:
                thread["correlation_id"] = correlation_id
            existing = next(
                (item for item in thread["messages"] if item["message_id"] == email_id),
                None,
            )
            if existing is not None:
                return self._copy_email(thread), False
            thread["messages"].append(
                {
                    "message_id": email_id,
                    "thread_id": thread_id,
                    "direction": "outbound",
                    "sender": "digital-worker@example.test",
                    "recipients": recipients,
                    "subject": subject,
                    "body": body,
                    "created_at": utcnow_iso(),
                }
            )
            thread["updated_at"] = utcnow_iso()
            return self._copy_email(thread), created

    async def add_email_inbound(
        self, thread_id: str, *, body: str, sender: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        async with self._lock:
            thread = self.email_threads.get(thread_id)
            if thread is None:
                raise KeyError(thread_id)
            message = {
                "message_id": new_id("email"),
                "thread_id": thread_id,
                "direction": "inbound",
                "sender": sender,
                "recipients": ["digital-worker@example.test"],
                "subject": f"Re: {thread['subject']}",
                "body": body,
                "created_at": utcnow_iso(),
            }
            thread["messages"].append(message)
            thread["updated_at"] = utcnow_iso()
            return self._copy_email(thread), message

    async def list_email_threads(self) -> list[dict[str, Any]]:
        async with self._lock:
            return [
                self._copy_email(thread)
                for thread in sorted(
                    self.email_threads.values(), key=lambda item: item["updated_at"], reverse=True
                )
            ]

    async def get_email_thread(self, thread_id: str) -> dict[str, Any] | None:
        async with self._lock:
            thread = self.email_threads.get(thread_id)
            return self._copy_email(thread) if thread else None

    # ---- deliveries ----------------------------------------------------

    async def add_delivery(self, delivery: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            self.deliveries[delivery["delivery_id"]] = dict(delivery)
            return dict(delivery)

    async def update_delivery(self, delivery_id: str, **fields: Any) -> dict[str, Any] | None:
        async with self._lock:
            delivery = self.deliveries.get(delivery_id)
            if delivery is None:
                return None
            delivery.update(fields)
            delivery["updated_at"] = utcnow_iso()
            return dict(delivery)

    async def get_delivery(self, delivery_id: str) -> dict[str, Any] | None:
        async with self._lock:
            delivery = self.deliveries.get(delivery_id)
            return dict(delivery) if delivery else None

    async def list_deliveries(self, limit: int = 20) -> list[dict[str, Any]]:
        async with self._lock:
            items = sorted(
                self.deliveries.values(), key=lambda item: item["created_at"], reverse=True
            )
            return [dict(item) for item in items[:limit]]

    # ---- copies --------------------------------------------------------

    @staticmethod
    def _copy_thread(thread: dict[str, Any] | None) -> dict[str, Any]:
        if thread is None:
            return {}
        return {**thread, "messages": [dict(message) for message in thread["messages"]]}

    @staticmethod
    def _copy_email(thread: dict[str, Any] | None) -> dict[str, Any]:
        if thread is None:
            return {}
        return {**thread, "messages": [dict(message) for message in thread["messages"]]}
