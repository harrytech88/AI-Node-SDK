# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Order support Nodes combining external DB facts with knowledge-base RAG."""

from __future__ import annotations

import json

from dw_sdk.components import ContextBuilder, PromptBuilder, render_template
from dw_sdk.node.base import BaseNode, NodeContext
from pydantic import BaseModel, Field


class CustomerRecord(BaseModel):
    customer_id: str
    name: str
    email: str
    tier: str
    region: str


class OrderRecord(BaseModel):
    order_id: str
    customer_id: str
    product_id: str
    product_name: str
    status: str
    purchased_at: str
    warranty_until: str
    total: float


class CustomerContext(BaseModel):
    customer: CustomerRecord
    orders: list[OrderRecord] = Field(default_factory=list)


class KnowledgeChunk(BaseModel):
    chunk_id: str
    doc_id: str
    title: str
    text: str
    score: float = 0.0
    citation: str


class KnowledgeContext(BaseModel):
    chunks: list[KnowledgeChunk] = Field(default_factory=list)


class SupportAnswer(BaseModel):
    answer: str = Field(min_length=1)
    citations: list[str] = Field(default_factory=list)
    confidence: int = Field(ge=0, le=100)
    facts_used: list[str] = Field(default_factory=list)


class LookupCustomerInput(BaseModel):
    customer_id: str
    question: str


class LookupCustomerNode(BaseNode[LookupCustomerInput, CustomerContext]):
    node_id = "lookup-customer"
    input_schema = LookupCustomerInput
    output_schema = CustomerContext

    async def execute(
        self, input: LookupCustomerInput, context: NodeContext
    ) -> CustomerContext:
        customer_result = await context.call_tool(
            "db.customer.get",
            {"customer_id": input.customer_id},
            idempotency_key=f"{context.execution_id}:customer:{input.customer_id}",
            timeout=context.deadline.remaining(),
        )
        orders_result = await context.call_tool(
            "db.orders.list",
            {"customer_id": input.customer_id},
            idempotency_key=f"{context.execution_id}:orders:{input.customer_id}",
            timeout=context.deadline.remaining(),
        )
        customer_content = (
            customer_result.content if isinstance(customer_result.content, dict) else {}
        )
        orders_content = (
            orders_result.content if isinstance(orders_result.content, dict) else {}
        )
        return CustomerContext(
            customer=CustomerRecord.model_validate(customer_content.get("customer", {})),
            orders=[
                OrderRecord.model_validate(item)
                for item in orders_content.get("orders", [])
            ],
        )


class RetrieveKnowledgeInput(BaseModel):
    question: str
    orders: list[OrderRecord] = Field(default_factory=list)


class RetrieveKnowledgeNode(BaseNode[RetrieveKnowledgeInput, KnowledgeContext]):
    node_id = "retrieve-knowledge"
    input_schema = RetrieveKnowledgeInput
    output_schema = KnowledgeContext

    async def execute(
        self, input: RetrieveKnowledgeInput, context: NodeContext
    ) -> KnowledgeContext:
        products = " ".join(order.product_name for order in input.orders)
        query = f"{input.question} {products} return warranty delivery support"
        result = await context.call_tool(
            "kb.search",
            {"query": query, "top_k": 4},
            idempotency_key=f"{context.execution_id}:kb-search",
            timeout=context.deadline.remaining(),
        )
        content = result.content if isinstance(result.content, dict) else {}
        return KnowledgeContext(
            chunks=[
                KnowledgeChunk.model_validate(item)
                for item in content.get("chunks", [])
            ]
        )


class AnswerRagInput(BaseModel):
    question: str
    customer: CustomerRecord
    orders: list[OrderRecord] = Field(default_factory=list)
    chunks: list[KnowledgeChunk] = Field(default_factory=list)


