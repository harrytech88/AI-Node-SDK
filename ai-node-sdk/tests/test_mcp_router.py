# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json

import httpx
import pytest
from dw_sdk.config.schemas import MCPServerSettings, MCPSettings
from dw_sdk.errors.base import TechnicalError
from dw_sdk.mcp.router import MCPToolRouter, create_mcp_tool_invoker


def _platform_handler(server: str):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.startswith("/v1/tools/")
        return httpx.Response(200, json={"content": {"server": server}})

    return handler


async def test_router_routes_tools_by_allowed_tools_and_rejects_unknown():
    servers = {
        "crm": MCPServerSettings(
            base_url="http://crm",
            allowed_tools=["crm.lookup"],
        ),
        "kb": MCPServerSettings(
            base_url="http://kb",
            allowed_tools=["kb.search"],
        ),
    }
    router = MCPToolRouter(
        servers,
        transports={
            "crm": httpx.MockTransport(_platform_handler("crm")),
            "kb": httpx.MockTransport(_platform_handler("kb")),
        },
    )
    assert router.routes == {"crm.lookup": "crm", "kb.search": "kb"}
    assert router.server_for("crm.lookup") == "crm"

    crm_result = await router.invoke("crm.lookup", {"id": "c1"}, idempotency_key="k1")
    assert crm_result.content == {"server": "crm"}
    kb_result = await router.invoke("kb.search", {"q": "returns"}, idempotency_key="k2")
    assert kb_result.content == {"server": "kb"}

    with pytest.raises(TechnicalError) as error:
        await router.invoke("unknown.tool", {})
    assert error.value.code == "TOOL_UNAUTHORIZED"
    await router.close()


async def test_router_lists_tools_from_multiple_streamable_servers():
    def handler_for(server: str):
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
                    headers={"mcp-session-id": f"session-{server}"},
                )
            if payload["method"] == "notifications/initialized":
                return httpx.Response(202)
            if payload["method"] == "tools/list":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": payload["id"],
                        "result": {
                            "tools": [
                                {
                                    "name": f"{server}.tool",
                                    "description": f"{server} tool",
                                    "inputSchema": {
                                        "type": "object",
                                        "properties": {"q": {"type": "string"}},
                                    },
                                }
                            ]
                        },
                    },
                )
            raise AssertionError(payload["method"])

        return handler

    router = MCPToolRouter(
        {
            "alpha": MCPServerSettings(
                transport="mcp_streamable_http",
                base_url="http://alpha",
                allowed_tools=["alpha.tool"],
            ),
            "beta": MCPServerSettings(
                transport="mcp_streamable_http",
                base_url="http://beta",
                allowed_tools=["beta.tool"],
            ),
        },
        transports={
            "alpha": httpx.MockTransport(handler_for("alpha")),
            "beta": httpx.MockTransport(handler_for("beta")),
        },
    )
    specs = await router.list_tools()
    assert [spec.name for spec in specs] == ["alpha.tool", "beta.tool"]
    assert specs[0].metadata["mcp_server"] == "alpha"
    assert specs[1].metadata["mcp_server"] == "beta"
    await router.close()


def test_mcp_config_rejects_duplicate_and_legacy_multi_server_combo():
    with pytest.raises(ValueError):
        MCPSettings(
            enabled=True,
            servers={
                "a": MCPServerSettings(base_url="http://a", allowed_tools=["same"]),
                "b": MCPServerSettings(base_url="http://b", allowed_tools=["same"]),
            },
        )
    with pytest.raises(ValueError):
        MCPSettings(
            enabled=True,
            base_url="http://legacy",
            servers={
                "a": MCPServerSettings(base_url="http://a", allowed_tools=["x"]),
            },
        )
    with pytest.raises(ValueError):
        MCPSettings(
            enabled=True,
            servers={"a": MCPServerSettings(base_url="", allowed_tools=["x"])},
        )


async def test_create_mcp_tool_invoker_uses_router_for_servers():
    settings = MCPSettings(
        enabled=True,
        servers={"a": MCPServerSettings(base_url="http://a", allowed_tools=["x"])},
    )
    invoker = create_mcp_tool_invoker(settings)
    assert isinstance(invoker, MCPToolRouter)
    await invoker.close()
