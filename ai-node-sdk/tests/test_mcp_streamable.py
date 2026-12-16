# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json

import httpx
import pytest
from dw_sdk.config.schemas import MCPSettings
from dw_sdk.errors.base import TechnicalError
from dw_sdk.mcp.client import MCPToolClient


async def test_mcp_streamable_http_initializes_and_calls_tool():
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(payload)
        if payload["method"] == "initialize":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": payload["id"],
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "mock", "version": "1"},
                    },
                },
                headers={"mcp-session-id": "session-1"},
            )
        if payload["method"] == "notifications/initialized":
            return httpx.Response(202)
        if payload["method"] == "tools/call":
            assert request.headers["mcp-session-id"] == "session-1"
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": payload["id"],
                    "result": {
                        "content": [
                            {"type": "text", "text": '{"result": "pass", "score": 9}'}
                        ],
                        "isError": False,
                    },
                },
            )
        raise AssertionError(payload["method"])

    client = MCPToolClient(
        MCPSettings(
            base_url="http://mcp",
            transport="mcp_streamable_http",
            allowed_tools=["compliance.lookup"],
        ),
        transport=httpx.MockTransport(handler),
    )
    result = await client.invoke(
        "compliance.lookup", {"x": 1}, idempotency_key="idem-1"
    )
    assert result.content == {"result": "pass", "score": 9}
    assert [call["method"] for call in calls] == [
        "initialize",
        "notifications/initialized",
        "tools/call",
    ]
    assert calls[2]["params"]["_meta"]["idempotency_key"] == "idem-1"
    await client.close()


async def test_mcp_streamable_http_parses_sse_response():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if payload["method"] == "initialize":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": payload["id"],
                    "result": {"protocolVersion": "2025-03-26", "capabilities": {}},
                },
                headers={"mcp-session-id": "sse-session"},
            )
        if payload["method"] == "notifications/initialized":
            return httpx.Response(202)
        body = (
            "event: message\n"
            f"data: {json.dumps({'jsonrpc': '2.0', 'id': payload['id'], 'result': {'content': [{'type': 'text', 'text': 'ok'}]}})}\n\n"
        )
        return httpx.Response(
            200,
            content=body,
            headers={"content-type": "text/event-stream"},
        )

    client = MCPToolClient(
        MCPSettings(
            base_url="http://mcp",
            transport="mcp_streamable_http",
            allowed_tools=["t"],
        ),
        transport=httpx.MockTransport(handler),
    )
    result = await client.invoke("t", {})
    assert result.content == "ok"
    await client.close()


async def test_mcp_streamable_http_lists_tools_with_pagination_and_allowlist():
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(payload)
        if payload["method"] == "initialize":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": payload["id"],
                    "result": {"protocolVersion": "2025-03-26", "capabilities": {}},
                },
                headers={"mcp-session-id": "list-session"},
            )
        if payload["method"] == "notifications/initialized":
            return httpx.Response(202)
        if payload["method"] == "tools/list":
            cursor = payload.get("params", {}).get("cursor")
            if cursor is None:
                result = {
                    "tools": [
                        {
                            "name": "allowed.tool",
                            "description": "Allowed tool",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"x": {"type": "string"}},
                            },
                        },
                        {
                            "name": "hidden.tool",
                            "description": "Hidden tool",
                        },
                    ],
                    "nextCursor": "page-2",
                }
            else:
                assert cursor == "page-2"
                result = {
                    "tools": [
                        {
                            "name": "second.tool",
                            "description": "Second tool",
                            "inputSchema": {"type": "object", "properties": {}},
                        }
                    ]
                }
            return httpx.Response(
                200,
                json={"jsonrpc": "2.0", "id": payload["id"], "result": result},
            )
        raise AssertionError(payload["method"])

    client = MCPToolClient(
        MCPSettings(
            base_url="http://mcp",
            transport="mcp_streamable_http",
            allowed_tools=["allowed.tool", "second.tool"],
        ),
        transport=httpx.MockTransport(handler),
    )
    tools = await client.list_tools()
    assert [tool.name for tool in tools] == ["allowed.tool", "second.tool"]
    assert tools[0].description == "Allowed tool"
    assert tools[0].argument_schema()["properties"]["x"]["type"] == "string"
    assert [call["method"] for call in calls] == [
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/list",
    ]

    all_tools = await client.list_tools(allowed_only=False)
    assert [tool.name for tool in all_tools] == [
        "allowed.tool",
        "hidden.tool",
        "second.tool",
    ]
    await client.close()


async def test_platform_http_list_tools_is_explicitly_unsupported():
    client = MCPToolClient(
        MCPSettings(base_url="http://mcp", allowed_tools=["t"]),
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
    )
    with pytest.raises(TechnicalError) as error:
        await client.list_tools()
    assert error.value.code == "TOOL_LIST_UNSUPPORTED"
    await client.close()


async def test_mcp_streamable_http_rejects_error_result():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if payload["method"] == "initialize":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": payload["id"],
                    "result": {"protocolVersion": "2025-03-26", "capabilities": {}},
                },
                headers={"mcp-session-id": "session"},
            )
        if payload["method"] == "notifications/initialized":
            return httpx.Response(202)
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": payload["id"],
                "result": {"content": [], "isError": True},
            },
        )

    client = MCPToolClient(
        MCPSettings(
            base_url="http://mcp",
            transport="mcp_streamable_http",
            allowed_tools=["t"],
        ),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(TechnicalError):
        await client.invoke("t", {})
    await client.close()
