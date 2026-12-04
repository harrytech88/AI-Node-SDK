# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Employee follow-up Graph: event-driven suspension and Flowable resume."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict

from dw_sdk.execution.scope import scope_from_config
from dw_sdk.integrations.langgraph import SuspensionRequest, suspend, unwrap_resume
from dw_sdk.node.runner import run_node
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from sample_dw.nodes.followup import (
    FinalizeFollowupNode,
    FollowupOutput,
    SendMessageNode,
)


class FollowupInput(BaseModel):
    employee_id: str
    message: str
    channel_thread_id: str | None = None


class FollowupState(TypedDict, total=False):
    employee_id: str
    message: str
    channel_thread_id: str | None
    message_id: str
    correlation_id: str
    rendered_message: str
    reply_text: str
    replied: bool
    summary: str


def build_employee_followup(services, checkpointer):
    send_node = SendMessageNode()
    finalize_node = FinalizeFollowupNode()

    async def send_message(state: FollowupState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return await run_node(
            send_node,
            {**state, "thread_id": state.get("channel_thread_id")},
            scope.context_for(send_node),
        )

    async def wait_for_reply(state: FollowupState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        context = scope.context_for("wait-for-reply")
        correlation_id = state.get("correlation_id") or f"thread-{scope.execution.execution_id}"
        resumed = suspend(
            SuspensionRequest(
                correlation_id=correlation_id,
                event_type="teams.message.received",
                reason="Waiting for the employee to reply",
                expires_at=datetime.now(UTC) + timedelta(days=1),
                metadata={"employee_id": state.get("employee_id")},
            )
        )
        payload = unwrap_resume(resumed)
        reply_text = str(
            payload.get("text")
            or payload.get("reply_text")
            or payload.get("message")
            or ""
        )
        context.logger.info("follow-up reply received", extra={"reply_received": bool(reply_text)})
        return {"reply_text": reply_text}

    async def finalize(state: FollowupState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return await run_node(finalize_node, state, scope.context_for(finalize_node))

    graph = StateGraph(FollowupState)
    graph.add_node("send_message", send_message)
    graph.add_node("wait_for_reply", wait_for_reply)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "send_message")
    graph.add_edge("send_message", "wait_for_reply")
    graph.add_edge("wait_for_reply", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)


__all__ = ["FollowupInput", "FollowupOutput", "build_employee_followup"]
