# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import asyncio
import json
from typing import TypedDict

import pytest
from ai_node_service.runtime.async_invocation import AsyncInvocationWorker
from ai_node_service.runtime.engine import ExecutionEngine
from ai_node_service.runtime.webhook import AsyncWebhookPublisher
from dw_sdk.contracts.envelopes import GraphInvocation, ResultStatus
from dw_sdk.errors.base import TechnicalError
from dw_sdk.execution.models import ExecutionRecord, ExecutionStatus
from dw_sdk.integrations.langgraph import as_langgraph_node
from dw_sdk.node.base import FunctionNode
from dw_sdk.package import GraphSpec, ResourceRef
from langgraph.graph import END, START, StateGraph


async def test_document_review_completes_with_artifact(engine_factory):
    harness = await engine_factory()
    artifact = await harness.artifact("LOW_RISK agreement")
    result = await harness.engine.invoke(
        GraphInvocation(
            graph_id="document-review",
            input={"document_id": "doc-1", "review_mode": "standard"},
            artifacts=[artifact],
        )
    )
    assert result.status == ResultStatus.COMPLETED
    assert result.output["approved"] is True
    assert result.output["risk_score"] == 12
    assert result.artifacts and result.artifacts[0].uri.startswith("file://generated/")
    assert harness.tools.calls[0][0] == "compliance.lookup"


async def test_human_in_the_loop_suspend_and_resume(engine_factory):
    harness = await engine_factory(
        [json.dumps({"summary": "High risk", "risk_score": 91, "issues": ["x"], "recommendation": "reject"})]
    )
    artifact = await harness.artifact("HIGH_RISK agreement")
    invocation = GraphInvocation(
        graph_id="document-review",
        input={"document_id": "doc-h", "review_mode": "strict", "requires_human": True},
        artifacts=[artifact],
    )
    suspended = await harness.engine.invoke(invocation)
    assert suspended.status == ResultStatus.SUSPENDED
    assert suspended.suspension.mode.value == "human"
    assert suspended.suspension.event_type == "human.decision"
    execution = await harness.store.get_execution(invocation.execution_id)
    assert execution.status == ExecutionStatus.WAITING_HUMAN

    resumed = await harness.engine.resume(
        invocation.execution_id,
        "document-review",
        trigger="event",
        resume_mode="event",
        payload={
            "type": "human.decision",
            "payload": {"decision": "approved", "edited_summary": "Human approved with edits"},
        },
    )
    assert resumed.status == ResultStatus.COMPLETED
    assert resumed.output["decision"] == "approved"
    assert resumed.output["summary"] == "Human approved with edits"
    execution = await harness.store.get_execution(invocation.execution_id)
    assert execution.status == ExecutionStatus.COMPLETED
    assert execution.attempt_count == 2


async def test_employee_followup_event_suspend_and_resume(engine_factory):
    harness = await engine_factory()
    invocation = GraphInvocation(
        graph_id="employee-followup", input={"employee_id": "e1", "message": "Please reply"}
    )
    suspended = await harness.engine.invoke(invocation)
    assert suspended.status == ResultStatus.SUSPENDED
    assert suspended.suspension.correlation_id == f"{invocation.execution_id}:thread-1"
    assert suspended.suspension.event_type == "teams.message.received"

    resumed = await harness.engine.resume(
        invocation.execution_id,
        "employee-followup",
        trigger="event",
        resume_mode="event",
        payload={"type": "teams.message.received", "payload": {"text": "Approved"}},
    )
    assert resumed.status == ResultStatus.COMPLETED
    assert resumed.output["replied"] is True
    assert resumed.output["reply_text"] == "Approved"


async def test_email_followup_event_suspend_and_resume(engine_factory):
    harness = await engine_factory()
    invocation = GraphInvocation(
        graph_id="email-followup",
        input={"to": "demo@example.test", "subject": "Please reply", "message": "Ping"},
    )
    suspended = await harness.engine.invoke(invocation)
    assert suspended.status == ResultStatus.SUSPENDED
    assert (
        suspended.suspension.correlation_id
        == f"{invocation.execution_id}:email-thread-1"
    )
    assert suspended.suspension.event_type == "email.reply.received"

    resumed = await harness.engine.resume(
        invocation.execution_id,
        "email-followup",
        trigger="event",
        resume_mode="event",
        payload={"type": "email.reply.received", "payload": {"body": "Email reply"}},
    )
    assert resumed.status == ResultStatus.COMPLETED
    assert resumed.output["replied"] is True
    assert resumed.output["reply_text"] == "Email reply"


