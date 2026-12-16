# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from dw_sdk import ToolCatalog, ToolSpec, run_agent_loop
from dw_sdk.config.schemas import LLMSettings
from dw_sdk.errors.base import TechnicalError
from dw_sdk.llm.service import LLMService, OpenAIProvider
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.testing import NodeTestHarness
from dw_sdk.testing.fakes import ScriptedLLMProvider
from pydantic import BaseModel


class CustomerLookup(BaseModel):
    customer_id: str


class SearchInput(BaseModel):
    query: str


def _llm_settings() -> LLMSettings:
    return LLMSettings(
        enabled=True,
        base_url="http://test.invalid/v1",
        model="test-model",
        max_retries=0,
    )


def test_tool_spec_validates_and_converts_to_openai_shape():
    spec = ToolSpec(
        name="crm.lookup",
        description="Look up a customer",
        input_model=CustomerLookup,
        side_effect=False,
    )
    assert spec.effective_llm_name == "crm_lookup"
    assert spec.validate_arguments({"customer_id": "c1"}) == {"customer_id": "c1"}
    tool = spec.to_openai_tool()
    assert tool["type"] == "function"
    assert tool["function"]["name"] == "crm_lookup"
    assert tool["function"]["parameters"]["properties"]["customer_id"]["type"] == "string"

    with pytest.raises(TechnicalError) as error:
        spec.validate_arguments({})
    assert error.value.code == "VALIDATION_ERROR"


def test_tool_spec_accepts_explicit_json_schema():
    spec = ToolSpec(
        name="kb.search",
        description="Search knowledge",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    )
    assert spec.validate_arguments({"query": "returns"}) == {"query": "returns"}
    with pytest.raises(TechnicalError):
        spec.validate_arguments({})
    assert spec.argument_schema()["required"] == ["query"]


def test_tool_catalog_resolves_names_and_rejects_duplicates():
    first = ToolSpec(name="crm.lookup", input_model=CustomerLookup)
    second = ToolSpec(name="kb.search", input_model=SearchInput)
    catalog = ToolCatalog([first, second])
    assert catalog.names() == ["crm.lookup", "kb.search"]
    assert catalog.llm_names() == ["crm_lookup", "kb_search"]
    assert catalog.resolve("crm_lookup") is first
    assert catalog.resolve("crm.lookup") is first
    assert catalog.select(["kb_search"]).names() == ["kb.search"]
    with pytest.raises(ValueError):
        ToolCatalog([ToolSpec(name="a.b"), ToolSpec(name="a_b")])


async def test_llm_service_tool_calling_uses_provider_tools():
    spec = ToolSpec(name="crm.lookup", input_model=CustomerLookup)
    provider = ScriptedLLMProvider(
        [
            {
                "tool_calls": [
                    {
                        "id": "call-1",
                        "name": "crm_lookup",
                        "arguments": {"customer_id": "c1"},
                    }
                ]
            }
        ]
    )
    service = LLMService(provider, _llm_settings(), telemetry=Telemetry(enabled=False))

    response = await service.generate("Find c1", tools=[spec], tool_choice="auto")
    assert response.tool_calls[0].name == "crm_lookup"
    assert response.tool_calls[0].arguments == {"customer_id": "c1"}
    assert provider.calls[0]["tool_choice"] == "auto"
    assert provider.calls[0]["tools"][0]["function"]["name"] == "crm_lookup"


async def test_openai_provider_parses_tool_calls_and_sends_tools():
    completion = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content="",
                    tool_calls=[
                        SimpleNamespace(
                            id="call-9",
                            function=SimpleNamespace(
                                name="crm_lookup",
                                arguments='{"customer_id": "c1"}',
                            ),
                        )
                    ],
                ),
                finish_reason="tool_calls",
            )
        ],
        usage=None,
        model="test-model",
        id="completion-1",
        system_fingerprint=None,
    )
    captured: dict[str, Any] = {}

    async def create(**kwargs: Any):
        captured.update(kwargs)
        return completion

    provider = OpenAIProvider(_llm_settings())
    provider._client = SimpleNamespace(  # type: ignore[assignment]
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )

    result = await provider.chat(
        [{"role": "user", "content": "Find c1"}],
        model="test-model",
        temperature=0.0,
        max_tokens=100,
        response_format=None,
        timeout=5.0,
        tools=[{"type": "function", "function": {"name": "crm_lookup"}}],
        tool_choice="auto",
    )
    assert result.tool_calls[0].name == "crm_lookup"
    assert result.tool_calls[0].arguments == {"customer_id": "c1"}
    assert captured["tools"][0]["function"]["name"] == "crm_lookup"
    assert captured["tool_choice"] == "auto"


