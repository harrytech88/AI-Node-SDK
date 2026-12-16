# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Package-local tool specifications and lightweight catalog helpers."""

from __future__ import annotations

import copy
import hashlib
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import jsonschema
from pydantic import BaseModel

from dw_sdk.errors.base import validation_error

_DEFAULT_LLM_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _default_llm_name(name: str) -> str:
    sanitized = re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_") or "tool"
    if len(sanitized) > 64:
        digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
        sanitized = f"{sanitized[:55]}_{digest}"
    return sanitized


@dataclass(frozen=True)
class ToolSpec:
    """Description of one tool exposed to an LLM and dispatched by a DW package.

    The specification is package-local. It is not a central registry.
    ``name`` is the logical/MCP tool name. ``effective_llm_name`` is the
    provider-safe function name used in LLM tool calling; names containing dots
    such as ``crm.lookup`` become ``crm_lookup`` by default.
    """

    name: str
    description: str = ""
    input_model: type[BaseModel] | None = None
    input_schema: Mapping[str, Any] | None = None
    side_effect: bool = False
    llm_name: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("ToolSpec.name is required")
        if self.input_model is not None and self.input_schema is not None:
            raise ValueError(
                "ToolSpec accepts either input_model or input_schema, not both"
            )
        if self.llm_name is not None and not _DEFAULT_LLM_NAME_RE.fullmatch(self.llm_name):
            raise ValueError(
                "ToolSpec.llm_name must use letters, digits, underscore or dash "
                "and be at most 64 characters"
            )
        if not _DEFAULT_LLM_NAME_RE.fullmatch(self.effective_llm_name):
            raise ValueError(
                "ToolSpec cannot derive a provider-safe llm_name from "
                f"{self.name!r}; pass llm_name explicitly"
            )

    @property
    def effective_llm_name(self) -> str:
        return self.llm_name or _default_llm_name(self.name)

    def argument_schema(self) -> dict[str, Any]:
        """Return a JSON Schema object describing tool arguments."""

        if self.input_model is not None:
            schema = copy.deepcopy(self.input_model.model_json_schema())
        elif self.input_schema is not None:
            schema = copy.deepcopy(dict(self.input_schema))
        else:
            schema = {"type": "object", "properties": {}}
        if schema.get("type") != "object":
            raise ValueError("ToolSpec input schema must describe an object")
        return schema

    def validate_arguments(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """Validate and normalize arguments before invoking the tool."""

        if not isinstance(arguments, Mapping):
            raise validation_error(
                "Tool arguments must be a JSON object",
                tool=self.name,
            )
        data = dict(arguments)
        if self.input_model is not None:
            try:
                validated = self.input_model.model_validate(data)
            except Exception as exc:
                raise validation_error(
                    "Tool arguments do not match the expected schema",
                    tool=self.name,
                    reason=str(exc),
                ) from exc
            return validated.model_dump(mode="json")
        if self.input_schema is not None:
            try:
                jsonschema.Draft202012Validator(self.argument_schema()).validate(data)
            except jsonschema.ValidationError as exc:
                raise validation_error(
                    "Tool arguments do not match the expected schema",
                    tool=self.name,
                    reason=exc.message,
                ) from exc
        return data

    def to_openai_tool(self) -> dict[str, Any]:
        """Convert the spec to the OpenAI-compatible function tool shape."""

        return {
            "type": "function",
            "function": {
                "name": self.effective_llm_name,
                "description": self.description,
                "parameters": self.argument_schema(),
            },
        }


class ToolCatalog:
    """Package-local collection of ToolSpec objects used for LLM tool calling."""

    def __init__(self, tools: Iterable[ToolSpec] = ()) -> None:
        self._by_name: dict[str, ToolSpec] = {}
        self._by_llm_name: dict[str, ToolSpec] = {}
        for tool in tools:
            if not isinstance(tool, ToolSpec):
                raise TypeError("ToolCatalog accepts ToolSpec objects")
            if tool.name in self._by_name:
                raise ValueError(f"duplicate tool name: {tool.name!r}")
            llm_name = tool.effective_llm_name
            if llm_name in self._by_llm_name:
                raise ValueError(
                    f"duplicate LLM tool name {llm_name!r} for "
                    f"{self._by_llm_name[llm_name].name!r} and {tool.name!r}"
                )
            self._by_name[tool.name] = tool
            self._by_llm_name[llm_name] = tool

    def __iter__(self) -> Iterator[ToolSpec]:
        return iter(self.all())

    def __len__(self) -> int:
        return len(self._by_name)

    def all(self) -> list[ToolSpec]:
        return [self._by_name[name] for name in sorted(self._by_name)]

    def names(self) -> list[str]:
        return sorted(self._by_name)

    def llm_names(self) -> list[str]:
        return sorted(self._by_llm_name)

    def get(self, name: str) -> ToolSpec | None:
        return self._by_name.get(name)

    def resolve(self, name: str) -> ToolSpec | None:
        """Resolve either a logical name or an LLM-safe function name."""

        return self._by_llm_name.get(name) or self._by_name.get(name)

    def select(self, names: Iterable[str]) -> ToolCatalog:
        selected: list[ToolSpec] = []
        seen: set[str] = set()
        for name in names:
            spec = self.resolve(name)
            if spec is None:
                raise ValueError(f"unknown tool: {name!r}")
            if spec.name not in seen:
                selected.append(spec)
                seen.add(spec.name)
        return ToolCatalog(selected)

    def openai_tools(self) -> list[dict[str, Any]]:
        return [tool.to_openai_tool() for tool in self.all()]
