# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Product-advisor Nodes: classification, catalog tool use, reasoning and judging."""

from __future__ import annotations

import json
from typing import Literal

from dw_sdk.components import ContextBuilder, PromptBuilder, render_template
from dw_sdk.evaluation.judge import AIJudge, JudgeVerdict
from dw_sdk.node.base import BaseNode, NodeContext
from pydantic import BaseModel, Field


class NeedClassification(BaseModel):
    intent: Literal["product_advice", "complaint", "other"]
    category: Literal["laptop", "phone", "accessory", "unknown"]
    priorities: list[Literal["budget", "performance", "support", "portability", "other"]]
    summary: str = Field(min_length=1)


class ProductCandidate(BaseModel):
    product_id: str
    name: str
    category: str
    price: float
    features: list[str] = Field(default_factory=list)


class RankedCandidate(BaseModel):
    product_id: str
    score: int = Field(ge=0, le=100)
    reason: str


class ProductSelection(BaseModel):
    product_id: str
    product_name: str
    price: float
    confidence: int = Field(ge=0, le=100)
    rationale: str
    ranked_candidates: list[RankedCandidate] = Field(default_factory=list)


class ReasonAnalysis(BaseModel):
    primary_reason: Literal["budget", "performance", "support", "other"]
    sentiment: Literal["positive", "neutral", "negative"]
    summary: str


class ClassifyNeedInput(BaseModel):
    message: str
    budget: float | None = None


class ClassifyNeedNode(BaseNode[ClassifyNeedInput, NeedClassification]):
    node_id = "classify-need"
    input_schema = ClassifyNeedInput
    output_schema = NeedClassification

    async def execute(
        self, input: ClassifyNeedInput, context: NodeContext
    ) -> NeedClassification:
        system = context.resources.get_text("product-advisor", "prompts/system", "1.0")
        instruction = context.resources.get_text(
            "product-advisor", "prompts/instructions/advisor", "1.0"
        )
        messages = PromptBuilder(system).user(
            ContextBuilder()
            .add("Instruction", instruction)
            .add(
                "Customer request",
                f"budget={input.budget}\nmessage={input.message}",
            )
            .render()
        ).build()
        result = await context.llm.generate_structured(
            messages,
            NeedClassification,
            timeout=context.deadline.remaining(),
        )
        return result.value


class SearchCatalogInput(BaseModel):
    need: NeedClassification
    budget: float | None = None


class SearchCatalogOutput(BaseModel):
    candidates: list[ProductCandidate] = Field(default_factory=list)


class SearchCatalogNode(BaseNode[SearchCatalogInput, SearchCatalogOutput]):
    node_id = "search-catalog"
    input_schema = SearchCatalogInput
    output_schema = SearchCatalogOutput

    async def execute(
        self, input: SearchCatalogInput, context: NodeContext
    ) -> SearchCatalogOutput:
        result = await context.call_tool(
            "catalog.search",
            {
                "category": input.need.category,
                "priorities": input.need.priorities,
                "budget": input.budget,
            },
            idempotency_key=f"{context.execution_id}:catalog-search",
            timeout=context.deadline.remaining(),
        )
        content = result.content if isinstance(result.content, dict) else {}
        return SearchCatalogOutput(
            candidates=[
                ProductCandidate.model_validate(item)
                for item in content.get("candidates", [])
            ]
        )


class SelectProductInput(BaseModel):
    need: NeedClassification
    candidates: list[ProductCandidate]
    judge_feedback: str | None = None


class SelectProductNode(BaseNode[SelectProductInput, ProductSelection]):
    node_id = "select-product"
    input_schema = SelectProductInput
    output_schema = ProductSelection

    async def execute(
        self, input: SelectProductInput, context: NodeContext
    ) -> ProductSelection:
        system = context.resources.get_text("product-advisor", "prompts/reasoning", "1.0")
        user = ContextBuilder()
        user.add("Customer need", json.dumps(input.need.model_dump(mode="json"), indent=2))
        user.add(
            "Candidate products",
            json.dumps([item.model_dump(mode="json") for item in input.candidates], indent=2),
        )
        if input.judge_feedback:
            user.add("Previous judge feedback", input.judge_feedback)
        user.add(
            "Task",
            "Choose exactly one candidate. Rank candidates with scores and explain why "
            "the chosen product best satisfies the priorities and budget.",
        )
        result = await context.llm.generate_structured(
            PromptBuilder(system).user(user.render()).build(),
            ProductSelection,
            timeout=context.deadline.remaining(),
        )
        return result.value


class JudgeRecommendationInput(BaseModel):
    need: NeedClassification
    selection: ProductSelection
    message: str


class JudgeRecommendationNode(BaseNode[JudgeRecommendationInput, JudgeVerdict]):
    node_id = "judge-recommendation"
    input_schema = JudgeRecommendationInput
    output_schema = JudgeVerdict

    async def execute(
        self, input: JudgeRecommendationInput, context: NodeContext
    ) -> JudgeVerdict:
        rubric = context.resources.get_text("product-advisor", "prompts/judge", "1.0")
        judge = AIJudge(context.llm, rubric=rubric, pass_score=7)
        return await judge.judge(
            {
                "customer_message": input.message,
                "need": input.need.model_dump(mode="json"),
                "recommendation": input.selection.model_dump(mode="json"),
            },
            criteria="Recommendation must satisfy category, priorities, budget and "
            "explain the trade-offs without inventing product facts.",
            timeout=context.deadline.remaining(),
        )


