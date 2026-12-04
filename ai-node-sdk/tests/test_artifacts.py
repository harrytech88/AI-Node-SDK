# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import httpx
import pytest
from dw_sdk.artifacts.store import (
    DisabledArtifactStore,
    HttpArtifactStore,
    LocalArtifactStore,
    create_artifact_store,
)
from dw_sdk.config.schemas import ArtifactSettings
from dw_sdk.contracts.envelopes import ArtifactRef
from dw_sdk.errors.base import TechnicalError
from pydantic import SecretStr


def settings(**overrides) -> ArtifactSettings:
    values = {
        "provider": "http",
        "http_base_url": "https://objects.example.test/bucket",
        "allowed_uri_prefixes": ["https://objects.example.test/bucket/"],
        "http_token": SecretStr("token"),
    }
    values.update(overrides)
    return ArtifactSettings(**values)


async def test_http_artifact_read_info_and_write():
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url)))
        assert request.headers.get("authorization") == "Bearer token"
        if request.method == "GET":
            return httpx.Response(
                200,
                content=b"hello artifact",
                headers={"content-type": "text/plain"},
            )
        if request.method == "HEAD":
            return httpx.Response(
                200,
                headers={
                    "content-type": "text/plain",
                    "content-length": "15",
                    "etag": "sha256:abc",
                },
            )
        if request.method == "PUT":
            return httpx.Response(201, headers={"location": "https://objects.example.test/bucket/generated.txt"})
        raise AssertionError(request.method)

    store = HttpArtifactStore(settings(), transport=httpx.MockTransport(handler))
    ref = ArtifactRef(uri="https://objects.example.test/bucket/input.txt")
    assert await store.read(ref) == b"hello artifact"
    info = await store.info(ref)
    assert info.size == 15
    assert info.content_type == "text/plain"
    assert info.checksum == "sha256:abc"
    written = await store.write(b"data", filename="generated.txt")
    assert written.uri.endswith("/generated.txt")
    assert written.checksum.startswith("sha256:")
    assert ("PUT", "https://objects.example.test/bucket/generated.txt") in calls
    await store.close()


async def test_http_artifact_enforces_allowlist_and_size():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 20)

    store = HttpArtifactStore(
        settings(max_bytes=5), transport=httpx.MockTransport(handler)
    )
    with pytest.raises(TechnicalError):
        await store.read(ArtifactRef(uri="https://evil.example.test/secret"))
    with pytest.raises(TechnicalError):
        await store.read(
            ArtifactRef(uri="https://objects.example.test/bucket/large.txt")
        )
    await store.close()


def test_artifact_store_factory():
    assert isinstance(create_artifact_store(settings(provider="http")), HttpArtifactStore)
    assert isinstance(create_artifact_store(settings(provider="local", base_dir="/tmp/x")), LocalArtifactStore)
    assert isinstance(create_artifact_store(settings(enabled=False)), DisabledArtifactStore)
