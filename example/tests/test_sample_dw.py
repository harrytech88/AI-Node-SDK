# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

import json

import pytest
from dw_sdk.artifacts.store import LocalArtifactStore
from dw_sdk.config.schemas import ArtifactSettings, LLMSettings, MemorySettings
from dw_sdk.contracts.envelopes import ExecutionMetadata
from dw_sdk.evaluation.runner import EvaluationCase, run_graph_cases
from dw_sdk.execution.scope import AttemptScope, GraphServices
from dw_sdk.llm.service import LLMService
from dw_sdk.memory.store import InMemoryMemoryStore
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.runtime.concurrency import CancellationHandle, Deadline
from dw_sdk.testing.fakes import FakeToolInvoker, ScriptedLLMProvider
from langgraph.checkpoint.memory import InMemorySaver
from sample_dw.main import create_package


def analysis(**overrides):
    payload = {
        "summary": "Low risk",
        "risk_score": 10,
        "issues": [],
        "recommendation": "approve",
    }
    payload.update(overrides)
    return json.dumps(payload)


@pytest.fixture
async def sample_harness(tmp_path):
    package = create_package()
    settings = ArtifactSettings(base_dir=str(tmp_path / "artifacts"))
    llm = LLMService(
        ScriptedLLMProvider([analysis()] * 5),
        LLMSettings(enabled=True, model="mock", max_retries=0),
        telemetry=Telemetry(enabled=False),
    )
    tools = FakeToolInvoker(
        {
            "compliance.lookup": {"result": "pass"},
            "teams.send_message": {"message_id": "m1", "thread_id": "thread-1"},
        }
    )
    artifacts = LocalArtifactStore(settings)
    services = GraphServices(
        llm=llm,
        tools=tools,
        artifacts=artifacts,
        resources=package.resources,
        telemetry=Telemetry(enabled=False),
        config={},
        skills=package.skills,
        agents_md=package.agents_md,
        memory=InMemoryMemoryStore(),
        memory_settings=MemorySettings(enabled=True),
    )
    saver = InMemorySaver()
    compiled = {gid: spec.builder(services, saver) for gid, spec in package.graphs.items()}
    return package, services, compiled, artifacts


async def test_sample_package_loads_skills_and_agents_md():
    package = create_package()
    assert "product-advisor" in package.skills.names()
    assert package.skills.require("product-advisor").allowed_tools == ("catalog.search",)
    assert "Sample DW Agent Instructions" in package.agents_md.render()


async def test_sample_process_memory_graph(sample_harness):
    package, services, compiled, artifacts = sample_harness
    spec = package.graphs["process-memory"]
    case = EvaluationCase(
        id="memory-1",
        input={"customer_id": "c1", "note": "Customer prefers email contact."},
    )

    def config_factory(case, thread_id):
        scope = AttemptScope(
            execution=ExecutionMetadata(
                package_id=package.package_id,
                package_version=package.version,
                graph_id="process-memory",
                execution_id=thread_id,
                attempt_id="attempt-1",
            ),
            services=services,
            deadline=Deadline.after(30),
            cancellation=CancellationHandle(),
        )
        return {"configurable": {"thread_id": thread_id, "dw_scope": scope}}

    report = await run_graph_cases(
        compiled["process-memory"],
        [case],
        output_model=spec.output_model,
        config_factory=config_factory,
    )
    assert report.passed
    output = report.results[0].output
    assert output["scope"].startswith("execution:")
    assert "Customer prefers email contact." in output["memory"]


async def test_sample_package_has_two_graphs_and_resources(sample_package):
    assert len(sample_package.graphs) >= 2
    assert "document-review" in sample_package.graphs
    assert "employee-followup" in sample_package.graphs
    assert sample_package.resources.capability_ids() == [
        "document-review",
        "email-followup",
        "employee-followup",
        "order-support",
        "product-advisor",
    ]


async def test_sample_document_review_offline(sample_harness):
    package, services, compiled, artifacts = sample_harness
    ref = await artifacts.write(b"LOW_RISK agreement", filename="contract.txt")
    spec = package.graphs["document-review"]
    case = EvaluationCase(
        id="low-risk",
        input={"document_id": "doc-1", "review_mode": "standard"},
        expected={"approved": True, "risk_score": 10},
    )

    def config_factory(case, thread_id):
        scope = AttemptScope(
            execution=ExecutionMetadata(
                package_id=package.package_id,
                graph_id="document-review",
                execution_id=thread_id,
                attempt_id="attempt-1",
            ),
            services=services,
            deadline=Deadline.after(30),
            cancellation=CancellationHandle(),
            input_artifacts=[ref],
        )
        return {"configurable": {"thread_id": thread_id, "dw_scope": scope}}

    report = await run_graph_cases(
        compiled["document-review"],
        [case],
        output_model=spec.output_model,
        config_factory=config_factory,
    )
    assert report.passed == 1
    assert report.results[0].output["report_artifact"]["uri"].startswith("file://generated/")