class AnswerRagNode(BaseNode[AnswerRagInput, SupportAnswer]):
    node_id = "answer-rag"
    input_schema = AnswerRagInput
    output_schema = SupportAnswer

    async def execute(self, input: AnswerRagInput, context: NodeContext) -> SupportAnswer:
        system = context.resources.get_text("order-support", "prompts/system", "1.0")
        instruction = context.resources.get_text(
            "order-support", "prompts/instructions/support", "1.0"
        )
        answer_format = context.resources.get_text(
            "order-support", "prompts/answer", "1.0"
        )
        user = (
            ContextBuilder(max_chars=20_000)
            .add("Instruction", instruction)
            .add("Answer format", answer_format)
            .add("Question", input.question)
            .add("Customer", json.dumps(input.customer.model_dump(mode="json"), indent=2))
            .add(
                "Orders",
                json.dumps(
                    [item.model_dump(mode="json") for item in input.orders], indent=2
                ),
            )
            .add(
                "Knowledge base chunks",
                json.dumps(
                    [item.model_dump(mode="json") for item in input.chunks], indent=2
                ),
            )
            .render()
        )
        result = await context.llm.generate_structured(
            PromptBuilder(system).user(user).build(),
            SupportAnswer,
            timeout=context.deadline.remaining(),
        )
        allowed = {chunk.citation for chunk in input.chunks}
        citations = [item for item in result.value.citations if item in allowed]
        if not citations and input.chunks:
            citations = [input.chunks[0].citation]
        return result.value.model_copy(update={"citations": citations})


class SendSupportAnswerInput(BaseModel):
    customer_id: str
    answer: str
    citations: list[str] = Field(default_factory=list)
    thread_id: str | None = None


class SendSupportAnswerOutput(BaseModel):
    message_id: str
    correlation_id: str
    text: str


class SendSupportAnswerNode(BaseNode[SendSupportAnswerInput, SendSupportAnswerOutput]):
    node_id = "send-support-answer"
    input_schema = SendSupportAnswerInput
    output_schema = SendSupportAnswerOutput

    async def execute(
        self, input: SendSupportAnswerInput, context: NodeContext
    ) -> SendSupportAnswerOutput:
        template = context.resources.get_text(
            "order-support", "templates/answer", "1.0"
        )
        citations = "\n".join(f"- {item}" for item in input.citations) or "- None"
        text = render_template(
            template,
            {"answer": input.answer, "citations": citations},
        )
        result = await context.call_tool(
            "teams.send_message",
            {
                "employee_id": input.customer_id,
                "text": text,
                "thread_id": input.thread_id,
                "correlation_namespace": context.execution_id,
            },
            idempotency_key=f"{context.execution_id}:support-answer",
            timeout=context.deadline.remaining(),
        )
        content = result.content if isinstance(result.content, dict) else {}
        return SendSupportAnswerOutput(
            message_id=str(content.get("message_id") or f"msg-{context.execution_id}"),
            correlation_id=str(
                content.get("correlation_id")
                or context.scoped_correlation_id(
                    str(content.get("thread_id") or f"thread-{context.execution_id}")
                )
            ),
            text=text,
        )


class FinalizeSupportInput(BaseModel):
    customer_id: str
    question: str
    customer: CustomerRecord
    orders: list[OrderRecord] = Field(default_factory=list)
    answer: str
    citations: list[str] = Field(default_factory=list)
    confidence: int = 0
    facts_used: list[str] = Field(default_factory=list)
    chunks: list[KnowledgeChunk] = Field(default_factory=list)
    message_id: str | None = None
    correlation_id: str | None = None


class OrderSupportOutput(BaseModel):
    customer_id: str
    question: str
    customer: CustomerRecord
    orders: list[OrderRecord]
    answer: str
    citations: list[str]
    confidence: int
    facts_used: list[str]
    retrieved_chunks: list[KnowledgeChunk]
    message_id: str | None = None
    correlation_id: str | None = None
    summary: str


class FinalizeSupportNode(BaseNode[FinalizeSupportInput, OrderSupportOutput]):
    node_id = "finalize-support"
    input_schema = FinalizeSupportInput
    output_schema = OrderSupportOutput

    async def execute(
        self, input: FinalizeSupportInput, context: NodeContext
    ) -> OrderSupportOutput:
        return OrderSupportOutput(
            customer_id=input.customer_id,
            question=input.question,
            customer=input.customer,
            orders=input.orders,
            answer=input.answer,
            citations=input.citations,
            confidence=input.confidence,
            facts_used=input.facts_used,
            retrieved_chunks=input.chunks,
            message_id=input.message_id,
            correlation_id=input.correlation_id,
            summary=(
                f"Answered {input.customer.name}'s question using "
                f"{len(input.facts_used)} DB fact(s) and {len(input.citations)} citation(s)."
            ),
        )
