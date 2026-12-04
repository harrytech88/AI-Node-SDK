# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""In-memory state for the mock chat workspace and email inbox."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4


def utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4()}"


class WorkspaceStore:
    """Development-only store with optional JSON-file durability."""

    def __init__(self, state_file: str | Path | None = None) -> None:
        self._lock = asyncio.Lock()
        self._state_file = Path(state_file) if state_file else None
        self.chat_threads: dict[str, dict[str, Any]] = {}
        self.email_threads: dict[str, dict[str, Any]] = {}
        self.deliveries: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if self._state_file is None or not self._state_file.is_file():
            return
        data = json.loads(self._state_file.read_text(encoding="utf-8"))
        self.chat_threads = dict(data.get("chat_threads") or {})
        self.email_threads = dict(data.get("email_threads") or {})
        self.deliveries = dict(data.get("deliveries") or {})

    def _persist(self) -> None:
        if self._state_file is None:
            return
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._state_file.with_suffix(self._state_file.suffix + ".tmp")
        temporary.write_text(
            json.dumps(
                {
                    "chat_threads": self.chat_threads,
                    "email_threads": self.email_threads,
                    "deliveries": self.deliveries,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )
        temporary.replace(self._state_file)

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
        self._persist()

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
            self._persist()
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
            self._persist()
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
            self._persist()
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
            self._persist()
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
            self._persist()
            return dict(delivery)

    async def update_delivery(self, delivery_id: str, **fields: Any) -> dict[str, Any] | None:
        async with self._lock:
            delivery = self.deliveries.get(delivery_id)
            if delivery is None:
                return None
            delivery.update(fields)
            delivery["updated_at"] = utcnow_iso()
            self._persist()
            return dict(delivery)

    async def failed_deliveries(
        self, *, limit: int = 20, max_attempts: int = 5
    ) -> list[dict[str, Any]]:
        async with self._lock:
            items = [
                dict(delivery)
                for delivery in self.deliveries.values()
                if delivery.get("status") == "failed"
                and int(delivery.get("attempts", 0)) < max_attempts
            ]
        items.sort(key=lambda item: item.get("created_at", ""))
        return items[:limit]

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