async def test_flowable_triggered_resume(engine_factory):
    harness = await engine_factory()
    invocation = GraphInvocation(
        graph_id="employee-followup", input={"employee_id": "e2", "message": "Ping"}
    )
    await harness.engine.invoke(invocation)
    resumed = await harness.engine.resume(
        invocation.execution_id,
        "employee-followup",
        trigger="flowable",
        resume_mode="flowable",
        payload={"text": "Flowable supplied reply"},
    )
    assert resumed.status == ResultStatus.COMPLETED
    assert resumed.output["reply_text"] == "Flowable supplied reply"


async def test_business_and_technical_errors_are_distinct(engine_factory):
    harness = await engine_factory()
    business = await harness.engine.invoke(
        GraphInvocation(graph_id="failure-demo", input={"mode": "business"})
    )
    assert business.status == ResultStatus.BUSINESS_ERROR
    assert business.error.code == "DEMO_REJECTED"
    assert business.error.bpmn_error_code == "DEMO_REJECTED"
    assert business.error.retryable is False

    technical = await harness.engine.invoke(
        GraphInvocation(graph_id="failure-demo", input={"mode": "technical"})
    )
    assert technical.status == ResultStatus.TECHNICAL_ERROR
    assert technical.error.code == "EXECUTION_ERROR"
    assert technical.error.retryable is False
    record = await harness.store.get_execution(technical.execution_id)
    assert record.status == ExecutionStatus.FAILED


async def test_unknown_graph_is_rejected_before_execution(engine_factory):
    harness = await engine_factory()
    with pytest.raises(TechnicalError) as error:
        await harness.engine.invoke(GraphInvocation(graph_id="missing", input={}))
    assert error.value.code == "VALIDATION_ERROR"
    assert await harness.store.get_execution("anything") is None


async def test_concurrent_resume_only_one_attempt(engine_factory):
    harness = await engine_factory()
    invocation = GraphInvocation(
        graph_id="employee-followup", input={"employee_id": "e3", "message": "Ping"}
    )
    await harness.engine.invoke(invocation)

    async def resume(index: int):
        try:
            return await harness.engine.resume(
                invocation.execution_id,
                "employee-followup",
                trigger="event",
                resume_mode="event",
                payload={"type": "teams.message.received", "payload": {"text": f"r{index}"}},
            )
        except TechnicalError as exc:
            return exc

    results = await asyncio.gather(*(resume(index) for index in range(10)))
    completed = [item for item in results if getattr(item, "status", None) == ResultStatus.COMPLETED]
    assert len(completed) == 1
    record = await harness.store.get_execution(invocation.execution_id)
    assert record.attempt_count == 2


async def test_duplicate_invocation_is_idempotent_for_terminal_execution(engine_factory):
    harness = await engine_factory()
    invocation = GraphInvocation(graph_id="failure-demo", input={"mode": "success"})
    first = await harness.engine.invoke(invocation)
    second = await harness.engine.invoke(invocation)
    assert first.status == ResultStatus.COMPLETED
    assert second.status == ResultStatus.COMPLETED
    assert second.metadata.get("replayed_terminal_state") is True


async def test_package_incompatibility_prevents_resume(engine_factory, sample_package):
    harness = await engine_factory()
    invocation = GraphInvocation(
        graph_id="employee-followup", input={"employee_id": "e4", "message": "Ping"}
    )
    await harness.engine.invoke(invocation)

    # Simulate an incompatible deployed package sharing the same durable store.
    incompatible = ExecutionEngine(
        package_id=sample_package.package_id,
        package_version="9.9.9",
        compatibility_id="different",
        graph_specs=sample_package.graphs,
        graphs={gid: spec.builder(harness.services, harness.saver) for gid, spec in sample_package.graphs.items()},
        store=harness.store,
        settings=harness.settings,
        services=harness.services,
        telemetry=harness.services.telemetry,
    )
    with pytest.raises(TechnicalError) as error:
        await incompatible.resume(
            invocation.execution_id,
            "employee-followup",
            trigger="event",
            resume_mode="event",
            payload={"type": "teams.message.received", "payload": {"text": "x"}},
        )
    assert error.value.code == "PACKAGE_INCOMPATIBLE"
    record = await harness.store.get_execution(invocation.execution_id)
    assert record.status == ExecutionStatus.WAITING_EXTERNAL


