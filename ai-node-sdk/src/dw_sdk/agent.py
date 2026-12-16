# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Agentic tool-calling loop helper built on NodeContext and ToolSpec."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

from dw_sdk.errors.base import (
    ErrorCategory,
    TechnicalError,
    normalize_exception,
    tool_error,
)
from dw_sdk.llm.service import LLMResponse, ToolCall
from dw_sdk.node.base import NodeContext
from dw_sdk.tools import ToolCatalog, ToolSpec


class ToolExecution(BaseModel):
    """Record of one tool call made by the agent loop."""

    tool_call_id: str
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    content: Any = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    error: dict[str, Any] | None = None
    duration_ms: float | None = None


class AgentLoopResult(BaseModel):
    """Final answer plus the tool-call transcript."""

    text: str
    steps: int
    tool_calls: list[ToolExecution] = Field(default_factory=list)
    messages: list[dict[str, Any]] = Field(default_factory=list)


def _normalize_history(
    messages: Sequence[Mapping[str, Any]] | str,
) -> list[dict[str, Any]]:
    if isinstance(messages, str):
        return [{"role": "user", "content": messages}]
    return [dict(message) for message in messages]


def _assistant_tool_message(
    response: LLMResponse,
    calls: list[tuple[ToolCall, str]],
) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": response.text or "",
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": json.dumps(
                        call.arguments, ensure_ascii=False, separators=(",", ":"), default=str
                    ),
                },
            }
            for call, call_id in calls
        ],
    }


async def run_agent_loop(
    *,
    context: NodeContext,
    catalog: ToolCatalog | Sequence[ToolSpec],
    messages: Sequence[Mapping[str, Any]] | str,
    max_steps: int = 6,
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    tool_choice: str | dict[str, Any] | None = None,
    operation_prefix: str = "agent",
    tool_error_mode: Literal["raise", "return"] = "raise",
) -> AgentLoopResult:
    """Run an LLM tool-calling loop inside one Node.

    The model receives the tools declared by ``catalog``, may call zero or more
    tools per step, and the loop stops when the model returns a response without
    tool calls. Tool calls go through ``NodeContext.call_tool()``, preserving
    cancellation fencing, deadlines, tracing, retry normalization and a stable
    per-step idempotency key.

    Args:
        context: Current NodeContext.
        catalog: Package-local ToolCatalog or sequence of ToolSpec objects.
        messages: Initial conversation (or a single user message string).
        max_steps: Maximum number of LLM turns before failing.
        model/temperature/max_tokens: Optional LLM overrides.
        tool_choice: Optional provider tool-choice value (for example ``"auto"``).
        operation_prefix: Prefix for per-call idempotency operations.
        tool_error_mode: ``"raise"`` aborts on tool/validation errors; ``"return"``
            sends the safe error info back to the model as a tool result.

    Raises:
        TechnicalError: On tool/validation failure (when ``tool_error_mode`` is
            ``"raise"``) or when ``max_steps`` is exceeded (``AGENT_MAX_STEPS``).
    """

    if max_steps < 1:
        raise ValueError("max_steps must be >= 1")
    if tool_error_mode not in {"raise", "return"}:
        raise ValueError("tool_error_mode must be 'raise' or 'return'")

    tool_catalog = catalog if isinstance(catalog, ToolCatalog) else ToolCatalog(catalog)
    tools = tool_catalog.openai_tools() or None
    history = _normalize_history(messages)
    executions: list[ToolExecution] = []
    used_call_ids: set[str] = set()

    for step in range(1, max_steps + 1):
        context.check_active()
        response = await context.llm.generate(
            history,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=context.deadline.remaining(),
            tools=tools,
            tool_choice=tool_choice if tools is not None else None,
        )
        if not response.tool_calls:
            final_text = response.text
            history.append({"role": "assistant", "content": final_text})
            return AgentLoopResult(
                text=final_text,
                steps=step,
                tool_calls=executions,
                messages=history,
            )

        normalized_calls: list[tuple[ToolCall, str]] = []
        for index, tool_call in enumerate(response.tool_calls):
            call_id = tool_call.id.strip() if tool_call.id else ""
            if not call_id or call_id in used_call_ids:
                call_id = f"call-{step}-{index}"
                suffix = 0
                while call_id in used_call_ids:
                    suffix += 1
                    call_id = f"call-{step}-{index}-{suffix}"
            used_call_ids.add(call_id)
            normalized_calls.append((tool_call, call_id))
        history.append(_assistant_tool_message(response, normalized_calls))

        for index, (tool_call, call_id) in enumerate(normalized_calls):
            context.check_active()
            started = time.perf_counter()
            spec = tool_catalog.resolve(tool_call.name)
            raw_arguments = dict(tool_call.arguments or {})
            tool_name = spec.name if spec is not None else tool_call.name
            content: Any = None
            metadata: dict[str, Any] = {}
            error_info: dict[str, Any] | None = None
            try:
                if spec is None:
                    raise tool_error(
                        "Tool is not declared or authorized for this agent.",
                        tool=tool_call.name,
                    )
                validated = spec.validate_arguments(raw_arguments)
                result = await context.call_tool(
                    spec.name,
                    validated,
                    operation=f"{operation_prefix}:{step}:{index}:{spec.name}",
                )
                content = result.content
                metadata = dict(result.metadata)
                raw_arguments = validated
            except Exception as exc:
                error: TechnicalError = (
                    exc
                    if isinstance(exc, TechnicalError)
                    else normalize_exception(exc, operation=f"agent.tool.{tool_name}")
                )
                if tool_error_mode == "raise":
                    if error is exc:
                        raise
                    raise error from exc
                error_info = error.to_error_info().model_dump(mode="json")
            duration_ms = (time.perf_counter() - started) * 1000.0
            executions.append(
                ToolExecution(
                    tool_call_id=call_id,
                    tool=tool_name,
                    arguments=raw_arguments,
                    content=content,
                    metadata=metadata,
                    error=error_info,
                    duration_ms=duration_ms,
                )
            )
            tool_message_payload = (
                {"error": error_info} if error_info is not None else content
            )
            history.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": json.dumps(
                        tool_message_payload,
                        ensure_ascii=False,
                        default=str,
                    ),
                }
            )

    raise TechnicalError(
        ErrorCategory.EXECUTION,
        "Agent loop exceeded max_steps.",
        details={"max_steps": max_steps},
        retryable=False,
        code="AGENT_MAX_STEPS",
    )
