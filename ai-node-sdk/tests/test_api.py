# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from ai_node_service.app import create_app
from ai_node_service.runtime.service import ServiceRuntime
from ai_node_service.settings import load_app_settings
from dw_sdk.artifacts.store import LocalArtifactStore
from dw_sdk.llm.service import LLMService
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.testing.fakes import FakeToolInvoker, ScriptedLLMProvider
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr

EXAMPLE = Path(__file__).parents[2] / "example"
LOW_RISK_ANALYSIS = {
    "summary": "Low-risk agreement.",
    "risk_score": 12,
    "issues": [],
    "recommendation": "approve",
}


@pytest.fixture
async def api_client(tmp_path):
    settings = load_app_settings([EXAMPLE / "dw.yaml"])
    settings.artifacts.base_dir = str(tmp_path / "artifacts")
    settings.events.insecure_dev_mode = True
    settings.llm.max_retries = 0
    llm = LLMService(
        ScriptedLLMProvider([json.dumps(LOW_RISK_ANALYSIS)] * 10),
        settings.llm,
        telemetry=Telemetry(enabled=False),
    )
    tools = FakeToolInvoker(
        {
            "compliance.lookup": {"result": "pass"},
            "teams.send_message": {"message_id": "m1", "thread_id": "thread-1"},
        }
    )
    artifacts = LocalArtifactStore(settings.artifacts)
    runtime = ServiceRuntime(
        settings,
        store=__import__("dw_sdk.execution.memory", fromlist=["MemoryExecutionStore"]).MemoryExecutionStore(),
        checkpointer=InMemorySaver(),
        llm=llm,
        tools=tools,
        artifacts=artifacts,
        telemetry=Telemetry(enabled=False),
        start_workers=False,
    )
    await runtime.start()
    app = create_app(runtime=runtime, settings=settings, start_workers=False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, runtime
    await runtime.stop()


async def test_health_readiness_package_and_invocation(api_client):
    client, runtime = api_client
    assert (await client.get("/healthz")).json() == {"status": "ok"}
    ready = await client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["ready"] is True
    package = (await client.get("/v1/package")).json()
    assert package["package_id"] == "sample-dw"
    assert "document-review" in package["graphs"]

    artifact = await runtime.services.artifacts.write(
        b"LOW_RISK agreement", filename="contract.txt"
    )
    response = await client.post(
        "/v1/invocations",
        json={
            "graph_id": "document-review",
            "execution_id": "api-exec-1",
            "input": {"document_id": "doc-api"},
            "artifacts": [artifact.model_dump(mode="json")],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "completed"
    assert body["execution_id"] == "api-exec-1"
    assert body["artifacts"]


async def test_api_validation_and_not_found(api_client):
    client, _ = api_client
    invalid = await client.post("/v1/invocations", json={"graph_id": "", "input": {}})
    assert invalid.status_code == 422
    unknown = await client.post("/v1/invocations", json={"graph_id": "nope", "input": {}})
    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "VALIDATION_ERROR"
    missing = await client.get("/v1/executions/nope")
    assert missing.status_code == 404


async def test_api_event_endpoint_and_execution_query(api_client):
    client, runtime = api_client
    start = await client.post(
        "/v1/invocations",
        json={
            "graph_id": "employee-followup",
            "execution_id": "api-followup-1",
            "input": {"employee_id": "e1", "message": "Ping"},
        },
    )
    assert start.status_code == 200, start.text
    assert start.json()["status"] == "suspended"

    event = {
        "event_id": "api-event-1",
        "correlation_id": "api-followup-1:thread-1",
        "event_type": "teams.message.received",
        "occurred_at": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).isoformat(),
        "payload": {"text": "Approved via API"},
    }
    response = await client.post("/v1/events", content=json.dumps(event).encode())
    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "dispatched"
    assert response.json()["result"]["status"] == "completed"

    execution = await client.get("/v1/executions/api-followup-1")
    assert execution.status_code == 200
    assert execution.json()["status"] == "COMPLETED"

    listing = await client.get("/v1/executions")
    assert listing.status_code == 200
    assert any(item["execution_id"] == "api-followup-1" for item in listing.json()["executions"])


async def test_api_resume_endpoint(api_client):
    client, _ = api_client
    start = await client.post(
        "/v1/invocations",
        json={
            "graph_id": "employee-followup",
            "execution_id": "api-followup-2",
            "input": {"employee_id": "e2", "message": "Ping"},
        },
    )
    assert start.json()["status"] == "suspended"
    resumed = await client.post(
        "/v1/invocations/api-followup-2/resume",
        json={
            "execution_id": "api-followup-2",
            "graph_id": "employee-followup",
            "resume_mode": "flowable",
            "event": {"type": "teams.message.received", "payload": {"text": "Flowable reply"}},
        },
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "completed"


async def test_api_cancel(api_client):
    client, _ = api_client
    start = await client.post(
        "/v1/invocations",
        json={
            "graph_id": "employee-followup",
            "execution_id": "api-followup-3",
            "input": {"employee_id": "e3", "message": "Ping"},
        },
    )
    assert start.json()["status"] == "suspended"
    cancelled = await client.post("/v1/executions/api-followup-3/cancel")
    assert cancelled.json()["cancelled"] is True
    execution = await client.get("/v1/executions/api-followup-3")
    assert execution.json()["status"] == "CANCELLED"


async def test_debug_trace_and_state_endpoints(api_client):
    client, runtime = api_client
    runtime.settings.debug.enabled = True
    runtime.settings.debug.capture_io = True
    response = await client.post(
        "/v1/invocations",
        json={
            "graph_id": "failure-demo",
            "execution_id": "api-trace-1",
            "input": {"mode": "success"},
        },
    )
    assert response.status_code == 200
    trace = await client.get("/v1/debug/executions/api-trace-1/trace")
    assert trace.status_code == 200, trace.text
    body = trace.json()
    assert body["execution"]["execution_id"] == "api-trace-1"
    assert body["attempts"]
    assert any(event["event_type"] == "node.end" for event in body["events"])
    assert any(event["event_type"] == "graph.end" for event in body["events"])

    state = await client.get("/v1/debug/executions/api-trace-1/state")
    assert state.status_code == 200
    assert state.json()["values"]["ok"] is True


async def test_debug_endpoints_are_disabled_by_default(api_client):
    client, _ = api_client
    response = await client.get("/v1/debug/executions/anything/trace")
    assert response.status_code == 404


async def test_api_token_auth_and_scope_enforcement(api_client):
    client, runtime = api_client
    runtime.settings.api.auth_mode = "token"
    runtime.settings.api.token = SecretStr("api-secret")
    runtime.settings.api.scopes = ["read"]

    missing = await client.get("/v1/executions")
    assert missing.status_code == 401

    forbidden = await client.post(
        "/v1/invocations",
        headers={"x-api-token": "api-secret"},
        json={"graph_id": "failure-demo", "input": {"mode": "success"}},
    )
    assert forbidden.status_code == 403
    assert "invoke" in forbidden.json()["detail"]

    allowed = await client.get(
        "/v1/executions", headers={"x-api-token": "api-secret"}
    )
    assert allowed.status_code == 200
    wrong = await client.get(
        "/v1/executions", headers={"x-api-token": "wrong"}
    )
    assert wrong.status_code == 401


async def test_api_body_limit_and_rate_limit(api_client):
    client, runtime = api_client
    runtime.settings.api.auth_mode = "none"
    runtime.settings.api.max_body_bytes = 64
    too_large = await client.post(
        "/v1/invocations",
        content=b'{"graph_id":"' + b"x" * 200 + b'","input":{}}',
        headers={"content-type": "application/json"},
    )
    assert too_large.status_code == 413

    runtime.settings.api.max_body_bytes = 1024 * 1024
    runtime.settings.api.rate_limit_per_minute = 1
    first = await client.get("/v1/executions")
    second = await client.get("/v1/executions")
    assert first.status_code == 200
    assert second.status_code == 429


async def test_metrics_endpoint_reports_http_requests(api_client):
    client, _ = api_client
    await client.get("/v1/executions")
    response = await client.get("/metrics")
    assert response.status_code == 200
    assert "http_requests_total" in response.text
    assert "http_request_duration_seconds_count" in response.text


async def test_api_async_invocation_returns_accepted_and_completes(api_client):
    from ai_node_service.runtime.async_invocation import AsyncInvocationWorker

    client, runtime = api_client
    response = await client.post(
        "/v1/invocations?mode=async",
        json={
            "graph_id": "failure-demo",
            "execution_id": "api-async-1",
            "input": {"mode": "success"},
        },
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "accepted"
    assert body["execution_id"] == "api-async-1"
    assert body["current_status"] == "PENDING"
    worker = AsyncInvocationWorker(
        settings=runtime.settings,
        store=runtime.store,
        engine=runtime.engine,
        telemetry=runtime.telemetry,
    )
    assert await worker.process_once() == 1
    result = await client.get("/v1/executions/api-async-1")
    assert result.status_code == 200
    assert result.json()["status"] == "COMPLETED"


async def test_api_async_invocation_can_be_disabled(api_client):
    client, runtime = api_client
    runtime.settings.runtime.async_invocation_enabled = False
    response = await client.post(
        "/v1/invocations?mode=async",
        json={"graph_id": "failure-demo", "input": {"mode": "success"}},
    )
    assert response.status_code == 409
