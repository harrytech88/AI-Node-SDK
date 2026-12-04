# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import httpx
import pytest
from dw_sdk.artifacts.store import LocalArtifactStore
from dw_sdk.config.schemas import ArtifactSettings, MCPSettings
from dw_sdk.contracts.envelopes import ArtifactRef
from dw_sdk.errors.base import TechnicalError
from dw_sdk.mcp.client import MCPToolClient


async def test_mcp_allows_declared_tool_and_normalizes_response():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/tools/compliance.lookup/invoke"
        return httpx.Response(200, json={"content": {"result": "pass"}, "metadata": {"m": 1}})

    client = MCPToolClient(
        MCPSettings(base_url="http://mcp", allowed_tools=["compliance.lookup"]),
        transport=httpx.MockTransport(handler),
    )
    result = await client.invoke("compliance.lookup", {"x": 1}, idempotency_key="k")
    assert result.content == {"result": "pass"}
    assert result.metadata == {"m": 1}
    await client.close()


async def test_mcp_rejects_undeclared_tool_before_network():
    client = MCPToolClient(
        MCPSettings(base_url="http://mcp", allowed_tools=[]),
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
    )
    with pytest.raises(TechnicalError) as error:
        await client.invoke("dangerous.tool", {})
    assert error.value.code == "TOOL_UNAUTHORIZED"
    await client.close()


async def test_mcp_retries_transient_server_error():
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(503, json={"detail": "unavailable"})
        return httpx.Response(200, json={"content": "ok"})

    client = MCPToolClient(
        MCPSettings(base_url="http://mcp", allowed_tools=["t"], max_retries=1),
        transport=httpx.MockTransport(handler),
    )
    result = await client.invoke("t", {})
    assert result.content == "ok"
    assert calls["count"] == 2
    await client.close()


async def test_artifact_store_round_trip_and_authorization(tmp_path):
    settings = ArtifactSettings(
        base_dir=str(tmp_path), allowed_uri_prefixes=["file://inputs/", "file://generated/"]
    )
    store = LocalArtifactStore(settings)
    ref = await store.write(b"hello", filename="hello.txt", content_type="text/plain")
    assert ref.uri.startswith("file://generated/")
    assert ref.size == 5
    assert await store.read(ref) == b"hello"
    info = await store.info(ref)
    assert info.checksum.startswith("sha256:")
    assert info.content_type == "text/plain"


async def test_artifact_store_rejects_unauthorized_and_traversal(tmp_path):
    settings = ArtifactSettings(base_dir=str(tmp_path), allowed_uri_prefixes=["file://inputs/"])
    store = LocalArtifactStore(settings)
    with pytest.raises(TechnicalError):
        await store.read(ArtifactRef(uri="file://generated/x.txt"))
    with pytest.raises(TechnicalError):
        await store.read(ArtifactRef(uri="file://../outside.txt"))


async def test_artifact_size_limit(tmp_path):
    settings = ArtifactSettings(base_dir=str(tmp_path), max_bytes=4)
    store = LocalArtifactStore(settings)
    with pytest.raises(TechnicalError):
        await store.write(b"too long", filename="x.txt")
