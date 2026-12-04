# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Order support Graph: external DB facts + knowledge base retrieval (RAG) + chat."""

from __future__ import annotations

from typing import Any, TypedDict

from dw_sdk.execution.scope import scope_from_config
from dw_sdk.node.runner import run_node
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from sample_dw.nodes.order_support import (
    AnswerRagNode,
    FinalizeSupportNode,
    LookupCustomerNode,
    OrderSupportOutput,
    RetrieveKnowledgeNode,
    SendSupportAnswerNode,
)


class OrderSupportInput(BaseModel):
    customer_id: str
    question: str
    channel_thread_id: str | None = None


class OrderSupportState(TypedDict, total=False):
    customer_id: str
    question: str
    channel_thread_id: str | None
    customer: dict[str, Any]
    orders: list[dict[str, Any]]
    chunks: list[dict[str, Any]]
    retrieved_chunks: list[dict[str, Any]]
    answer: str
    citations: list[str]
    confidence: int
    facts_used: list[str]
    message_id: str
    correlation_id: str
    summary: str


def build_order_support(services, checkpointer):
    lookup_node = LookupCustomerNode()
    retrieve_node = RetrieveKnowledgeNode()
    answer_node = AnswerRagNode()
    send_node = SendSupportAnswerNode()
    finalize_node = FinalizeSupportNode()

    async def lookup(state: OrderSupportState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return await run_node(lookup_node, state, scope.context_for(lookup_node))

    async def retrieve(state: OrderSupportState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return await run_node(retrieve_node, state, scope.context_for(retrieve_node))

    async def answer(state: OrderSupportState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return await run_node(answer_node, state, scope.context_for(answer_node))

    async def send(state: OrderSupportState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return await run_node(
            send_node,
            {**state, "thread_id": state.get("channel_thread_id")},
            scope.context_for(send_node),
        )

    async def finalize(state: OrderSupportState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return await run_node(finalize_node, state, scope.context_for(finalize_node))

    graph = StateGraph(OrderSupportState)
    graph.add_node("lookup_customer", lookup)
    graph.add_node("retrieve_knowledge", retrieve)
    graph.add_node("answer_rag", answer)
    graph.add_node("send_answer", send)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "lookup_customer")
    graph.add_edge("lookup_customer", "retrieve_knowledge")
    graph.add_edge("retrieve_knowledge", "answer_rag")
    graph.add_edge("answer_rag", "send_answer")
    graph.add_edge("send_answer", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)


__all__ = ["OrderSupportInput", "OrderSupportOutput", "build_order_support"]
