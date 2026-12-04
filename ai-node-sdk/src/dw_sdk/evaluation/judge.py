# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Provider-neutral AI-as-Judge helper (offline or explicit Graph node)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, TypeVar

from pydantic import BaseModel, Field

from dw_sdk.llm.service import LLMService

TModel = TypeVar("TModel", bound=BaseModel)


class JudgeVerdict(BaseModel):
    score: int = Field(ge=0, le=10)
    passed: bool
    rationale: str
    risks: list[str] = Field(default_factory=list)


class AIJudge:
    """Evaluates a subject against explicit criteria using structured output.

    This is a thin evaluation utility, not a second agent loop or a replacement
    for business validation. Graphs may use it for an explicit self-critique
    step; offline evaluation may use it for regression scoring.
    """

    def __init__(
        self,
        llm: LLMService,
        *,
        rubric: str,
        pass_score: int = 7,
        model: str | None = None,
    ) -> None:
        self._llm = llm
        self._rubric = rubric
        self._pass_score = pass_score
        self._model = model

    async def judge(
        self,
        subject: Mapping[str, Any],
        *,
        criteria: Mapping[str, Any] | str,
        schema: type[TModel] = JudgeVerdict,  # type: ignore[assignment]
        timeout: float | None = None,
    ) -> TModel:
        system = (
            "You are an impartial AI judge. Evaluate the subject only against the "
            "provided criteria and rubric. Do not invent facts. Return structured "
            "JSON with a score from 0 to 10 and a boolean pass decision.\n"
            f"Rubric: {self._rubric}\n"
            f"Passing threshold: {self._pass_score}/10."
        )
        user = json.dumps(
            {
                "subject": subject,
                "criteria": criteria,
            },
            ensure_ascii=False,
            default=str,
        )
        result = await self._llm.generate_structured(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            schema,
            model=self._model,
            timeout=timeout,
        )
        return result.value


__all__ = ["AIJudge", "JudgeVerdict"]
