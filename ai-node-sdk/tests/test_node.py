# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from dw_sdk.contracts.envelopes import ExecutionMetadata
from dw_sdk.errors.base import ErrorCategory, TechnicalError
from dw_sdk.execution.scope import AttemptScope
from dw_sdk.node.base import BaseNode, NodeContext, NodeRetryPolicy
from dw_sdk.node.runner import run_node
from pydantic import BaseModel, Field


class Input(BaseModel):
    value: int = Field(ge=0)


class Output(BaseModel):
    doubled: int


class DoublingNode(BaseNode[Input, Output]):
    node_id = "doubling"
    input_schema = Input
    output_schema = Output

    def __init__(self) -> None:
        self.calls = 0  # test-only instrumentation, never execution state

    async def execute(self, input: Input, context: NodeContext) -> Output:
        self.calls += 1
        assert context.execution_id
        await asyncio.sleep(0)
        return Output(doubled=input.value * 2)


class BadOutputNode(BaseNode[Input, dict]):
    node_id = "bad-output"
    input_schema = Input
    output_schema = Output

    async def execute(self, input: Input, context: NodeContext) -> dict:
        return {"wrong": True}


class LeakyNode(BaseNode[Input, dict]):
    node_id = "leaky"
    input_schema = Input

    async def execute(self, input: Input, context: NodeContext) -> dict:
        # Execution-local mutation only; this must not leak into another context.
        context.execution.metadata["per_call"] = input.value
        return {"value": input.value}


def make_scope(harness, execution_id: str, attempt_id: str) -> AttemptScope:
    return AttemptScope(
        execution=ExecutionMetadata(
            package_id="p",
            graph_id="g",
            execution_id=execution_id,
            attempt_id=attempt_id,
        ),
        services=harness.services,
        deadline=__import__("dw_sdk.runtime.concurrency", fromlist=["Deadline"]).Deadline.after(10),
        cancellation=__import__(
            "dw_sdk.runtime.concurrency", fromlist=["CancellationHandle"]
        ).CancellationHandle(),
    )


async def test_node_input_output_validation(engine_factory):
    harness = await engine_factory()
    node = DoublingNode()
    result = await run_node(node, {"value": 4}, make_scope(harness, "e1", "a1").context_for(node))
    assert result == {"doubled": 8}
    with pytest.raises(TechnicalError) as invalid_input:
        await run_node(node, {"value": -1}, make_scope(harness, "e1", "a1").context_for(node))
    assert invalid_input.value.category.value == "validation"

    with pytest.raises(TechnicalError) as invalid_output:
        await run_node(
            BadOutputNode(), {"value": 1}, make_scope(harness, "e1", "a1").context_for("bad")
        )
    assert invalid_output.value.category.value == "validation"


async def test_fresh_context_per_execution_and_no_state_leak(engine_factory):
    harness = await engine_factory()
    node = LeakyNode()
    scope_a = make_scope(harness, "exec-a", "attempt-a")
    scope_b = make_scope(harness, "exec-b", "attempt-b")
    ctx_a = scope_a.context_for(node)
    ctx_b = scope_b.context_for(node)
    assert ctx_a is not ctx_b
    await run_node(node, {"value": 1}, ctx_a)
    await run_node(node, {"value": 2}, ctx_b)
    assert ctx_a.execution.metadata["per_call"] == 1
    assert ctx_b.execution.metadata["per_call"] == 2
    assert ctx_a.execution.execution_id == "exec-a"
    assert ctx_b.execution.execution_id == "exec-b"


async def test_concurrent_nodes_do_not_share_context(engine_factory):
    harness = await engine_factory()
    node = DoublingNode()

    async def execute(index: int):
        scope = make_scope(harness, f"exec-{index}", f"attempt-{index}")
        return await run_node(node, {"value": index}, scope.context_for(node))

    results = await asyncio.gather(*(execute(index) for index in range(20)))
    assert results == [{"doubled": index * 2} for index in range(20)]
    assert node.calls == 20


async def test_call_tool_uses_stable_key_and_cancellation_fence(engine_factory):
    from dw_sdk.testing.fakes import FakeToolInvoker

    harness = await engine_factory()
    tools = FakeToolInvoker({"demo.tool": {"ok": True}})
    harness.services.tools = tools
    scope = make_scope(harness, "exec-side-effect", "attempt-1")
    context = scope.context_for("demo-node")

    result = await context.call_tool("demo.tool", {"x": 1}, operation="send")
    assert result.content == {"ok": True}
    assert tools.calls[-1][2] == "exec-side-effect:demo-node:send"

    await context.call_tool("demo.tool", {"x": 2}, idempotency_key="explicit-key")
    assert tools.calls[-1][2] == "explicit-key"

    calls_before = len(tools.calls)
    context.cancellation.cancel()
    with pytest.raises(TechnicalError) as error:
        await context.call_tool("demo.tool", {"x": 3})
    assert error.value.category.value == "cancellation"
    assert len(tools.calls) == calls_before


async def test_scoped_correlation_id_is_execution_scoped(engine_factory):
    harness = await engine_factory()
    context = make_scope(harness, "exec-scope", "attempt-1").context_for("wait")
    assert context.scoped_correlation_id("thread-1") == "exec-scope:thread-1"
    assert context.scoped_correlation_id("thread-1") != context.scoped_correlation_id("thread-2")
    with pytest.raises(ValueError):
        context.scoped_correlation_id("")


class FlakyNode(BaseNode[Input, Output]):
    node_id = "flaky"
    input_schema = Input
    output_schema = Output
    retry_policy = NodeRetryPolicy(max_attempts=2, backoff_seconds=0)

    def __init__(self) -> None:
        self.calls = 0

    async def execute(self, input: Input, context: NodeContext) -> Output:
        self.calls += 1
        if self.calls == 1:
            raise TechnicalError(ErrorCategory.LLM, "temporary", retryable=True)
        return Output(doubled=input.value * 2)


async def test_node_retry_policy_retries_retryable_errors(engine_factory):
    harness = await engine_factory()
    node = FlakyNode()
    result = await run_node(
        node, {"value": 3}, make_scope(harness, "e1", "a1").context_for(node)
    )
    assert result == {"doubled": 6}
    assert node.calls == 2


class RecordingHooks:
    def __init__(self) -> None:
        self.events: list[str] = []

    async def before_node(self, node, input, context) -> None:
        self.events.append("before")

    async def after_node(self, node, output, context) -> None:
        self.events.append("after")

    async def on_error(self, node, error, context) -> None:
        self.events.append("error")


async def test_node_hooks_run_around_execution(engine_factory):
    harness = await engine_factory()
    hooks = RecordingHooks()
    node = DoublingNode()
    services = replace(harness.services, node_hooks=hooks)
    scope = AttemptScope(
        execution=ExecutionMetadata(
            package_id="p", graph_id="g", execution_id="e-hook", attempt_id="a-hook"
        ),
        services=services,
        deadline=__import__("dw_sdk.runtime.concurrency", fromlist=["Deadline"]).Deadline.after(10),
        cancellation=__import__(
            "dw_sdk.runtime.concurrency", fromlist=["CancellationHandle"]
        ).CancellationHandle(),
    )
    result = await run_node(node, {"value": 2}, scope.context_for(node))
    assert result == {"doubled": 4}
    assert hooks.events == ["before", "after"]