NEED = {
    "intent": "product_advice",
    "category": "laptop",
    "priorities": ["budget"],
    "summary": "Customer needs an affordable laptop.",
}
SELECTION = {
    "product_id": "laptop-budget",
    "product_name": "BudgetBook 14",
    "price": 799,
    "confidence": 90,
    "rationale": "Lowest price while meeting the requirement.",
    "ranked_candidates": [
        {"product_id": "laptop-budget", "score": 92, "reason": "Best budget fit"}
    ],
}
JUDGE_PASS = {"score": 9, "passed": True, "rationale": "Defensible.", "risks": []}
REASON = {
    "primary_reason": "budget",
    "sentiment": "neutral",
    "summary": "Customer emphasized budget.",
}


async def test_product_advisor_agentic_chat_and_ai_judge(engine_factory):
    harness = await engine_factory(
        [
            json.dumps(NEED),
            json.dumps(SELECTION),
            json.dumps(JUDGE_PASS),
            json.dumps(REASON),
            json.dumps(JUDGE_PASS),
        ]
    )
    invocation = GraphInvocation(
        graph_id="product-advisor",
        input={
            "customer_id": "cust-1",
            "message": "I need a laptop and care about budget",
        },
    )
    suspended = await harness.engine.invoke(invocation)
    assert suspended.status == ResultStatus.SUSPENDED, suspended.error
    assert suspended.suspension.event_type == "teams.message.received"
    assert suspended.suspension.correlation_id == f"{invocation.execution_id}:thread-1"
    sent = [call for call in harness.tools.calls if call[0] == "teams.send_message"]
    assert sent and "What matters most" in sent[-1][1]["text"]

    resumed = await harness.engine.resume(
        invocation.execution_id,
        "product-advisor",
        trigger="event",
        resume_mode="event",
        payload={
            "type": "teams.message.received",
            "payload": {"text": "Budget matters most; I want the cheapest option."},
        },
    )
    assert resumed.status == ResultStatus.COMPLETED
    output = resumed.output
    assert output["selection"]["product_id"] == "laptop-budget"
    assert output["reason_analysis"]["primary_reason"] == "budget"
    assert output["pre_judgement"]["passed"] is True
    assert output["final_judgement"]["score"] == 9
    assert output["refinement_attempts"] == 0


async def test_product_advisor_refinement_loop_is_bounded(engine_factory):
    revised_selection = {
        **SELECTION,
        "product_id": "laptop-support",
        "product_name": "CareBook 15",
        "price": 1199,
        "rationale": "Judge requested stronger support coverage.",
    }
    judge_fail = {
        "score": 5,
        "passed": False,
        "rationale": "Support priority was not sufficiently addressed.",
        "risks": ["support"],
    }
    harness = await engine_factory(
        [
            json.dumps(NEED),
            json.dumps(SELECTION),
            json.dumps(judge_fail),
            json.dumps(revised_selection),
            json.dumps(JUDGE_PASS),
            json.dumps(REASON),
            json.dumps(JUDGE_PASS),
        ]
    )
    invocation = GraphInvocation(
        graph_id="product-advisor",
        input={"customer_id": "cust-2", "message": "I need support and reliability"},
    )
    suspended = await harness.engine.invoke(invocation)
    assert suspended.status == ResultStatus.SUSPENDED
    resumed = await harness.engine.resume(
        invocation.execution_id,
        "product-advisor",
        trigger="event",
        resume_mode="event",
        payload={"type": "teams.message.received", "payload": {"text": "Support matters."}},
    )
    assert resumed.status == ResultStatus.COMPLETED
    assert resumed.output["refinement_attempts"] == 1, json.dumps(resumed.output, indent=2)
    assert resumed.output["selection"]["product_id"] == "laptop-support"


SUPPORT_ANSWER = {
    "answer": "Your order is eligible for the 30-day return window.",
    "citations": ["returns-policy#kb-returns-1"],
    "confidence": 88,
    "facts_used": ["customer.tier", "orders.status"],
}


