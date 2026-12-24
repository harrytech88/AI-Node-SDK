# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Document review Nodes (business logic owned by the DW package)."""

from __future__ import annotations

from typing import Any, Literal

from dw_sdk.components import ContextBuilder, PromptBuilder, render_template
from dw_sdk.errors.base import BusinessError, validation_error
from dw_sdk.node.base import BaseNode, NodeContext
from pydantic import BaseModel, Field


class DocumentAnalysis(BaseModel):
    summary: str
    risk_score: int = Field(ge=0, le=100)
    issues: list[str] = Field(default_factory=list)
    recommendation: Literal["approve", "review", "reject"]


class LoadDocumentInput(BaseModel):
    document_id: str
    review_mode: str = "standard"


class LoadDocumentNode(BaseNode[LoadDocumentInput, dict]):
    node_id = "load-document"
    input_schema = LoadDocumentInput

    async def execute(self, input: LoadDocumentInput, context: NodeContext) -> dict:
        if not context.input_artifacts:
            raise validation_error(
                "A document artifact reference is required",
                document_id=input.document_id,
            )
        ref = context.input_artifacts[0]
        raw = await context.artifacts.read(ref)
        return {
            "document_text": raw.decode("utf-8", errors="replace"),
            "document_artifact": ref.model_dump(mode="json"),
        }


class AnalyzeDocumentInput(BaseModel):
    document_id: str
    document_text: str
    review_mode: Literal["strict", "standard"] = "standard"


class AnalyzeDocumentNode(BaseNode[AnalyzeDocumentInput, dict]):
    node_id = "analyze-document"
    input_schema = AnalyzeDocumentInput

    async def execute(self, input: AnalyzeDocumentInput, context: NodeContext) -> dict:
        system_prompt = context.resources.get_text("document-review", "prompts/system", "2.0")
        instruction = context.resources.get_text(
            "document-review", "prompts/instructions/review", "1.2"
        )
        context_block = (
            ContextBuilder(max_chars=20_000)
            .add("Instruction", instruction)
            .add(
                "Document",
                f"document_id={input.document_id}\nreview_mode={input.review_mode}\n\n"
                f"{input.document_text}",
            )
            .render()
        )
        messages = PromptBuilder(system_prompt).user(context_block).build()
        structured = await context.llm.generate_structured(
            messages,
            DocumentAnalysis,
            timeout=context.deadline.remaining(),
        )
        compliance = await context.call_tool(
            "compliance.lookup",
            {"document_id": input.document_id, "mode": input.review_mode},
            idempotency_key=f"{context.execution_id}:compliance-lookup",
            timeout=context.deadline.remaining(),
        )
        return {
            "analysis": structured.value.model_dump(mode="json"),
            "compliance": compliance.content,
            "analysis_model": structured.response.model,
        }


class FinalizeReviewInput(BaseModel):
    document_id: str
    review_mode: Literal["strict", "standard"] = "standard"
    analysis: DocumentAnalysis
    decision: str | None = None
    simulate_business_error: bool = False
    simulate_technical_error: bool = False


class ReviewOutput(BaseModel):
    approved: bool
    risk_score: int = Field(ge=0, le=100)
    summary: str
    issues: list[str] = Field(default_factory=list)
    decision: str
    report_artifact: dict[str, Any]


class FinalizeReviewNode(BaseNode[FinalizeReviewInput, ReviewOutput]):
    node_id = "finalize-review"
    input_schema = FinalizeReviewInput
    output_schema = ReviewOutput

    async def execute(self, input: FinalizeReviewInput, context: NodeContext) -> ReviewOutput:
        if input.simulate_business_error:
            raise BusinessError(
                "DOCUMENT_POLICY_REJECTED",
                "The document was rejected by the configured business policy.",
                details={"document_id": input.document_id},
                bpmn_error_code="DOC_POLICY_REJECTED",
            )
        if input.simulate_technical_error:
            raise RuntimeError("Simulated technical failure in document review")

        decision = input.decision or input.analysis.recommendation
        approved = decision in {"approve", "approved"} and input.analysis.risk_score < 80
        template = context.resources.get_text("document-review", "templates/report", "1.0")
        report = render_template(
            template,
            {
                "document_id": input.document_id,
                "mode": input.review_mode,
                "decision": decision,
                "risk_score": input.analysis.risk_score,
                "summary": input.analysis.summary,
                "issues": "\n".join(f"- {item}" for item in input.analysis.issues) or "None",
            },
        )
        artifact = await context.artifacts.write(
            report.encode("utf-8"),
            filename=f"review-{input.document_id}.md",
            content_type="text/markdown",
        )
        return ReviewOutput(
            approved=approved,
            risk_score=input.analysis.risk_score,
            summary=input.analysis.summary,
            issues=list(input.analysis.issues),
            decision=decision,
            report_artifact=artifact.model_dump(mode="json"),
        )
