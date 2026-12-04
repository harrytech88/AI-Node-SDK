# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

from dw_sdk.config.schemas import FlowableSettings
from dw_sdk.contracts.envelopes import (
    ErrorInfo,
    GraphResult,
    ResultStatus,
    SuspensionMode,
    SuspensionReceipt,
)
from dw_sdk.integrations.flowable.client import FlowableTask
from dw_sdk.integrations.flowable.worker import FlowableWorker


class FakeFlowableClient:
    def __init__(self) -> None:
        self.completed: list[tuple[str, dict]] = []
        self.bpmn_errors: list[tuple[str, str, str]] = []
        self.failures: list[tuple[str, dict]] = []
        self.unlocked: list[str] = []

    async def complete(self, task_id: str, variables: dict) -> None:
        self.completed.append((task_id, variables))

    async def bpmn_error(self, task_id: str, *, error_code: str, error_message: str, variables=None) -> None:
        self.bpmn_errors.append((task_id, error_code, error_message))

    async def failure(self, task_id: str, *, error_message: str, retries: int = 0, **kwargs) -> None:
        self.failures.append((task_id, {"message": error_message, "retries": retries, **kwargs}))

    async def extend_lock(self, *args, **kwargs) -> None:
        return None

    async def unlock(self, task_id: str) -> None:
        self.unlocked.append(task_id)


def make_task() -> FlowableTask:
    return FlowableTask(
        id="task-1",
        topicName="dw-ai",
        variables={
            "graph_id": {"type": "string", "value": "g"},
            "input": {"type": "json", "value": {}},
        },
    )


async def test_worker_maps_completed_result():
    client = FakeFlowableClient()
    settings = FlowableSettings(enabled=True, lock_seconds=10, retry_count=3)

    async def handler(invocation):
        return GraphResult(
            status=ResultStatus.COMPLETED,
            execution_id="exec-1",
            attempt_id="a1",
            output={"ok": True},
        )

    worker = FlowableWorker(client, handler, settings)
    await worker.process_task(make_task())
    assert client.completed
    variables = client.completed[0][1]
    assert variables["ai_status"] == "completed"
    assert variables["output"] == {"ok": True}


async def test_worker_maps_suspended_result():
    client = FakeFlowableClient()
    settings = FlowableSettings(enabled=True, lock_seconds=10)

    async def handler(invocation):
        return GraphResult(
            status=ResultStatus.SUSPENDED,
            execution_id="exec-1",
            suspensions=[
                SuspensionReceipt(
                    correlation_id="corr-1",
                    event_type="reply",
                    mode=SuspensionMode.EXTERNAL,
                )
            ],
        )

    worker = FlowableWorker(client, handler, settings)
    await worker.process_task(make_task())
    variables = client.completed[0][1]
    assert variables["ai_status"] == "suspended"
    assert variables["correlation_id"] == "corr-1"


async def test_worker_maps_business_and_technical_errors():
    settings = FlowableSettings(enabled=True, lock_seconds=10, retry_count=3)

    async def business_handler(invocation):
        return GraphResult(
            status=ResultStatus.BUSINESS_ERROR,
            execution_id="exec-1",
            error=ErrorInfo(
                code="REJECTED",
                message="rejected",
                retryable=False,
                bpmn_error_code="BPMN_REJECTED",
            ),
        )

    client = FakeFlowableClient()
    worker = FlowableWorker(client, business_handler, settings)
    await worker.process_task(make_task())
    assert client.bpmn_errors[0][1] == "BPMN_REJECTED"

    async def technical_handler(invocation):
        return GraphResult(
            status=ResultStatus.TECHNICAL_ERROR,
            execution_id="exec-1",
            error=ErrorInfo(code="LLM_ERROR", message="temporary", retryable=True),
        )

    client2 = FakeFlowableClient()
    worker2 = FlowableWorker(client2, technical_handler, settings)
    await worker2.process_task(make_task())
    assert client2.failures[0][1]["retries"] == 3


async def test_worker_maps_handler_exception_to_failure():
    client = FakeFlowableClient()
    settings = FlowableSettings(enabled=True, lock_seconds=10, retry_count=1)

    async def handler(invocation):
        raise RuntimeError("boom")

    worker = FlowableWorker(client, handler, settings)
    await worker.process_task(make_task())
    assert client.failures[0][1]["retries"] == 0


async def test_worker_unlocks_task_when_cancelled():
    import asyncio

    client = FakeFlowableClient()
    settings = FlowableSettings(enabled=True, lock_seconds=10)

    started = asyncio.Event()

    async def handler(invocation):
        started.set()
        await asyncio.sleep(30)

    worker = FlowableWorker(client, handler, settings)
    task = asyncio.create_task(worker.process_task(make_task()))
    await started.wait()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    assert client.unlocked == ["task-1"]
