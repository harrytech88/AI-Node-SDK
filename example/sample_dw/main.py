# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Sample DW package entry point.

The dispatch mapping is package-owned and explicit. There is no SDK registry.
"""

from __future__ import annotations

from pathlib import Path

from dw_sdk.contracts.envelopes import ArtifactRef, ResumeMode
from dw_sdk.package import DWPackage, GraphSpec, ResourceRef
from dw_sdk.resources.manifest import PackageResourceResolver
from dw_sdk.skills import load_agents_md, load_skills

from sample_dw.graphs import (
    AdvisorInput,
    AdvisorOutput,
    EmailFollowupInput,
    EmailFollowupOutput,
    FailureInput,
    FailureOutput,
    FollowupInput,
    FollowupOutput,
    OrderSupportInput,
    OrderSupportOutput,
    ProcessMemoryInput,
    ProcessMemoryOutput,
    ReviewInput,
    ReviewOutput,
    build_document_review,
    build_email_followup,
    build_employee_followup,
    build_failure_demo,
    build_order_support,
    build_process_memory,
    build_product_advisor,
)
from sample_dw.version import PACKAGE_ID, PACKAGE_VERSION


def create_package() -> DWPackage:
    root = Path(__file__).parent
    resolver = PackageResourceResolver(root / "resources")
    resolver.load_all()
    graphs = {
        "document-review": GraphSpec(
            graph_id="document-review",
            builder=build_document_review,
            input_model=ReviewInput,
            output_model=ReviewOutput,
            description="Load a document, analyze it with an LLM and optional MCP policy, "
            "pause for human review, then write a final report artifact.",
            allowed_resume_modes=frozenset({ResumeMode.EVENT, ResumeMode.FLOWABLE}),
            output_schema_resource=ResourceRef(
                "document-review", "schemas/review_output", "1.0"
            ),
            artifact_extractor=lambda output: [
                ArtifactRef.model_validate(output["report_artifact"])
            ]
            if output.get("report_artifact")
            else [],
        ),
        "employee-followup": GraphSpec(
            graph_id="employee-followup",
            builder=build_employee_followup,
            input_model=FollowupInput,
            output_model=FollowupOutput,
            description="Send an employee message, suspend durably, then resume from an "
            "authenticated event or a Flowable External Task.",
            allowed_resume_modes=frozenset({ResumeMode.EVENT, ResumeMode.FLOWABLE}),
        ),
        "email-followup": GraphSpec(
            graph_id="email-followup",
            builder=build_email_followup,
            input_model=EmailFollowupInput,
            output_model=EmailFollowupOutput,
            description="Send an email, suspend durably, then resume from an authenticated "
            "email.reply.received event.",
            allowed_resume_modes=frozenset({ResumeMode.EVENT, ResumeMode.FLOWABLE}),
        ),
        "order-support": GraphSpec(
            graph_id="order-support",
            builder=build_order_support,
            input_model=OrderSupportInput,
            output_model=OrderSupportOutput,
            description="Answer an order question using an external business DB and "
            "knowledge-base RAG, then send the cited answer to the customer in chat.",
            allowed_resume_modes=frozenset({ResumeMode.EVENT, ResumeMode.FLOWABLE}),
        ),
        "product-advisor": GraphSpec(
            graph_id="product-advisor",
            builder=build_product_advisor,
            input_model=AdvisorInput,
            output_model=AdvisorOutput,
            description="Agentic product consultation: classify, search catalog, reason, "
            "self-judge, refine once, ask the customer for a reason in chat, then final judge.",
            allowed_resume_modes=frozenset({ResumeMode.EVENT, ResumeMode.FLOWABLE}),
        ),
        "process-memory": GraphSpec(
            graph_id="process-memory",
            builder=build_process_memory,
            input_model=ProcessMemoryInput,
            output_model=ProcessMemoryOutput,
            description="Remember a fact and recall it through process-scoped memory.",
            allowed_resume_modes=frozenset({ResumeMode.FLOWABLE}),
        ),
        "failure-demo": GraphSpec(
            graph_id="failure-demo",
            builder=build_failure_demo,
            input_model=FailureInput,
            output_model=FailureOutput,
            description="Deterministic success/business/technical outcomes for mapping tests.",
            allowed_resume_modes=frozenset({ResumeMode.EVENT, ResumeMode.FLOWABLE}),
        ),
    }
    return DWPackage(
        package_id=PACKAGE_ID,
        version=PACKAGE_VERSION,
        api_version="dw-sdk/v1",
        requires_sdk=">=1.0,<2.0",
        graphs=graphs,
        resources=resolver,
        description="Digital Worker SDK sample package",
        skills=load_skills(root),
        agents_md=load_agents_md(root),
    )