class SendRecommendationInput(BaseModel):
    customer_id: str
    need: NeedClassification
    selection: ProductSelection
    thread_id: str | None = None


class SendRecommendationOutput(BaseModel):
    message_id: str
    correlation_id: str
    text: str


class SendRecommendationNode(BaseNode[SendRecommendationInput, SendRecommendationOutput]):
    node_id = "send-recommendation"
    input_schema = SendRecommendationInput
    output_schema = SendRecommendationOutput

    async def execute(
        self, input: SendRecommendationInput, context: NodeContext
    ) -> SendRecommendationOutput:
        template = context.resources.get_text(
            "product-advisor", "templates/recommendation", "1.0"
        )
        text = render_template(
            template,
            {
                "product_name": input.selection.product_name,
                "price": f"{input.selection.price:.0f}",
                "rationale": input.selection.rationale,
            },
        )
        result = await context.call_tool(
            "teams.send_message",
            {
                "employee_id": input.customer_id,
                "text": text,
                "thread_id": input.thread_id,
                "correlation_namespace": context.execution_id,
            },
            idempotency_key=f"{context.execution_id}:advisor-chat",
            timeout=context.deadline.remaining(),
        )
        content = result.content if isinstance(result.content, dict) else {}
        return SendRecommendationOutput(
            message_id=str(content.get("message_id") or f"msg-{context.execution_id}"),
            correlation_id=str(
                content.get("correlation_id")
                or context.scoped_correlation_id(
                    str(content.get("thread_id") or f"thread-{context.execution_id}")
                )
            ),
            text=text,
        )


class AnalyzeReasonInput(BaseModel):
    customer_reason: str
    need: NeedClassification
    selection: ProductSelection


class AnalyzeReasonNode(BaseNode[AnalyzeReasonInput, ReasonAnalysis]):
    node_id = "analyze-reason"
    input_schema = AnalyzeReasonInput
    output_schema = ReasonAnalysis

    async def execute(
        self, input: AnalyzeReasonInput, context: NodeContext
    ) -> ReasonAnalysis:
        system = context.resources.get_text("product-advisor", "prompts/system", "1.0")
        messages = PromptBuilder(system).user(
            ContextBuilder()
            .add("Customer reason", input.customer_reason)
            .add("Need", json.dumps(input.need.model_dump(mode="json"), indent=2))
            .add(
                "Recommendation",
                json.dumps(input.selection.model_dump(mode="json"), indent=2),
            )
            .render()
        ).build()
        result = await context.llm.generate_structured(
            messages,
            ReasonAnalysis,
            timeout=context.deadline.remaining(),
        )
        return result.value


class FinalJudgeInput(BaseModel):
    need: NeedClassification
    selection: ProductSelection
    customer_reason: str
    reason_analysis: ReasonAnalysis


class FinalJudgeNode(BaseNode[FinalJudgeInput, JudgeVerdict]):
    node_id = "final-judge"
    input_schema = FinalJudgeInput
    output_schema = JudgeVerdict

    async def execute(self, input: FinalJudgeInput, context: NodeContext) -> JudgeVerdict:
        rubric = context.resources.get_text(
            "product-advisor", "prompts/final_judge", "1.0"
        )
        judge = AIJudge(context.llm, rubric=rubric, pass_score=7)
        return await judge.judge(
            {
                "need": input.need.model_dump(mode="json"),
                "recommendation": input.selection.model_dump(mode="json"),
                "customer_reason": input.customer_reason,
                "reason_analysis": input.reason_analysis.model_dump(mode="json"),
            },
            criteria="Judge whether the recommendation was appropriate given the "
            "customer's stated priorities and the reason supplied after the recommendation.",
            timeout=context.deadline.remaining(),
        )


class FinalizeAdvisorInput(BaseModel):
    customer_id: str
    need: NeedClassification
    selection: ProductSelection
    message_id: str | None = None
    correlation_id: str | None = None
    customer_reason: str = ""
    reason_analysis: ReasonAnalysis
    judgement: JudgeVerdict
    final_judgement: JudgeVerdict
    refinement_attempt: int = 0


class AdvisorOutput(BaseModel):
    customer_id: str
    need: NeedClassification
    selection: ProductSelection
    message_id: str | None = None
    correlation_id: str | None = None
    customer_reason: str
    reason_analysis: ReasonAnalysis
    pre_judgement: JudgeVerdict
    final_judgement: JudgeVerdict
    refinement_attempts: int = 0
    summary: str


class FinalizeAdvisorNode(BaseNode[FinalizeAdvisorInput, AdvisorOutput]):
    node_id = "finalize-advisor"
    input_schema = FinalizeAdvisorInput
    output_schema = AdvisorOutput

    async def execute(
        self, input: FinalizeAdvisorInput, context: NodeContext
    ) -> AdvisorOutput:
        return AdvisorOutput(
            customer_id=input.customer_id,
            need=input.need,
            selection=input.selection,
            message_id=input.message_id,
            correlation_id=input.correlation_id,
            customer_reason=input.customer_reason,
            reason_analysis=input.reason_analysis,
            pre_judgement=input.judgement,
            final_judgement=input.final_judgement,
            refinement_attempts=input.refinement_attempt,
            summary=(
                f"Recommended {input.selection.product_name} for {input.customer_id}. "
                f"Customer reason: {input.reason_analysis.primary_reason}. "
                f"Final judge score: {input.final_judgement.score}/10."
            ),
        )
