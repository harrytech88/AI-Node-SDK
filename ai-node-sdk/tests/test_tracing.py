# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

from dw_sdk.contracts.envelopes import ExecutionMetadata
from dw_sdk.execution.scope import AttemptScope
from dw_sdk.observability.tracing import ExecutionTracer, TraceEvent
from dw_sdk.runtime.concurrency import CancellationHandle, Deadline


async def test_node_context_emits_llm_and_tool_child_spans(engine_factory):
    harness = await engine_factory()
    events: list[TraceEvent] = []

    async def sink(batch):
        events.extend(batch)

    tracer = ExecutionTracer(
        sink,
        execution_id="exec-trace-child",
        attempt_id="attempt-trace-child",
        graph_id="employee-followup",
        capture_io=True,
    )
    scope = AttemptScope(
        execution=ExecutionMetadata(
            package_id="p",
            graph_id="employee-followup",
            execution_id="exec-trace-child",
            attempt_id="attempt-trace-child",
        ),
        services=harness.services,
        deadline=Deadline.after(30),
        cancellation=CancellationHandle(),
        tracer=tracer,
    )
    context = scope.context_for("trace-node")
    await context.llm.generate("hello")
    await context.call_tool(
        "teams.send_message", {"employee_id": "e1", "text": "hello"}
    )
    event_types = [event.event_type for event in events]
    assert "llm.generate.start" in event_types
    assert "llm.generate.end" in event_types
    assert "mcp.tool.start" in event_types
    assert "mcp.tool.end" in event_types
    assert all(event.node_id == "trace-node" for event in events)
