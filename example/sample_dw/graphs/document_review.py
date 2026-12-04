# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Document review Graph: native LangGraph with SDK Node adapter + HITL."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal, TypedDict

from dw_sdk.errors.base import validation_error
from dw_sdk.execution.scope import scope_from_config
from dw_sdk.integrations.langgraph import (
    as_langgraph_node,
    request_human_decision,
    unwrap_resume,
)
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from sample_dw.nodes.document import (
    AnalyzeDocumentNode,
    DocumentAnalysis,
    FinalizeReviewNode,
    LoadDocumentNode,
    ReviewOutput,
)


class ReviewInput(BaseModel):
    document_id: str
    review_mode: Literal["strict", "standard"] = "standard"
    requires_human: bool = False
    simulate_business_error: bool = False
    simulate_technical_error: bool = False


class ReviewState(TypedDict, total=False):
    document_id: str
    review_mode: str
    requires_human: bool
    simulate_business_error: bool
    simulate_technical_error: bool
    document_text: str
    document_artifact: dict[str, Any]
    analysis: dict[str, Any]
    compliance: Any
    analysis_model: str
    decision: str
    approved: bool
    risk_score: int
    summary: str
    issues: list[str]
    report_artifact: dict[str, Any]


def needs_human(state: ReviewState) -> str:
    analysis = DocumentAnalysis.model_validate(state.get("analysis") or {})
    if state.get("requires_human") or (
        state.get("review_mode") == "strict" and analysis.risk_score >= 70
    ):
        return "human_review"
    return "finalize"


async def human_review_node(state: ReviewState, config: RunnableConfig) -> dict[str, Any]:
    scope = scope_from_config(config)
    context = scope.context_for("human-review")
    correlation_id = f"review:{scope.execution.execution_id}"
    decision_payload = request_human_decision(
        correlation_id,
        reason="Document requires a human review decision",
        expires_at=datetime.now(UTC) + timedelta(days=1),
        metadata={"document_id": state.get("document_id")},
    )
    data = unwrap_resume(decision_payload)
    decision = str(data.get("decision") or "approved").lower()
    if decision not in {"approved", "rejected", "edited"}:
        raise validation_error(
            "Human decision must be approved, rejected or edited", decision=decision
        )
    analysis = DocumentAnalysis.model_validate(state["analysis"]).model_dump(mode="json")
    if data.get("edited_summary"):
        analysis["summary"] = str(data["edited_summary"])
    if data.get("edited_risk_score") is not None:
        analysis["risk_score"] = int(data["edited_risk_score"])
    if decision == "edited":
        decision = "approved"
    context.logger.info("human review decision applied", extra={"decision": decision})
    return {"analysis": analysis, "decision": decision}


def build_document_review(services, checkpointer):
    load_node = LoadDocumentNode()
    analyze_node = AnalyzeDocumentNode()
    finalize_node = FinalizeReviewNode()

    graph = StateGraph(ReviewState)
    graph.add_node("load_document", as_langgraph_node(load_node))
    graph.add_node("analyze_document", as_langgraph_node(analyze_node))
    graph.add_node("human_review", human_review_node)
    graph.add_node("finalize", as_langgraph_node(finalize_node))
    graph.add_edge(START, "load_document")
    graph.add_edge("load_document", "analyze_document")
    graph.add_conditional_edges(
        "analyze_document", needs_human, {"human_review": "human_review", "finalize": "finalize"}
    )
    graph.add_edge("human_review", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)


__all__ = ["ReviewInput", "ReviewOutput", "build_document_review"]
