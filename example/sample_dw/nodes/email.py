# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Email follow-up Nodes."""

from __future__ import annotations

from dw_sdk.components import render_template
from dw_sdk.node.base import BaseNode, NodeContext
from pydantic import BaseModel


class SendEmailInput(BaseModel):
    to: str
    subject: str
    message: str
    thread_id: str | None = None


class SendEmailOutput(BaseModel):
    email_id: str
    correlation_id: str
    subject: str
    body: str


class SendEmailNode(BaseNode[SendEmailInput, SendEmailOutput]):
    node_id = "send-email"
    input_schema = SendEmailInput
    output_schema = SendEmailOutput

    async def execute(self, input: SendEmailInput, context: NodeContext) -> SendEmailOutput:
        template = context.resources.get_text("email-followup", "templates/email", "1.0")
        body = render_template(
            template,
            {"to": input.to, "subject": input.subject, "message": input.message},
        )
        result = await context.call_tool(
            "email.send",
            {
                "to": [input.to],
                "subject": input.subject,
                "body": body,
                "thread_id": input.thread_id,
                "correlation_namespace": context.execution_id,
            },
            idempotency_key=f"{context.execution_id}:email-send",
            timeout=context.deadline.remaining(),
        )
        content = result.content if isinstance(result.content, dict) else {}
        return SendEmailOutput(
            email_id=str(content.get("email_id") or f"email-{context.execution_id}"),
            correlation_id=str(
                content.get("correlation_id")
                or context.scoped_correlation_id(
                    str(
                        content.get("thread_id")
                        or f"email-thread-{context.execution_id}"
                    )
                )
            ),
            subject=input.subject,
            body=body,
        )


class FinalizeEmailInput(BaseModel):
    to: str
    subject: str
    email_id: str | None = None
    correlation_id: str | None = None
    reply_text: str = ""


class EmailFollowupOutput(BaseModel):
    to: str
    subject: str
    email_id: str | None = None
    correlation_id: str | None = None
    replied: bool
    reply_text: str = ""
    summary: str


class FinalizeEmailNode(BaseNode[FinalizeEmailInput, EmailFollowupOutput]):
    node_id = "finalize-email"
    input_schema = FinalizeEmailInput
    output_schema = EmailFollowupOutput

    async def execute(
        self, input: FinalizeEmailInput, context: NodeContext
    ) -> EmailFollowupOutput:
        replied = bool(input.reply_text.strip())
        return EmailFollowupOutput(
            to=input.to,
            subject=input.subject,
            email_id=input.email_id,
            correlation_id=input.correlation_id,
            replied=replied,
            reply_text=input.reply_text,
            summary=(
                f"Email reply received from {input.to}: {input.reply_text.strip()}"
                if replied
                else f"Email sent to {input.to}; no reply received yet."
            ),
        )
