# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Optional reusable Components. Plain functions/classes are also sufficient."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, Generic, TypeVar

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from dw_sdk.errors.base import validation_error

TModel = TypeVar("TModel", bound=BaseModel)


class PromptBuilder:
    """Compose chat messages from resources and runtime values."""

    def __init__(self, system: str | None = None) -> None:
        self._messages: list[dict[str, str]] = []
        if system:
            self.system(system)

    def system(self, content: str) -> PromptBuilder:
        self._messages.append({"role": "system", "content": content})
        return self

    def user(self, content: str) -> PromptBuilder:
        self._messages.append({"role": "user", "content": content})
        return self

    def assistant(self, content: str) -> PromptBuilder:
        self._messages.append({"role": "assistant", "content": content})
        return self

    def build(self) -> list[dict[str, str]]:
        return list(self._messages)


class ContextBuilder:
    """Assemble bounded textual context from named sections."""

    def __init__(self, *, max_chars: int = 30_000) -> None:
        self._sections: list[tuple[str, str]] = []
        self._max_chars = max_chars

    def add(self, title: str, content: str) -> ContextBuilder:
        self._sections.append((title, content))
        return self

    def render(self) -> str:
        chunks: list[str] = []
        used = 0
        for title, content in self._sections:
            block = f"## {title}\n{content.strip()}\n"
            if used + len(block) > self._max_chars:
                remaining = self._max_chars - used
                if remaining > 0:
                    chunks.append(block[:remaining])
                break
            chunks.append(block)
            used += len(block)
        return "\n".join(chunks).strip()


class JSONParser:
    def parse(self, text: str) -> Any:
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise validation_error("Model output is not valid JSON") from exc


class PydanticParser(Generic[TModel]):
    def __init__(self, model: type[TModel]) -> None:
        self._model = model

    def parse(self, text: str) -> TModel:
        try:
            return self._model.model_validate_json(text)
        except PydanticValidationError as exc:
            raise validation_error(
                "Model output does not match the expected schema",
                schema=self._model.__name__,
            ) from exc


class Validator:
    def __init__(self, model: type[BaseModel]) -> None:
        self._model = model

    def validate(self, value: Mapping[str, Any] | BaseModel) -> BaseModel:
        try:
            return self._model.model_validate(value)
        except PydanticValidationError as exc:
            raise validation_error(
                "Value does not match the expected schema", schema=self._model.__name__
            ) from exc


def render_template(template: str, values: Mapping[str, Any]) -> str:
    """Minimal ``{name}`` substitution that leaves unknown fields untouched."""

    class _Safe(dict):
        def __missing__(self, key: str) -> str:
            return "{" + key + "}"

    return template.format_map(_Safe(values))


def messages_from_strings(*messages: str) -> Sequence[dict[str, str]]:
    return [{"role": "user", "content": message} for message in messages]
