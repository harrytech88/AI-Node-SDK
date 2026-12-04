# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json

from dw_sdk.config.schemas import EvaluationSettings
from dw_sdk.contracts.envelopes import ExecutionMetadata, GraphResult, ResultStatus
from dw_sdk.evaluation.judge import AIJudge
from dw_sdk.evaluation.regression import compare_reports
from dw_sdk.evaluation.runner import (
    EvaluationEmitter,
    EvaluationPublisher,
    load_dataset,
    run_graph_cases,
)
from dw_sdk.execution.memory import MemoryExecutionStore
from dw_sdk.execution.scope import AttemptScope
from dw_sdk.runtime.concurrency import CancellationHandle, Deadline


async def test_offline_graph_evaluation(engine_factory, tmp_path):
    harness = await engine_factory()
    graph = harness.engine._graphs["failure-demo"]
    dataset = tmp_path / "cases.jsonl"
    dataset.write_text(
        "\n".join(
            [
                json.dumps({"id": "ok", "input": {"mode": "success"}, "expected": {"ok": True}}),
            ]
        ),
        encoding="utf-8",
    )

    def config_factory(case, thread_id):
        scope = AttemptScope(
            execution=ExecutionMetadata(
                package_id="p", graph_id="failure-demo", execution_id=thread_id, attempt_id="a"
            ),
            services=harness.services,
            deadline=Deadline.after(30),
            cancellation=CancellationHandle(),
        )
        return {"configurable": {"thread_id": thread_id, "dw_scope": scope}}

    report = await run_graph_cases(
        graph, load_dataset(dataset), config_factory=config_factory
    )
    assert report.total == 1
    assert report.passed == 1
    assert report.pass_rate == 1.0


async def test_evaluation_emitter_uses_durable_outbox():
    store = MemoryExecutionStore()
    await store.initialize()
    emitter = EvaluationEmitter(
        EvaluationSettings(enabled=True, sampling_ratio=1.0), store
    )
    result = GraphResult(
        status=ResultStatus.COMPLETED,
        execution_id="exec-1",
        graph_id="g",
        attempt_id="a1",
        output={"ok": True},
        duration_ms=5.0,
    )
    await emitter.emit(result)
    pending = await store.pending_outbox()
    assert len(pending) == 1
    assert pending[0].topic == "evaluation"
    assert pending[0].payload["execution_id"] == "exec-1"

    publisher = EvaluationPublisher(
        EvaluationSettings(enabled=True, sampling_ratio=1.0, transport="log"), store
    )
    assert await publisher.publish_pending() == 1
    assert await store.pending_outbox() == []


async def test_evaluation_sampling_can_disable_all_events():
    store = MemoryExecutionStore()
    await store.initialize()
    emitter = EvaluationEmitter(
        EvaluationSettings(enabled=True, sampling_ratio=0.0), store
    )
    await emitter.emit(
        GraphResult(status=ResultStatus.COMPLETED, execution_id="e", graph_id="g")
    )
    assert await store.pending_outbox() == []


async def test_evaluation_failure_does_not_raise():
    store = MemoryExecutionStore()
    await store.initialize()
    emitter = EvaluationEmitter(
        EvaluationSettings(enabled=True, sampling_ratio=1.0, transport="http", endpoint=None),
        store,
    )
    await emitter.emit(GraphResult(status=ResultStatus.COMPLETED, execution_id="e", graph_id="g"))
    publisher = EvaluationPublisher(emitter._settings, store)
    assert await publisher.publish_pending() == 0


async def test_ai_judge_scores_structured_subject(engine_factory):
    harness = await engine_factory(
        [json.dumps({"score": 8, "passed": True, "rationale": "Fits the need.", "risks": []})]
    )
    judge = AIJudge(
        harness.llm,
        rubric="Recommendation must match budget and category.",
        pass_score=7,
    )
    verdict = await judge.judge(
        {"recommendation": "BudgetBook 14", "price": 799},
        criteria={"budget": 900, "category": "laptop"},
    )
    assert verdict.score == 8
    assert verdict.passed is True
    assert verdict.rationale == "Fits the need."


def test_evaluation_regression_comparison_detects_regressions():
    from dw_sdk.evaluation.runner import CaseResult, EvaluationReport

    baseline = EvaluationReport(
        total=2,
        passed=2,
        failed=0,
        results=[
            CaseResult(case_id="stable", passed=True),
            CaseResult(case_id="changed", passed=True),
        ],
    )
    candidate = EvaluationReport(
        total=2,
        passed=1,
        failed=1,
        results=[
            CaseResult(case_id="stable", passed=True),
            CaseResult(case_id="changed", passed=False, error="EXECUTION_ERROR"),
        ],
    )
    comparison = compare_reports(baseline, candidate)
    assert comparison.regressions == ["changed"]
    assert comparison.pass_rate_delta == -0.5
    assert comparison.passed is False
    assert compare_reports(baseline, candidate, max_regressions=1).passed is True