async def test_agent_loop_calls_tool_and_returns_final_answer():
    spec = ToolSpec(name="crm.lookup", input_model=CustomerLookup)
    with NodeTestHarness(
        execution_id="exec-agent",
        llm_responses=[
            {
                "tool_calls": [
                    {
                        "id": "call-1",
                        "name": "crm_lookup",
                        "arguments": {"customer_id": "c1"},
                    }
                ]
            },
            "Customer c1 is active.",
        ],
        tools={"crm.lookup": {"status": "active"}},
    ) as harness:
        context = harness.make_scope().context_for("agent")
        result = await run_agent_loop(
            context=context,
            catalog=ToolCatalog([spec]),
            messages="Check customer c1",
        )

    assert result.text == "Customer c1 is active."
    assert result.steps == 2
    assert result.tool_calls[0].tool == "crm.lookup"
    assert result.tool_calls[0].content == {"status": "active"}
    assert harness.tools.calls == [
        ("crm.lookup", {"customer_id": "c1"}, "exec-agent:agent:agent:1:0:crm.lookup")
    ]
    assert harness.provider is not None
    assert harness.provider.calls[0]["tools"][0]["function"]["name"] == "crm_lookup"
    assert any(message.get("role") == "tool" for message in result.messages)
    assert result.messages[-1] == {
        "role": "assistant",
        "content": "Customer c1 is active.",
    }


async def test_agent_loop_can_return_tool_errors_to_model():
    spec = ToolSpec(name="crm.lookup", input_model=CustomerLookup)
    with NodeTestHarness(
        llm_responses=[
            {
                "tool_calls": [
                    {
                        "id": "call-1",
                        "name": "crm_lookup",
                        "arguments": {},
                    }
                ]
            },
            "I could not validate the input.",
        ],
        tools={"crm.lookup": {"status": "active"}},
    ) as harness:
        context = harness.make_scope().context_for("agent")
        result = await run_agent_loop(
            context=context,
            catalog=ToolCatalog([spec]),
            messages="Check",
            tool_error_mode="return",
        )

    assert result.text == "I could not validate the input."
    assert result.tool_calls[0].error is not None
    assert result.tool_calls[0].error["code"] == "VALIDATION_ERROR"
    assert harness.tools.calls == []


async def test_agent_loop_can_return_unknown_tool_error():
    with NodeTestHarness(
        llm_responses=[
            {
                "tool_calls": [
                    {
                        "id": "call-1",
                        "name": "unknown_tool",
                        "arguments": {},
                    }
                ]
            },
            "I will answer directly.",
        ],
    ) as harness:
        context = harness.make_scope().context_for("agent")
        result = await run_agent_loop(
            context=context,
            catalog=ToolCatalog(),
            messages="Hello",
            tool_error_mode="return",
        )
    assert result.text == "I will answer directly."
    assert result.tool_calls[0].error is not None
    assert result.tool_calls[0].error["code"] == "TOOL_ERROR"


async def test_agent_loop_raises_on_validation_and_max_steps():
    spec = ToolSpec(name="crm.lookup", input_model=CustomerLookup)
    with NodeTestHarness(
        llm_responses=[
            {
                "tool_calls": [
                    {
                        "id": "call-1",
                        "name": "crm_lookup",
                        "arguments": {},
                    }
                ]
            }
        ],
        tools={"crm.lookup": {"status": "active"}},
    ) as harness:
        context = harness.make_scope().context_for("agent")
        with pytest.raises(TechnicalError) as error:
            await run_agent_loop(
                context=context,
                catalog=ToolCatalog([spec]),
                messages="Check",
            )
        assert error.value.code == "VALIDATION_ERROR"

    with NodeTestHarness(
        llm_responses=[
            {
                "tool_calls": [
                    {
                        "id": "call-1",
                        "name": "crm_lookup",
                        "arguments": {"customer_id": "c1"},
                    }
                ]
            }
        ],
        tools={"crm.lookup": {"status": "active"}},
    ) as harness:
        context = harness.make_scope().context_for("agent")
        with pytest.raises(TechnicalError) as error:
            await run_agent_loop(
                context=context,
                catalog=ToolCatalog([spec]),
                messages="Check",
                max_steps=1,
            )
        assert error.value.code == "AGENT_MAX_STEPS"
