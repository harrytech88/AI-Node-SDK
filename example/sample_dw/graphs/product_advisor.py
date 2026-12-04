# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Agentic product-advisor Graph.

Flow:
  classify need -> search catalog (tool) -> reason/select -> AI judge
       -> (optional one refinement loop) -> chat recommendation
       -> durable suspend -> customer reason event -> analyze reason
       -> final AI judge -> validated output
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict

from dw_sdk.execution.scope import scope_from_config
from dw_sdk.integrations.langgraph import SuspensionRequest, suspend, unwrap_resume
from dw_sdk.node.runner import run_node
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from sample_dw.nodes.product_advisor import (
    AdvisorOutput,
    AnalyzeReasonNode,
    ClassifyNeedNode,
    FinalizeAdvisorNode,
    FinalJudgeNode,
    JudgeRecommendationNode,
    SearchCatalogNode,
    SelectProductNode,
    SendRecommendationNode,
)

MAX_REFINEMENTS = 1


class AdvisorInput(BaseModel):
    customer_id: str
    message: str
    budget: float | None = None
    channel_thread_id: str | None = None


class AdvisorState(TypedDict, total=False):
    customer_id: str
    message: str
    budget: float | None
    channel_thread_id: str | None
    need: dict[str, Any]
    candidates: list[dict[str, Any]]
    selection: dict[str, Any]
    judgement: dict[str, Any]
    pre_judgement: dict[str, Any]
    refinement_attempt: int
    refinement_attempts: int
    judge_feedback: str | None
    message_id: str
    correlation_id: str
    customer_reason: str
    reason_analysis: dict[str, Any]
    final_judgement: dict[str, Any]
    summary: str


def build_product_advisor(services, checkpointer):
    classify_node = ClassifyNeedNode()
    search_node = SearchCatalogNode()
    select_node = SelectProductNode()
    judge_node = JudgeRecommendationNode()
    send_node = SendRecommendationNode()
    analyze_node = AnalyzeReasonNode()
    final_judge_node = FinalJudgeNode()
    finalize_node = FinalizeAdvisorNode()

    async def classify(state: AdvisorState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return {
            "need": await run_node(classify_node, state, scope.context_for(classify_node))
        }

    async def search(state: AdvisorState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return await run_node(search_node, state, scope.context_for(search_node))

    async def select(state: AdvisorState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return {
            "selection": await run_node(select_node, state, scope.context_for(select_node))
        }

    async def judge_recommendation(
        state: AdvisorState, config: RunnableConfig
    ) -> dict[str, Any]:
        scope = scope_from_config(config)
        judgement = await run_node(judge_node, state, scope.context_for(judge_node))
        attempt = int(state.get("refinement_attempt", 0))
        result: dict[str, Any] = {"judgement": judgement}
        if not judgement.get("passed"):
            attempt += 1
            result["judge_feedback"] = str(judgement.get("rationale") or "")
        return {**result, "refinement_attempt": attempt}

    def route_after_judge(state: AdvisorState) -> str:
        judgement = state.get("judgement") or {}
        attempt = int(state.get("refinement_attempt", 0))
        if not judgement.get("passed") and attempt <= MAX_REFINEMENTS:
            return "select_product"
        return "send_recommendation"

    async def send_recommendation(
        state: AdvisorState, config: RunnableConfig
    ) -> dict[str, Any]:
        scope = scope_from_config(config)
        return await run_node(
            send_node,
            {**state, "thread_id": state.get("channel_thread_id")},
            scope.context_for(send_node),
        )

    async def wait_for_reason(state: AdvisorState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        context = scope.context_for("wait-for-reason")
        correlation_id = state.get("correlation_id") or f"thread-{scope.execution.execution_id}"
        resumed = suspend(
            SuspensionRequest(
                correlation_id=correlation_id,
                event_type="teams.message.received",
                reason="Waiting for the customer to explain what matters most",
                expires_at=datetime.now(UTC) + timedelta(days=1),
                metadata={"customer_id": state.get("customer_id")},
            )
        )
        payload = unwrap_resume(resumed)
        reason = str(
            payload.get("text")
            or payload.get("message")
            or payload.get("reply")
            or ""
        )
        context.logger.info(
            "product advisor reason received", extra={"reason_received": bool(reason)}
        )
        return {"customer_reason": reason}

    async def analyze_reason(state: AdvisorState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return {
            "reason_analysis": await run_node(
                analyze_node, state, scope.context_for(analyze_node)
            )
        }

    async def final_judge(state: AdvisorState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return {
            "final_judgement": await run_node(
                final_judge_node, state, scope.context_for(final_judge_node)
            )
        }

    async def finalize(state: AdvisorState, config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        return await run_node(finalize_node, state, scope.context_for(finalize_node))

    graph = StateGraph(AdvisorState)
    graph.add_node("classify_need", classify)
    graph.add_node("search_catalog", search)
    graph.add_node("select_product", select)
    graph.add_node("judge_recommendation", judge_recommendation)
    graph.add_node("send_recommendation", send_recommendation)
    graph.add_node("wait_for_reason", wait_for_reason)
    graph.add_node("analyze_reason", analyze_reason)
    graph.add_node("final_judge", final_judge)
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "classify_need")
    graph.add_edge("classify_need", "search_catalog")
    graph.add_edge("search_catalog", "select_product")
    graph.add_edge("select_product", "judge_recommendation")
    graph.add_conditional_edges(
        "judge_recommendation",
        route_after_judge,
        {
            "select_product": "select_product",
            "send_recommendation": "send_recommendation",
        },
    )
    graph.add_edge("send_recommendation", "wait_for_reason")
    graph.add_edge("wait_for_reason", "analyze_reason")
    graph.add_edge("analyze_reason", "final_judge")
    graph.add_edge("final_judge", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)


__all__ = ["AdvisorInput", "AdvisorOutput", "build_product_advisor"]
