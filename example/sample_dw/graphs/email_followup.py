# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Email follow-up Graph: asynchronous email inbox + event-triggered resume."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict

from dw_sdk.execution.scope import scope_from_config
from dw_sdk.integrations.langgraph import SuspensionRequest, suspend, unwrap_resume
from dw_sdk.node.runner import run_node
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from sample_dw.nodes.email import (
    EmailFollowupOutput,
    FinalizeEmailNode,
    SendEmailNode,
)


class EmailFollowupInput(BaseModel):
    to: str
    subject: str
    message: str
    channel_thread_id: str | None = None


class EmailFollowupState(TypedDict, total=False):
    to: str
    subject: str
    message: str
    channel_thread_id: str | None
    email_id: str
    correlation_id: str
    body: str
    reply_text: str
    replied: bool
    summary: str


def build_email_followup(services, checkpointer):
    send_node = SendEmailNode()
    finalize_node = FinalizeEmailNode()

    async def send_email(state: EmailFollowupState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return await run_node(
            send_node,
            {**state, "thread_id": state.get("channel_thread_id")},
            scope.context_for(send_node),
        )

    async def wait_for_email_reply(
        state: EmailFollowupState, config: RunnableConfig
    ) -> dict[str, Any]:
        scope = scope_from_config(config)
        context = scope.context_for("wait-for-email-reply")
        correlation_id = state.get("correlation_id") or f"email-thread-{scope.execution.execution_id}"
        resumed = suspend(
            SuspensionRequest(
                correlation_id=correlation_id,
                event_type="email.reply.received",
                reason="Waiting for an email reply",
                expires_at=datetime.now(UTC) + timedelta(days=1),
                metadata={"to": state.get("to"), "subject": state.get("subject")},
            )
        )
        payload = unwrap_resume(resumed)
        reply_text = str(
            payload.get("body")
            or payload.get("text")
            or payload.get("message")
            or ""
        )
        context.logger.info(
            "email reply received", extra={"reply_received": bool(reply_text)}
        )
        return {"reply_text": reply_text}

    async def finalize(state: EmailFollowupState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return await run_node(finalize_node, state, scope.context_for(finalize_node))

    graph = StateGraph(EmailFollowupState)
    graph.add_node("send_email", send_email)
    graph.add_node("wait_for_email_reply", wait_for_email_reply)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "send_email")
    graph.add_edge("send_email", "wait_for_email_reply")
    graph.add_edge("wait_for_email_reply", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)


__all__ = ["EmailFollowupInput", "EmailFollowupOutput", "build_email_followup"]
