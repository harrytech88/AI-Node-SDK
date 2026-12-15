# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from dw_sdk import BaseNode, NodeContext
from dw_sdk.contracts.envelopes import ArtifactRef
from dw_sdk.errors.base import TechnicalError
from dw_sdk.resources.manifest import PackageResourceResolver
from dw_sdk.testing import NodeTestHarness
from pydantic import BaseModel, Field


class Question(BaseModel):
    customer_id: str
    text: str


class Answer(BaseModel):
    answer: str
    confidence: float = Field(ge=0, le=1)
    artifact: dict


class AnswerNode(BaseNode[Question, Answer]):
    node_id = "ai-answer"
    input_schema = Question
    output_schema = Answer

    async def execute(self, input: Question, context: NodeContext) -> Answer:
        context.check_active()
        prompt = context.resources.get_text("demo", "prompts/system", "1.0")
        structured = await context.llm.generate_structured(
            [
                {"role": "system", "content": prompt},
                {"role": "user", "content": input.text},
            ],
            AnswerWithoutArtifact,
            timeout=context.deadline.remaining(),
        )
        tool_result = await context.call_tool(
            "crm.lookup",
            {"customer_id": input.customer_id},
            operation="lookup",
        )
        payload = f"{tool_result.content['status']}:{structured.value.answer}"
        artifact = await context.artifacts.write(
            payload.encode("utf-8"),
            filename="answer.txt",
            content_type="text/plain",
        )
        return Answer(
            answer=structured.value.answer,
            confidence=structured.value.confidence,
            artifact=artifact.model_dump(mode="json"),
        )


class AnswerWithoutArtifact(BaseModel):
    answer: str
    confidence: float = Field(ge=0, le=1)


class DisabledAiNode(BaseNode[dict, dict]):
    node_id = "disabled-ai"

    async def execute(self, input: dict, context: NodeContext) -> dict:
        response = await context.llm.generate("hello")
        return {"text": response.text}


def make_resources(tmp_path: Path) -> PackageResourceResolver:
    capability = tmp_path / "resources" / "demo"
    (capability / "prompts").mkdir(parents=True)
    prompt = capability / "prompts" / "system.md"
    prompt.write_text("Be concise.", encoding="utf-8")
    digest = hashlib.sha256(prompt.read_bytes()).hexdigest()
    (capability / "manifest.yaml").write_text(
        "apiVersion: dw-sdk/v1\n"
        "kind: Capability\n"
        "metadata:\n"
        "  id: demo\n"
        "resources:\n"
        "  prompts/system:\n"
        "    path: prompts/system.md\n"
        '    version: "1.0"\n'
        f"    sha256: {digest}\n"
        "    media_type: text/markdown\n",
        encoding="utf-8",
    )
    resolver = PackageResourceResolver(tmp_path / "resources")
    resolver.load_all()
    return resolver


async def test_harness_runs_ai_node_with_fakes(tmp_path: Path) -> None:
    harness = NodeTestHarness(
        resources=make_resources(tmp_path),
        artifacts_dir=tmp_path / "artifacts",
        llm_responses=[json.dumps({"answer": "ok", "confidence": 0.9})],
        tools={"crm.lookup": {"status": "active"}},
        execution_id="exec-node-1",
        attempt_id="attempt-1",
    )
    with harness:
        result = await harness.run(
            AnswerNode,
            {"customer_id": "c1", "text": "What is my status?"},
        )

        assert result["answer"] == "ok"
        assert result["confidence"] == 0.9
        assert result["artifact"]["uri"].startswith("file://generated/")
        assert harness.provider is not None
        assert harness.provider.calls[0]["messages"][0] == {
            "role": "system",
            "content": "Be concise.",
        }
        assert harness.tools.calls == [
            ("crm.lookup", {"customer_id": "c1"}, "exec-node-1:ai-answer:lookup")
        ]
        ref = ArtifactRef.model_validate(result["artifact"])
        assert await harness.artifacts.read(ref) == b"active:ok"


async def test_harness_disables_llm_and_tools_by_default() -> None:
    harness = NodeTestHarness()
    with harness:
        with pytest.raises(TechnicalError) as error:
            await harness.run(DisabledAiNode(), {})
        assert error.value.code == "LLM_ERROR"

        with pytest.raises(TechnicalError) as tool_error:
            await harness.make_scope().context_for("tool-node").call_tool("crm.lookup", {})
        assert tool_error.value.code == "TOOL_UNAUTHORIZED"


async def test_harness_can_override_execution_scope(tmp_path: Path) -> None:
    harness = NodeTestHarness(resources=make_resources(tmp_path))
    with harness:
        scope = harness.make_scope(
            execution_id="custom-exec",
            attempt_id="custom-attempt",
            graph_id="custom-graph",
        )
        assert scope.execution.execution_id == "custom-exec"
        assert scope.execution.attempt_id == "custom-attempt"
        assert scope.execution.graph_id == "custom-graph"
