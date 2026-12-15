# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Test doubles and helpers for DW package authors."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from dw_sdk.llm.service import LLMProvider, LLMService, ProviderResponse
from dw_sdk.mcp.client import ToolInvoker, ToolResult
from dw_sdk.observability.telemetry import Telemetry


class ScriptedLLMProvider(LLMProvider):
    """Deterministic provider for unit tests and offline evaluation."""

    def __init__(self, responses: Sequence[str]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def chat(
        self,
        messages,
        *,
        model,
        temperature,
        max_tokens,
        response_format,
        timeout,
    ) -> ProviderResponse:
        self.calls.append(
            {
                "messages": list(messages),
                "model": model,
                "response_format": response_format,
            }
        )
        if not self._responses:
            raise RuntimeError("ScriptedLLMProvider has no responses left")
        text = self._responses.pop(0)
        return ProviderResponse(
            text=text,
            model=model,
            finish_reason="stop",
            usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        )

    async def stream(self, messages, *, model, temperature, max_tokens, timeout):
        if not self._responses:
            raise RuntimeError("ScriptedLLMProvider has no responses left")
        text = self._responses.pop(0)
        for token in text.split():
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


def fake_llm(responses: Sequence[str], *, enabled: bool = True) -> LLMService:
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