async def test_order_support_uses_external_db_and_kb_rag(engine_factory):
    harness = await engine_factory([json.dumps(SUPPORT_ANSWER)])
    invocation = GraphInvocation(
        graph_id="order-support",
        input={"customer_id": "cust-1", "question": "Can I return my laptop?"},
    )
    result = await harness.engine.invoke(invocation)
    assert result.status == ResultStatus.COMPLETED
    output = result.output
    assert output["customer"]["tier"] == "gold"
    assert output["orders"][0]["order_id"] == "ord-1001"
    assert output["citations"] == ["returns-policy#kb-returns-1"]
    assert output["retrieved_chunks"][0]["chunk_id"] == "kb-returns-1"
    assert output["message_id"] == "msg-1"
    tool_names = [call[0] for call in harness.tools.calls]
    assert "db.customer.get" in tool_names
    assert "db.orders.list" in tool_names
    assert "kb.search" in tool_names
    assert "teams.send_message" in tool_names


async def test_node_and_graph_trace_capture(engine_factory):
    def enable_debug(settings):
        settings.debug.enabled = True
        settings.debug.capture_io = True

    harness = await engine_factory(settings_mutator=enable_debug)
    result = await harness.engine.invoke(
        GraphInvocation(
            graph_id="failure-demo",
            input={"mode": "success"},
            execution_id="exec-trace-1",
        )
    )
    assert result.status == ResultStatus.COMPLETED
    events = await harness.store.list_trace_events("exec-trace-1")
    event_types = [event.event_type for event in events]
    assert "graph.start" in event_types
    assert "graph.end" in event_types
    assert "node.start" in event_types
    assert "node.end" in event_types
    node_end = next(event for event in events if event.event_type == "node.end")
    assert node_end.node_id == "failure-demo"
    assert node_end.input is not None
    assert node_end.output["ok"] is True
    assert node_end.attempt_id


async def test_disabled_trace_does_not_persist_events(engine_factory):
    harness = await engine_factory()
    await harness.engine.invoke(
        GraphInvocation(graph_id="failure-demo", input={"mode": "success"})
    )
    assert await harness.store.list_trace_events("exec-any") == []


async def test_terminal_output_replay_mode(engine_factory):
    def replay(settings):
        settings.runtime.persist_final_output = False
        settings.runtime.output_replay_mode = "ledger"

    harness = await engine_factory(settings_mutator=replay)
    invocation = GraphInvocation(
        graph_id="failure-demo",
        execution_id="exec-replay-1",
        input={"mode": "success"},
    )
    first = await harness.engine.invoke(invocation)
    assert first.output == {"ok": True, "mode": "success"}
    second = await harness.engine.invoke(invocation)
    assert second.status == ResultStatus.COMPLETED
    assert second.metadata["replayed_terminal_state"] is True
    assert second.output == {"ok": True, "mode": "success"}


class _SlowState(TypedDict, total=False):
    done: bool


async def test_distributed_cancel_is_observed_by_attempt(engine_factory):
    def fast_poll(settings):
        settings.runtime.cancel_poll_seconds = 0.05

    harness = await engine_factory(settings_mutator=fast_poll)

    async def slow(state, context):
        await asyncio.sleep(0.5)
        return {"done": True}

    node = FunctionNode(slow, node_id="slow")

    def build_slow(services, checkpointer):
        graph = StateGraph(_SlowState)
        graph.add_node("slow", as_langgraph_node(node))
        graph.add_edge(START, "slow")
        graph.add_edge("slow", END)
        return graph.compile(checkpointer=checkpointer)

    spec = GraphSpec(graph_id="slow-graph", builder=build_slow)
    harness.engine._specs["slow-graph"] = spec
    harness.engine._graphs["slow-graph"] = build_slow(harness.services, harness.saver)

    invocation = GraphInvocation(
        graph_id="slow-graph", execution_id="exec-cancel-active", input={}
    )
    task = asyncio.create_task(harness.engine.invoke(invocation))
    await asyncio.sleep(0.15)
    # Cancel through the store only, simulating another replica's API call.
    assert await harness.store.cancel_execution("exec-cancel-active", reason="operator") is True
    result = await task
    assert result.status == ResultStatus.CANCELLED, result.error
    assert (await harness.store.get_execution("exec-cancel-active")).status.value == "CANCELLED"


async def test_retry_after_partial_failure_requires_explicit_policy(engine_factory):
    harness = await engine_factory()
    record = ExecutionRecord(
        execution_id="exec-retry-fail-fast",
        graph_id="failure-demo",
        package_id=harness.package.package_id,
        package_version=harness.package.version,
        compatibility_id=harness.package.compute_compatibility_id(),
        status=ExecutionStatus.FAILED,
        thread_id="exec-retry-fail-fast",
        error_code="EXECUTION_ERROR",
        error_retryable=True,
    )
    await harness.store.create_execution(record)
    with pytest.raises(TechnicalError) as error:
        await harness.engine.invoke(
            GraphInvocation(
                graph_id="failure-demo",
                execution_id="exec-retry-fail-fast",
                input={"mode": "success"},
            ),
            trigger="flowable",
        )
    assert error.value.code == "RETRY_NOT_ALLOWED"
    assert (await harness.store.get_execution("exec-retry-fail-fast")).status == ExecutionStatus.FAILED


