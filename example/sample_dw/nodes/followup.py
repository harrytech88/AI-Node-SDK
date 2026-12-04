# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Employee follow-up Nodes."""

from __future__ import annotations

from dw_sdk.components import render_template
from dw_sdk.node.base import BaseNode, NodeContext
from pydantic import BaseModel


class SendMessageInput(BaseModel):
    employee_id: str
    message: str
    thread_id: str | None = None


class SendMessageOutput(BaseModel):
    message_id: str
    correlation_id: str
    rendered_message: str


class SendMessageNode(BaseNode[SendMessageInput, SendMessageOutput]):
    node_id = "send-message"
    input_schema = SendMessageInput
    output_schema = SendMessageOutput

    async def execute(self, input: SendMessageInput, context: NodeContext) -> SendMessageOutput:
        template = context.resources.get_text(
            "employee-followup", "templates/message", "1.0"
        )
        text = render_template(
            template, {"employee_id": input.employee_id, "message": input.message}
        )
        result = await context.call_tool(
            "teams.send_message",
            {
                "employee_id": input.employee_id,
                "text": text,
                "thread_id": input.thread_id,
                "correlation_namespace": context.execution_id,
            },
            idempotency_key=f"{context.execution_id}:teams-send",
            timeout=context.deadline.remaining(),
        )
        content = result.content if isinstance(result.content, dict) else {}
        message_id = str(content.get("message_id") or f"msg-{context.execution_id}")
        correlation_id = str(
            content.get("correlation_id")
            or context.scoped_correlation_id(
                str(content.get("thread_id") or f"thread-{context.execution_id}")
            )
        )
        return SendMessageOutput(
            message_id=message_id,
            correlation_id=correlation_id,
            rendered_message=text,
        )


class FinalizeFollowupInput(BaseModel):
    employee_id: str
    reply_text: str = ""
    message_id: str | None = None
    correlation_id: str | None = None


class FollowupOutput(BaseModel):
    employee_id: str
    message_id: str | None = None
    correlation_id: str | None = None
    replied: bool
    reply_text: str = ""
    summary: str


class FinalizeFollowupNode(BaseNode[FinalizeFollowupInput, FollowupOutput]):
    node_id = "finalize-followup"
    input_schema = FinalizeFollowupInput
    output_schema = FollowupOutput

    async def execute(
        self, input: FinalizeFollowupInput, context: NodeContext
    ) -> FollowupOutput:
        replied = bool(input.reply_text.strip())
        return FollowupOutput(
            employee_id=input.employee_id,
            message_id=input.message_id,
            correlation_id=input.correlation_id,
            replied=replied,
            reply_text=input.reply_text,
            summary=(
                f"Employee {input.employee_id} replied: {input.reply_text.strip()}"
                if replied
                else f"Message sent to employee {input.employee_id}; no reply received yet."
            ),
        )
