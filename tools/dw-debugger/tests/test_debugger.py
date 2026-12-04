# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Tests for the standalone DW debugger backend."""

from __future__ import annotations

import httpx
from dw_debugger.app import Settings, create_app


def ai_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/v1/executions":
        return httpx.Response(
            200,
            json={
                "executions": [
                    {
                        "execution_id": "exec-1",
                        "graph_id": "document-review",
                        "status": "WAITING_HUMAN",
                        "attempt_count": 1,
                    }
                ]
            },
        )
    if path == "/v1/executions/exec-1":
        return httpx.Response(
            200,
            json={
                "execution_id": "exec-1",
                "graph_id": "document-review",
                "status": "WAITING_HUMAN",
                "attempt_count": 1,
                "metadata": {"flowable_process_instance_id": "proc-1"},
            },
        )
    if path == "/v1/debug/executions/exec-1/trace":
        return httpx.Response(
            200,
            json={
                "execution": {"execution_id": "exec-1"},
                "attempts": [{"attempt_id": "attempt-1"}],
                "events": [
                    {
                        "execution_id": "exec-1",
                        "attempt_id": "attempt-1",
                        "graph_id": "document-review",
                        "node_id": "load-document",
                        "event_type": "node.end",
                        "status": "ok",
                        "duration_ms": 5.0,
                        "input": {"document_id": "doc-1"},
                        "output": {"document_text": "hello"},
                    }
                ],
            },
        )
    if path == "/v1/debug/executions/exec-1/state":
        return httpx.Response(
            200,
            json={"execution_id": "exec-1", "values": {"document_id": "doc-1"}, "next": []},
        )
    return httpx.Response(404, json={"detail": "not_found"})


def flowable_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path.replace("/flowable-rest/service", "")
    if path == "/runtime/process-instances/proc-1":
        return httpx.Response(
            200,
            json={
                "id": "proc-1",
                "name": "DW review",
                "processDefinitionName": "DW demo",
                "businessKey": "exec-1",
            },
        )
    if path == "/runtime/process-instances/proc-1/variables":
        return httpx.Response(
            200,
            json=[{"name": "ai_status", "type": "string", "value": "suspended"}],
        )
    if path == "/history/historic-activity-instances":
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "activityId": "reviewAi",
                        "activityName": "AI review",
                        "activityType": "serviceTask",
                        "startTime": "2026-12-03T00:00:00Z",
                        "endTime": "2026-12-03T00:00:01Z",
                        "durationInMillis": 1000,
                    }
                ]
            },
        )
    if path == "/runtime/tasks":
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "task-1",
                        "name": "Human review",
                        "assignee": "demo",
                        "endTime": None,
                    }
                ]
            },
        )
    return httpx.Response(404, json={"detail": "not_found"})


def make_client() -> httpx.AsyncClient:
    app = create_app(
        settings=Settings(
            ai_node_url="http://ai",
            ai_debug_token="debug-token",
            flowable_url="http://flowable/flowable-rest/service",
        ),
        ai_transport=httpx.MockTransport(ai_handler),
        flowable_transport=httpx.MockTransport(flowable_handler),
    )
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://debugger"
    )


async def test_debug_case_combines_ai_trace_and_flowable_process():
    client = make_client()
    try:
        response = await client.get("/api/debug/case", params={"execution_id": "exec-1"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ai"]["execution"]["status"] == "WAITING_HUMAN"
        assert body["ai"]["events"][0]["node_id"] == "load-document"
        assert body["ai"]["state"]["values"]["document_id"] == "doc-1"
        assert body["flowable"]["found"] is True
        assert body["flowable"]["process"]["id"] == "proc-1"
        assert body["flowable"]["activities"][0]["activityId"] == "reviewAi"
        assert body["flowable"]["tasks"][0]["id"] == "task-1"
        assert body["errors"] == []
    finally:
        await client.aclose()


async def test_debugger_case_can_search_by_process_instance():
    client = make_client()
    try:
        response = await client.get(
            "/api/debug/case", params={"process_instance_id": "proc-1"}
        )
        assert response.status_code == 200
        body = response.json()
        assert body["flowable"]["found"] is True
        assert body["ai"] == {}
    finally:
        await client.aclose()


async def test_debugger_lists_ai_executions_and_serves_ui():
    client = make_client()
    try:
        executions = await client.get("/api/ai/executions")
        assert executions.status_code == 200
        assert executions.json()["executions"][0]["execution_id"] == "exec-1"
        page = await client.get("/")
        assert page.status_code == 200
        assert "DW Debugger" in page.text
        assert "Flowable" in page.text
    finally:
        await client.aclose()


async def test_debugger_reports_ai_service_errors():
    def failing_ai(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"detail": "debug_disabled"})

    app = create_app(
        settings=Settings(ai_node_url="http://ai"),
        ai_transport=httpx.MockTransport(failing_ai),
        flowable_transport=httpx.MockTransport(flowable_handler),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://debugger"
    ) as client:
        response = await client.get("/api/debug/case", params={"execution_id": "exec-1"})
        assert response.status_code == 200
        body = response.json()
        assert any("ai_execution" in item for item in body["errors"])
        assert any("ai_trace" in item for item in body["errors"])


async def test_debugger_token_auth_protects_api():
    app = create_app(
        settings=Settings(
            ai_node_url="http://ai",
            flowable_url="http://flowable/flowable-rest/service",
            debugger_api_token="debugger-secret",
        ),
        ai_transport=httpx.MockTransport(ai_handler),
        flowable_transport=httpx.MockTransport(flowable_handler),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://debugger"
    ) as client:
        assert (await client.get("/healthz")).status_code == 200
        assert (await client.get("/api/config")).status_code == 401
        authorized = await client.get(
            "/api/config", headers={"x-debugger-token": "debugger-secret"}
        )
        assert authorized.status_code == 200