async def test_retry_restart_mode_deletes_checkpoint_and_starts_clean(engine_factory):
    def restart(settings):
        settings.runtime.retry_mode = "restart"

    harness = await engine_factory(settings_mutator=restart)
    record = ExecutionRecord(
        execution_id="exec-retry-restart",
        graph_id="failure-demo",
        package_id=harness.package.package_id,
        package_version=harness.package.version,
        compatibility_id=harness.package.compute_compatibility_id(),
        status=ExecutionStatus.FAILED,
        thread_id="exec-retry-restart",
        error_code="EXECUTION_ERROR",
        error_retryable=True,
    )
    await harness.store.create_execution(record)
    result = await harness.engine.invoke(
        GraphInvocation(
            graph_id="failure-demo",
            execution_id="exec-retry-restart",
            input={"mode": "success"},
        ),
        trigger="flowable",
    )
    assert result.status == ResultStatus.COMPLETED
    assert result.output == {"ok": True, "mode": "success"}


async def test_async_invocation_queue_runs_graph(engine_factory):
    harness = await engine_factory()
    record = await harness.engine.prepare_async(
        GraphInvocation(
            graph_id="failure-demo",
            execution_id="exec-async-1",
            input={"mode": "success"},
        )
    )
    assert record.status == ExecutionStatus.PENDING
    worker = AsyncInvocationWorker(
        settings=harness.settings,
        store=harness.store,
        engine=harness.engine,
        telemetry=harness.services.telemetry,
    )
    assert await worker.process_once() == 1
    execution = await harness.store.get_execution("exec-async-1")
    assert execution.status == ExecutionStatus.COMPLETED
    assert execution.final_output == {"ok": True, "mode": "success"}


async def test_async_invocation_rejects_unapproved_webhook(engine_factory):
    harness = await engine_factory()
    with pytest.raises(TechnicalError) as error:
        await harness.engine.prepare_async(
            GraphInvocation(
                graph_id="failure-demo",
                execution_id="exec-bad-webhook",
                input={"mode": "success"},
                metadata={"webhook_url": "https://evil.example.test/hook"},
            )
        )
    assert error.value.code == "VALIDATION_ERROR"


async def test_async_invocation_queues_webhook_after_completion(engine_factory):
    import httpx

    def configure(settings):
        settings.runtime.async_webhook_enabled = True
        settings.runtime.async_webhook_allowlist = ["https://hooks.example.test/"]

    harness = await engine_factory(settings_mutator=configure)
    await harness.engine.prepare_async(
        GraphInvocation(
            graph_id="failure-demo",
            execution_id="exec-webhook-1",
            input={"mode": "success"},
            metadata={"webhook_url": "https://hooks.example.test/finished"},
        )
    )
    worker = AsyncInvocationWorker(
        settings=harness.settings,
        store=harness.store,
        engine=harness.engine,
        telemetry=harness.services.telemetry,
    )
    assert await worker.process_once() == 1
    outbox = await harness.store.pending_outbox(topic="async_webhook")
    assert len(outbox) == 1
    assert outbox[0].payload["execution_id"] == "exec-webhook-1"

    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(204)

    publisher = AsyncWebhookPublisher(
        settings=harness.settings,
        store=harness.store,
        telemetry=harness.services.telemetry,
        transport=httpx.MockTransport(handler),
    )
    assert await publisher.publish_pending() == 1
    assert calls[0].url == "https://hooks.example.test/finished"
    assert await harness.store.pending_outbox(topic="async_webhook") == []
    await publisher.close()


async def test_graph_output_schema_resource_is_enforced(engine_factory):
    harness = await engine_factory()
    harness.package.graphs["failure-demo"].output_schema_resource = ResourceRef(
        "document-review", "schemas/review_output", "1.0"
    )
    result = await harness.engine.invoke(
        GraphInvocation(
            graph_id="failure-demo",
            execution_id="exec-schema-output",
            input={"mode": "success"},
        )
    )
    assert result.status == ResultStatus.TECHNICAL_ERROR
    assert result.error.code == "VALIDATION_ERROR"
