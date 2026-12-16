# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Provider-neutral LLM contract and OpenAI-compatible adapter."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, Field

from dw_sdk.config.schemas import LLMSettings
from dw_sdk.errors.base import TechnicalError, llm_error, normalize_exception, redact_mapping
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.observability.tracing import TraceRecorder
from dw_sdk.tools import ToolSpec

TModel = TypeVar("TModel", bound=BaseModel)
Message = dict[str, Any]


class LLMUsage(BaseModel):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class ToolCall(BaseModel):
    id: str = ""
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class LLMResponse(BaseModel):
    text: str
    model: str
    finish_reason: str | None = None
    usage: LLMUsage = Field(default_factory=LLMUsage)
    latency_ms: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    tool_calls: list[ToolCall] = Field(default_factory=list)


class StructuredResponse(BaseModel):
    value: Any
    response: LLMResponse


@dataclass
class ProviderResponse:
    text: str
    model: str
    finish_reason: str | None = None
    usage: dict[str, int | None] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMProvider(Protocol):
    async def chat(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float,
        max_tokens: int,
        response_format: dict[str, Any] | None,
        timeout: float | None,
        tools: Sequence[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
    ) -> ProviderResponse: ...

    def stream(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float,
        max_tokens: int,
        timeout: float | None,
    ) -> AsyncIterator[str]: ...

    async def close(self) -> None: ...


class OpenAIProvider:
    """OpenAI Python SDK against any OpenAI-compatible gateway."""

    def __init__(self, settings: LLMSettings) -> None:
        from openai import AsyncOpenAI

        api_key = settings.api_key.get_secret_value() if settings.api_key else "not-set"
        kwargs: dict[str, Any] = {
            "api_key": api_key,
            "base_url": settings.base_url,
            "timeout": settings.timeout_seconds,
            "max_retries": 0,
        }
        if settings.organization:
            kwargs["organization"] = settings.organization
        self._client = AsyncOpenAI(**kwargs)
        self._settings = settings

    async def chat(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float,
        max_tokens: int,
        response_format: dict[str, Any] | None,
        timeout: float | None,
        tools: Sequence[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
    ) -> ProviderResponse:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": list(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format is not None:
            kwargs["response_format"] = response_format
        if tools is not None:
            kwargs["tools"] = list(tools)
            if tool_choice is not None:
                kwargs["tool_choice"] = tool_choice
        if timeout is not None:
            kwargs["timeout"] = timeout
        completion = await self._client.chat.completions.create(**kwargs)
        choice = completion.choices[0]
        usage = completion.usage
        tool_calls: list[ToolCall] = []
        for index, raw in enumerate(getattr(choice.message, "tool_calls", None) or []):
            function = getattr(raw, "function", None)
            name = str(
                getattr(function, "name", None)
                or getattr(raw, "name", None)
                or ""
            )
            if not name:
                raise llm_error(
                    "Provider returned a tool call without a name",
                    retryable=True,
                )
            raw_arguments = getattr(function, "arguments", None)
            if raw_arguments is None:
                raw_arguments = getattr(raw, "arguments", "{}")
            if isinstance(raw_arguments, str):
                try:
                    parsed = json.loads(raw_arguments or "{}")
                except json.JSONDecodeError as exc:
                    raise llm_error(
                        "Provider returned tool arguments that are not valid JSON",
                        retryable=True,
                        tool=name,
                    ) from exc
            elif isinstance(raw_arguments, Mapping):
                parsed = dict(raw_arguments)
            else:
                parsed = {}
            if not isinstance(parsed, dict):
                raise llm_error(
                    "Provider returned tool arguments that are not a JSON object",
                    retryable=True,
                    tool=name,
                )
            tool_calls.append(
                ToolCall(
                    id=str(getattr(raw, "id", None) or f"call-{index}"),
                    name=name,
                    arguments=parsed,
                )
            )
        return ProviderResponse(
            text=choice.message.content or "",
            model=completion.model or model,
            finish_reason=choice.finish_reason,
            usage={
                "prompt_tokens": getattr(usage, "prompt_tokens", None),
                "completion_tokens": getattr(usage, "completion_tokens", None),
                "total_tokens": getattr(usage, "total_tokens", None),
            }
            if usage
            else {},
            metadata={
                key: value
                for key, value in {
                    "id": getattr(completion, "id", None),
                    "system_fingerprint": getattr(completion, "system_fingerprint", None),
                }.items()
                if value is not None
            },
            tool_calls=tool_calls,
        )

    async def stream(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float,
        max_tokens: int,
        timeout: float | None,
    ) -> AsyncIterator[str]:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": list(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if timeout is not None:
            kwargs["timeout"] = timeout
        stream = await self._client.chat.completions.create(**kwargs)
        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content

    async def close(self) -> None:
        await self._client.close()


class LLMService:
    """Stable developer API: text, structured output, streaming, telemetry."""

    def __init__(
        self,
        provider: LLMProvider | None,
        settings: LLMSettings,
        *,
        telemetry: Telemetry | None = None,
    ) -> None:
        self._provider = provider
        self._settings = settings
        self._telemetry = telemetry or Telemetry(enabled=False)

    def _check_enabled(self) -> None:
        if not self._settings.enabled or self._provider is None:
            raise llm_error("LLM access is not configured", retryable=False)

    async def generate(
        self,
        messages: Sequence[Message] | str,
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
        metadata: dict[str, Any] | None = None,
        tools: Sequence[ToolSpec | Mapping[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
    ) -> LLMResponse:
        self._check_enabled()
        normalized = self._normalize_messages(messages)
        normalized_tools = self._normalize_tools(tools)
        model_name = model or self._settings.model
        deadline = min(self._settings.timeout_seconds, timeout) if timeout else self._settings.timeout_seconds
        started = time.perf_counter()
        with self._telemetry.span(
            "llm.generate",
            {
                "llm.model": model_name,
                "llm.provider": "openai-compatible",
                "dw.request_kind": "text",
            },
        ):
            attempt = 0
            while True:
                try:
                    chat_kwargs: dict[str, Any] = {
                        "model": model_name,
                        "temperature": self._settings.temperature if temperature is None else temperature,
                        "max_tokens": self._settings.max_tokens if max_tokens is None else max_tokens,
                        "response_format": None,
                        "timeout": deadline,
                    }
                    if normalized_tools is not None:
                        chat_kwargs["tools"] = normalized_tools
                        if tool_choice is not None:
                            chat_kwargs["tool_choice"] = tool_choice
                    provider_response = await self._provider.chat(  # type: ignore[union-attr]
                        normalized,
                        **chat_kwargs,
                    )
                    response = LLMResponse(
                        text=provider_response.text,
                        model=provider_response.model,
                        finish_reason=provider_response.finish_reason,
                        usage=LLMUsage(**provider_response.usage),
                        latency_ms=(time.perf_counter() - started) * 1000.0,
                        metadata=redact_mapping(dict(provider_response.metadata or {})),
                        tool_calls=list(provider_response.tool_calls),
                    )
                    self._telemetry.record_histogram(
                        "llm.request.duration",
                        response.latency_ms or 0.0,
                        {"llm.model": model_name, "llm.outcome": "success"},
                    )
                    return response
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    error = normalize_exception(exc, operation="llm.generate")
                    attempt += 1
                    if not error.retryable or attempt > self._settings.max_retries:
                        self._telemetry.increment(
                            "llm.request.errors",
                            attributes={"llm.model": model_name, "error.code": error.code},
                        )
                        raise error from exc
                    await asyncio.sleep(min(4.0, 0.5 * (2 ** (attempt - 1))))

    async def generate_structured(
        self,
        messages: Sequence[Message] | str,
        schema: type[TModel],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> StructuredResponse:
        self._check_enabled()
        normalized = self._normalize_messages(messages)
        schema_json = json.dumps(schema.model_json_schema(), separators=(",", ":"))
        normalized = [
            *normalized,
            {
                "role": "system",
                "content": (
                    "Return only a valid JSON object matching this JSON Schema. "
                    "Do not wrap it in markdown.\n" + schema_json
                ),
            },
        ]
        model_name = model or self._settings.model
        deadline = min(self._settings.timeout_seconds, timeout) if timeout else self._settings.timeout_seconds
        started = time.perf_counter()
        with self._telemetry.span(
            "llm.generate_structured",
            {
                "llm.model": model_name,
                "llm.provider": "openai-compatible",
                "dw.request_kind": "structured",
                "dw.schema": schema.__name__,
            },
        ):
            attempt = 0
            while True:
                try:
                    if self._settings.structured_mode == "json_schema":
                        response_format: dict[str, Any] = {
                            "type": "json_schema",
                            "json_schema": {
                                "name": schema.__name__,
                                "strict": True,
                                "schema": schema.model_json_schema(),
                            },
                        }
                    else:
                        response_format = {"type": "json_object"}
                    provider_response = await self._provider.chat(  # type: ignore[union-attr]
                        normalized,
                        model=model_name,
                        temperature=self._settings.temperature if temperature is None else temperature,
                        max_tokens=self._settings.max_tokens if max_tokens is None else max_tokens,
                        response_format=response_format,
                        timeout=deadline,
                    )
                    response = LLMResponse(
                        text=provider_response.text,
                        model=provider_response.model,
                        finish_reason=provider_response.finish_reason,
                        usage=LLMUsage(**provider_response.usage),
                        latency_ms=(time.perf_counter() - started) * 1000.0,
                        metadata=redact_mapping(dict(provider_response.metadata or {})),
                    )
                    value = schema.model_validate_json(provider_response.text)
                    return StructuredResponse(value=value, response=response)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    # Includes invalid JSON / schema mismatch: retry a bounded number
                    # of times because model output is non-deterministic.
                    attempt += 1
                    if attempt > self._settings.max_retries:
                        if isinstance(exc, TechnicalError):
                            raise
                        error = llm_error(
                            "The model did not return valid structured output.",
                            retryable=True,
                            schema=schema.__name__,
                            exception_type=type(exc).__name__,
                        )
                        self._telemetry.increment(
                            "llm.request.errors",
                            attributes={"llm.model": model_name, "error.code": error.code},
                        )
                        raise error from exc
                    await asyncio.sleep(min(4.0, 0.5 * (2 ** (attempt - 1))))

    async def stream(
        self,
        messages: Sequence[Message] | str,
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
    ) -> AsyncIterator[str]:
        self._check_enabled()
        normalized = self._normalize_messages(messages)
        model_name = model or self._settings.model
        deadline = min(self._settings.timeout_seconds, timeout) if timeout else self._settings.timeout_seconds
        with self._telemetry.span(
            "llm.stream",
            {"llm.model": model_name, "llm.provider": "openai-compatible"},
        ):
            try:
                async for chunk in self._provider.stream(  # type: ignore[union-attr]
                    normalized,
                    model=model_name,
                    temperature=self._settings.temperature if temperature is None else temperature,
                    max_tokens=self._settings.max_tokens if max_tokens is None else max_tokens,
                    timeout=deadline,
                ):
                    yield chunk
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                raise normalize_exception(exc, operation="llm.stream") from exc

    @staticmethod
    def _normalize_messages(messages: Sequence[Message] | str) -> list[Message]:
        if isinstance(messages, str):
            return [{"role": "user", "content": messages}]
        return [dict(message) for message in messages]

    @staticmethod
    def _normalize_tools(
        tools: Sequence[ToolSpec | Mapping[str, Any]] | None,
    ) -> list[dict[str, Any]] | None:
        if not tools:
            return None
        normalized: list[dict[str, Any]] = []
        for tool in tools:
            if isinstance(tool, ToolSpec):
                normalized.append(tool.to_openai_tool())
            elif isinstance(tool, Mapping):
                normalized.append(dict(tool))
            else:
                raise TypeError("tools must contain ToolSpec or mapping definitions")
        return normalized

    async def close(self) -> None:
        if self._provider is not None:
            await self._provider.close()


class TracedLLMService(LLMService):
    """Per-Node LLM wrapper that emits child trace events."""

    def __init__(self, inner: LLMService, tracer: TraceRecorder, node_id: str) -> None:
        self._inner = inner
        self._tracer = tracer
        self._node_id = node_id

    async def _trace_call(self, name: str, operation):
        started = time.perf_counter()
        await self._tracer.emit(
            f"{name}.start", node_id=self._node_id, metadata={"operation": name}
        )
        try:
            result = await operation()
        except Exception as exc:
            error = normalize_exception(exc, operation=name)
            await self._tracer.emit(
                f"{name}.end",
                node_id=self._node_id,
                status="error",
                duration_ms=(time.perf_counter() - started) * 1000.0,
                metadata={"operation": name},
                error_code=error.code,
            )
            raise
        await self._tracer.emit(
            f"{name}.end",
            node_id=self._node_id,
            status="ok",
            duration_ms=(time.perf_counter() - started) * 1000.0,
            metadata={"operation": name},
        )
        return result

    async def generate(self, *args, **kwargs) -> LLMResponse:
        return await self._trace_call(
            "llm.generate", lambda: self._inner.generate(*args, **kwargs)
        )

    async def generate_structured(self, *args, **kwargs) -> StructuredResponse:
        return await self._trace_call(
            "llm.generate_structured",
            lambda: self._inner.generate_structured(*args, **kwargs),
        )

    async def stream(self, *args, **kwargs) -> AsyncIterator[str]:
        started = time.perf_counter()
        await self._tracer.emit(
            "llm.stream.start", node_id=self._node_id, metadata={"operation": "llm.stream"}
        )
        try:
            async for chunk in self._inner.stream(*args, **kwargs):
                yield chunk
        except Exception as exc:
            error = normalize_exception(exc, operation="llm.stream")
            await self._tracer.emit(
                "llm.stream.end",
                node_id=self._node_id,
                status="error",
                duration_ms=(time.perf_counter() - started) * 1000.0,
                metadata={"operation": "llm.stream"},
                error_code=error.code,
            )
            raise
        await self._tracer.emit(
            "llm.stream.end",
            node_id=self._node_id,
            status="ok",
            duration_ms=(time.perf_counter() - started) * 1000.0,
            metadata={"operation": "llm.stream"},
        )

    async def close(self) -> None:
        await self._inner.close()
