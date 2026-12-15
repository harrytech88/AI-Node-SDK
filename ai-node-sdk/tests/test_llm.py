# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json

import pytest
from dw_sdk.config.schemas import LLMSettings
from dw_sdk.errors.base import ErrorCategory, TechnicalError
from dw_sdk.llm.service import LLMService, ProviderResponse
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.testing.fakes import ScriptedLLMProvider
from pydantic import BaseModel


class Answer(BaseModel):
    answer: str
    score: int


class FlakyProvider(ScriptedLLMProvider):
    def __init__(self) -> None:
        super().__init__([])

    async def chat(self, *args, **kwargs):
        if not getattr(self, "failed", False):
            self.failed = True
            raise TechnicalError(ErrorCategory.LLM, "temporary", retryable=True)
        return ProviderResponse(text="recovered", model="m")


async def test_text_and_structured_generation():
    provider = ScriptedLLMProvider([json.dumps({"answer": "yes", "score": 7})])
    service = LLMService(
        provider,
        LLMSettings(enabled=True, model="m", max_retries=0),
        telemetry=Telemetry(enabled=False),
    )
    structured = await service.generate_structured("question", Answer)
    assert structured.value == Answer(answer="yes", score=7)
    assert structured.response.usage.total_tokens == 2
    assert provider.calls[0]["response_format"] == {"type": "json_object"}


async def test_text_generation_and_messages():
    provider = ScriptedLLMProvider(["hello"])
    service = LLMService(provider, LLMSettings(enabled=True, model="m", max_retries=0))
    response = await service.generate("hi")
    assert response.text == "hello"
    assert response.model == "m"


async def test_streaming():
    provider = ScriptedLLMProvider(["one two three"])
    service = LLMService(provider, LLMSettings(enabled=True, model="m", max_retries=0))
    chunks = [chunk async for chunk in service.stream("hi")]
    assert "".join(chunks).strip() == "one two three"


async def test_bounded_retry_on_transient_error():
    service = LLMService(
        FlakyProvider(), LLMSettings(enabled=True, model="m", max_retries=1, timeout_seconds=5)
    )
    response = await service.generate("hi")
    assert response.text == "recovered"


async def test_invalid_structured_output_is_bounded_and_normalized():
    provider = ScriptedLLMProvider(["not-json", "still-not-json", "{}"])
    service = LLMService(provider, LLMSettings(enabled=True, model="m", max_retries=1))
    with pytest.raises(TechnicalError) as error:
        await service.generate_structured("hi", Answer)
    assert error.value.category == ErrorCategory.LLM
    assert error.value.retryable is True
    assert len(provider.calls) == 2


async def test_structured_generation_can_enforce_json_schema():
    provider = ScriptedLLMProvider([json.dumps({"answer": "yes", "score": 7})])
    service = LLMService(
        provider,
        LLMSettings(enabled=True, model="m", max_retries=0, structured_mode="json_schema"),
    )
    structured = await service.generate_structured("question", Answer)
    assert structured.value.score == 7
    response_format = provider.calls[0]["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["name"] == "Answer"
    assert response_format["json_schema"]["strict"] is True
    assert response_format["json_schema"]["schema"]["properties"]["score"]["type"] == "integer"
