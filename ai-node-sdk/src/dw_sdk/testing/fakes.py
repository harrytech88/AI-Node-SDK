# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Test doubles and helpers for DW package authors."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from dw_sdk.llm.service import (
    LLMProvider,
    LLMResponse,
    LLMService,
    ProviderResponse,
    ToolCall,
)
from dw_sdk.mcp.client import ToolInvoker, ToolResult
from dw_sdk.observability.telemetry import Telemetry


class ScriptedLLMProvider(LLMProvider):
    """Deterministic provider for unit tests and offline evaluation.

    Each response item can be a string (text), a mapping such as
    ``{"text": "...", "tool_calls": [...]}``, a ``ToolCall``, a sequence of
    ``ToolCall`` objects, or an ``LLMResponse``/``ProviderResponse``.
    """

    def __init__(self, responses: Sequence[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    @staticmethod
    def _to_provider_response(item: Any, model: str) -> ProviderResponse:
        if isinstance(item, ProviderResponse):
            return item
        if isinstance(item, LLMResponse):
            return ProviderResponse(
                text=item.text,
                model=item.model or model,
                finish_reason=item.finish_reason,
                usage=item.usage.model_dump(),
                metadata=dict(item.metadata),
                tool_calls=list(item.tool_calls),
            )
        default_usage = {
            "prompt_tokens": 1,
            "completion_tokens": 1,
            "total_tokens": 2,
        }
        if isinstance(item, str):
            return ProviderResponse(text=item, model=model, usage=dict(default_usage))
        if isinstance(item, ToolCall):
            return ProviderResponse(
                text="",
                model=model,
                usage=dict(default_usage),
                tool_calls=[item],
            )
        if isinstance(item, Mapping):
            raw_calls = item.get("tool_calls") or []
            tool_calls = [
                call
                if isinstance(call, ToolCall)
                else ToolCall.model_validate(call)
                for call in raw_calls
            ]
            return ProviderResponse(
                text=str(item.get("text") or ""),
                model=str(item.get("model") or model),
                finish_reason=item.get("finish_reason"),
                usage=dict(default_usage),
                tool_calls=tool_calls,
            )
        if isinstance(item, Sequence) and not isinstance(item, (str, bytes, bytearray)):
            return ProviderResponse(
                text="",
                model=model,
                usage=dict(default_usage),
                tool_calls=[
                    call
                    if isinstance(call, ToolCall)
                    else ToolCall.model_validate(call)
                    for call in item
                ],
            )
        raise TypeError(f"Unsupported scripted LLM response: {type(item).__name__}")

    async def chat(
        self,
        messages,
        *,
        model,
        temperature,
        max_tokens,
        response_format,
        timeout,
        tools=None,
        tool_choice=None,
    ) -> ProviderResponse:
        self.calls.append(
            {
                "messages": list(messages),
                "model": model,
                "response_format": response_format,
                "tools": list(tools or []),
                "tool_choice": tool_choice,
            }
        )
        if not self._responses:
            raise RuntimeError("ScriptedLLMProvider has no responses left")
        return self._to_provider_response(self._responses.pop(0), model)

    async def stream(self, messages, *, model, temperature, max_tokens, timeout):
        if not self._responses:
            raise RuntimeError("ScriptedLLMProvider has no responses left")
        item = self._responses.pop(0)
        response = self._to_provider_response(item, model)
        for token in response.text.split():
            yield token + " "

    async def close(self) -> None:
        return None


class FakeToolInvoker(ToolInvoker):
    def __init__(self, results: dict[str, Any] | None = None) -> None:
        self.results = results or {}
        self.calls: list[tuple[str, dict[str, Any], str | None]] = []

    async def invoke(
        self,
        tool: str,
        arguments: dict[str, Any],
        *,
        idempotency_key: str | None = None,
        timeout: float | None = None,
    ) -> ToolResult:
        self.calls.append((tool, dict(arguments), idempotency_key))
        if tool not in self.results:
            from dw_sdk.errors.base import ErrorCategory, TechnicalError

            raise TechnicalError(
                ErrorCategory.TOOL,
                "Tool is not authorized in this test double.",
                details={"tool": tool},
                retryable=False,
                code="TOOL_UNAUTHORIZED",
            )
        value = self.results[tool]
        if callable(value):
            value = value(arguments)
        return ToolResult(content=value)


def fake_llm(responses: Sequence[Any], *, enabled: bool = True) -> LLMService:
    from dw_sdk.config.schemas import LLMSettings

    return LLMService(
        ScriptedLLMProvider(responses),
        LLMSettings(
            enabled=enabled,
            base_url="http://test.invalid/v1",
            model="test-model",
            max_retries=0,
        ),
        telemetry=Telemetry(enabled=False),
    )


def fake_tools(results: dict[str, Any] | None = None) -> FakeToolInvoker:
    return FakeToolInvoker(results)
