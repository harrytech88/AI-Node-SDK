# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Compare two offline evaluation reports and surface regressions."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field

from dw_sdk.evaluation.runner import EvaluationReport


class CaseDelta(BaseModel):
    case_id: str
    baseline_passed: bool | None = None
    candidate_passed: bool | None = None
    status: str


class EvaluationComparison(BaseModel):
    baseline_total: int
    candidate_total: int
    baseline_pass_rate: float
    candidate_pass_rate: float
    pass_rate_delta: float
    regressions: list[str] = Field(default_factory=list)
    improvements: list[str] = Field(default_factory=list)
    missing_from_candidate: list[str] = Field(default_factory=list)
    new_in_candidate: list[str] = Field(default_factory=list)
    deltas: list[CaseDelta] = Field(default_factory=list)
    passed: bool

    def to_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), indent=2)


def load_report(path: str | Path) -> EvaluationReport:
    return EvaluationReport.model_validate_json(Path(path).read_text(encoding="utf-8"))


def compare_reports(
    baseline: EvaluationReport,
    candidate: EvaluationReport,
    *,
    max_regressions: int = 0,
) -> EvaluationComparison:
    baseline_cases = {item.case_id: item for item in baseline.results}
    candidate_cases = {item.case_id: item for item in candidate.results}
    regressions = [
        case_id
        for case_id, item in baseline_cases.items()
        if item.passed and case_id in candidate_cases and not candidate_cases[case_id].passed
    ]
    improvements = [
        case_id
        for case_id, item in baseline_cases.items()
        if not item.passed and case_id in candidate_cases and candidate_cases[case_id].passed
    ]
    missing = sorted(set(baseline_cases) - set(candidate_cases))
    new_cases = sorted(set(candidate_cases) - set(baseline_cases))
    deltas: list[CaseDelta] = []
    for case_id in sorted(set(baseline_cases) | set(candidate_cases)):
        before = baseline_cases.get(case_id)
        after = candidate_cases.get(case_id)
        if before is None:
            status = "new"
        elif after is None:
            status = "missing"
        elif before.passed and not after.passed:
            status = "regressed"
        elif not before.passed and after.passed:
            status = "improved"
        else:
            status = "same"
        deltas.append(
            CaseDelta(
                case_id=case_id,
                baseline_passed=before.passed if before else None,
                candidate_passed=after.passed if after else None,
                status=status,
            )
        )
    return EvaluationComparison(
        baseline_total=baseline.total,
        candidate_total=candidate.total,
        baseline_pass_rate=baseline.pass_rate,
        candidate_pass_rate=candidate.pass_rate,
        pass_rate_delta=candidate.pass_rate - baseline.pass_rate,
        regressions=regressions,
        improvements=improvements,
        missing_from_candidate=missing,
        new_in_candidate=new_cases,
        deltas=deltas,
        passed=len(regressions) <= max_regressions and not missing,
    )


__all__ = [
    "CaseDelta",
    "EvaluationComparison",
    "compare_reports",
    "load_report",
]
