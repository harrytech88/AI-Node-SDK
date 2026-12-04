# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json

import httpx
import pytest
from dw_sdk.config.schemas import FlowableSettings
from dw_sdk.integrations.flowable.client import FlowableClient, FlowableTask
from dw_sdk.integrations.flowable.mapper import parse_flowable_task


def task(variables: dict) -> FlowableTask:
    return FlowableTask(
        id="task-1",
        topicName="dw-ai",
        processInstanceId="proc-1",
        variables={key: {"type": "json" if isinstance(value, (dict, list)) else "string", "value": value} for key, value in variables.items()},
    )


def test_mapper_start_invocation():
    parsed = parse_flowable_task(
        task(
            {
                "graph_id": "document-review",
                "execution_id": "exec-1",
                "input": {"document_id": "doc-1"},
                "artifacts": [{"uri": "file://inputs/a.txt"}],
            }
        )
    )
    assert parsed.graph_id == "document-review"
    assert parsed.execution_id == "exec-1"
    assert parsed.input == {"document_id": "doc-1"}
    assert parsed.artifacts[0].uri == "file://inputs/a.txt"
    assert parsed.is_resume is False
    assert parsed.metadata["flowable_task_id"] == "task-1"


def test_mapper_resume_invocation():
    parsed = parse_flowable_task(
        task(
            {
                "graph_id": "employee-followup",
                "execution_id": "exec-1",
                "resume_mode": "flowable",
                "resume_event": {"type": "teams.message.received", "payload": {"text": "hi"}},
            }
        )
    )
    assert parsed.is_resume is True
    assert parsed.resume_event["payload"]["text"] == "hi"


def test_mapper_rejects_missing_graph_id():
    from dw_sdk.errors.base import TechnicalError

    with pytest.raises(TechnicalError):
        parse_flowable_task(task({"input": {}}))


async def test_client_fetch_complete_and_failure_protocol():
    calls: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = {}
        if request.content:
            import json

            body = json.loads(request.content)
        calls.append((request.url.path, body))
        if request.url.path.endswith("/fetchAndLock"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "t1",
                        "topicName": "dw-ai",
                        "variables": {"graph_id": {"type": "string", "value": "g"}},
                    }
                ],
            )
        return httpx.Response(204)

    settings = FlowableSettings(
        base_url="http://flowable/flowable-rest/service", protocol="external_task"
    )
    client = FlowableClient(settings, transport=httpx.MockTransport(handler))
    assert client.supports_lock_renewal is True
    tasks = await client.fetch_and_lock()
    assert tasks[0].id == "t1"
    await client.complete("t1", {"status": "completed", "output": {"ok": True}})
    await client.bpmn_error("t1", error_code="E", error_message="msg")
    await client.failure("t1", error_message="boom", retries=0)
    await client.extend_lock("t1")
    await client.unlock("t1")
    paths = [path for path, _ in calls]
    assert paths[0] == "/flowable-rest/service/external-task/fetchAndLock"
    assert any(path.endswith("/complete") for path in paths)
    assert any(path.endswith("/bpmnError") for path in paths)
    assert any(path.endswith("/failure") for path in paths)
    assert any(path.endswith("/extendLock") for path in paths)
    assert any(path.endswith("/unlock") for path in paths)
    complete = next(body for path, body in calls if path.endswith("/complete"))
    assert complete["variables"]["status"]["type"] == "string"
    assert complete["variables"]["output"]["type"] == "json"
    await client.close()


async def test_external_job_protocol_for_flowable_71():
    calls: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        calls.append((request.url.path, body))
        if request.url.path.endswith("/acquire/jobs"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "job-1",
                        "processInstanceId": "proc-1",
                        "executionId": "exec-1",
                        "variables": [
                            {"name": "graph_id", "type": "string", "value": "g"},
                            {"name": "input", "type": "string", "value": '{"x":1}'},
                        ],
                    }
                ],
            )
        return httpx.Response(204)

    settings = FlowableSettings(
        base_url="http://flowable/flowable-rest/service",
        protocol="external_job",
        lock_seconds=120,
    )
    client = FlowableClient(settings, transport=httpx.MockTransport(handler))
    assert client.supports_lock_renewal is False
    tasks = await client.fetch_and_lock()
    assert tasks[0].id == "job-1"
    assert tasks[0].process_instance_id == "proc-1"
    assert tasks[0].variable_values()["graph_id"] == "g"
    await client.complete("job-1", {"status": "completed", "output": {"ok": True}})
    await client.bpmn_error("job-1", error_code="E", error_message="ignored")
    await client.failure("job-1", error_message="boom", retries=0, retry_timeout_ms=5000)
    await client.extend_lock("job-1")
    await client.unlock("job-1")
    paths = [path for path, _ in calls]
    assert paths[0] == "/flowable-rest/external-job-api/acquire/jobs"
    assert paths[1].endswith("/acquire/jobs/job-1/complete")
    assert paths[2].endswith("/bpmnError")
    assert paths[3].endswith("/fail")
    assert paths[4].endswith("/unacquire/jobs/job-1")
    assert len(paths) == 5  # extendLock is a local no-op for external jobs
    acquire = calls[0][1]
    assert acquire["lockDuration"] == "PT120S"
    complete = calls[1][1]
    assert isinstance(complete["variables"], list)
    failure = calls[3][1]
    assert failure["retryTimeout"] == "PT5S"
    await client.close()
