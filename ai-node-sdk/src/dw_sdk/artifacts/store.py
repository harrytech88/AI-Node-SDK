# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Authorized artifact references and a local object-store adapter."""

from __future__ import annotations

import hashlib
import mimetypes
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import quote, unquote

import httpx

from dw_sdk.config.schemas import ArtifactSettings
from dw_sdk.contracts.envelopes import ArtifactRef
from dw_sdk.errors.base import TechnicalError, normalize_exception, resource_error


class ArtifactMetadata(Protocol):
    @property
    def uri(self) -> str: ...


@dataclass(frozen=True)
class ArtifactInfo:
    uri: str
    content_type: str | None
    size: int | None
    checksum: str | None
    metadata: dict


class DisabledArtifactStore:
    """Fails explicitly when artifact access is disabled by configuration."""

    async def read(self, ref: ArtifactRef, *, max_bytes: int | None = None) -> bytes:
        raise resource_error("Artifact access is disabled for this deployment", uri=ref.uri)

    async def info(self, ref: ArtifactRef) -> ArtifactInfo:
        raise resource_error("Artifact access is disabled for this deployment", uri=ref.uri)

    async def write(
        self,
        data: bytes,
        *,
        filename: str,
        content_type: str | None = None,
        metadata: dict | None = None,
    ) -> ArtifactRef:
        raise resource_error("Artifact access is disabled for this deployment")


class ArtifactStore(Protocol):
    async def read(self, ref: ArtifactRef, *, max_bytes: int | None = None) -> bytes: ...

    async def info(self, ref: ArtifactRef) -> ArtifactInfo: ...

    async def write(
        self,
        data: bytes,
        *,
        filename: str,
        content_type: str | None = None,
        metadata: dict | None = None,
    ) -> ArtifactRef: ...


class LocalArtifactStore:
    """File-backed local adapter used for development and the sample DW.

    URI form is ``file://<relative-path>``. Paths are confined to ``base_dir``.
    Access is additionally restricted by configured URI prefixes.
    """

    def __init__(self, settings: ArtifactSettings) -> None:
        self._settings = settings
        self._base = Path(settings.base_dir).expanduser().resolve()
        self._base.mkdir(parents=True, exist_ok=True)

    def _relative_path(self, ref: ArtifactRef) -> Path:
        prefix = f"{self._settings.uri_scheme}://"
        if not ref.uri.startswith(prefix):
            raise resource_error(
                "Artifact URI is not handled by this store",
                uri=ref.uri,
                expected_scheme=self._settings.uri_scheme,
            )
        allowed = self._settings.allowed_uri_prefixes
        if allowed and not any(ref.uri.startswith(item) for item in allowed):
            raise resource_error("Artifact access is not authorized", uri=ref.uri)
        relative = unquote(ref.uri[len(prefix) :]).lstrip("/")
        path = (self._base / relative).resolve()
        try:
            path.relative_to(self._base)
        except ValueError as exc:
            raise resource_error("Artifact path escapes the artifact store", uri=ref.uri) from exc
        return path

    async def read(self, ref: ArtifactRef, *, max_bytes: int | None = None) -> bytes:
        path = self._relative_path(ref)
        if not path.is_file():
            raise resource_error("Artifact does not exist", uri=ref.uri)
        size = path.stat().st_size
        limit = min(max_bytes or self._settings.max_bytes, self._settings.max_bytes)
        if size > limit:
            raise resource_error(
                "Artifact exceeds the configured size limit", uri=ref.uri, size=size, limit=limit
            )
        try:
            return path.read_bytes()
        except OSError as exc:
            raise normalize_exception(exc, operation="artifact.read") from exc

    async def info(self, ref: ArtifactRef) -> ArtifactInfo:
        path = self._relative_path(ref)
        if not path.is_file():
            raise resource_error("Artifact does not exist", uri=ref.uri)
        stat = path.stat()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return ArtifactInfo(
            uri=ref.uri,
            content_type=ref.content_type or mimetypes.guess_type(path.name)[0],
            size=stat.st_size,
            checksum=f"sha256:{digest}",
            metadata={"filename": path.name},
        )

    async def write(
        self,
        data: bytes,
        *,
        filename: str,
        content_type: str | None = None,
        metadata: dict | None = None,
    ) -> ArtifactRef:
        if len(data) > self._settings.max_bytes:
            raise resource_error(
                "Artifact exceeds the configured size limit", size=len(data), limit=self._settings.max_bytes
            )
        safe_name = Path(filename).name or "artifact.bin"
        digest = hashlib.sha256(data).hexdigest()
        target = (self._base / "generated" / f"{digest[:16]}-{safe_name}").resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        relative = target.relative_to(self._base)
        return ArtifactRef(
            uri=f"{self._settings.uri_scheme}://{quote(str(relative))}",
            content_type=content_type or mimetypes.guess_type(safe_name)[0],
            size=len(data),
            checksum=f"sha256:{digest}",
            metadata=metadata or {},
        )


class HttpArtifactStore:
    """HTTP(S) object-store adapter.

    Works with a generic object-store gateway and with S3-compatible presigned
    GET/PUT URLs. Writes go to ``http_base_url/<filename>``; reads accept any
    absolute http(s) URI allowed by ``allowed_uri_prefixes``.
    """

    def __init__(
        self,
        settings: ArtifactSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(
            timeout=settings.http_timeout_seconds, transport=transport
        )

    def _headers(self) -> dict[str, str]:
        if self._settings.http_token:
            return {
                "authorization": f"Bearer {self._settings.http_token.get_secret_value()}"
            }
        return {}

    def _authorize(self, uri: str) -> None:
        if not uri.startswith(("http://", "https://")):
            raise resource_error(
                "HTTP artifact store only handles http(s) URIs", uri=uri
            )
        allowed = self._settings.allowed_uri_prefixes
        if allowed and not any(uri.startswith(prefix) for prefix in allowed):
            raise resource_error("Artifact access is not authorized", uri=uri)

    async def read(self, ref: ArtifactRef, *, max_bytes: int | None = None) -> bytes:
        self._authorize(ref.uri)
        limit = min(max_bytes or self._settings.max_bytes, self._settings.max_bytes)
        chunks: list[bytes] = []
        total = 0
        try:
            async with self._client.stream(
                "GET", ref.uri, headers=self._headers()
            ) as response:
                response.raise_for_status()
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > limit:
                        raise resource_error(
                            "Artifact exceeds the configured size limit",
                            uri=ref.uri,
                            size=total,
                            limit=limit,
                        )
                    chunks.append(chunk)
        except TechnicalError:
            raise
        except Exception as exc:
            raise normalize_exception(exc, operation="artifact.http.read") from exc
        return b"".join(chunks)

    async def info(self, ref: ArtifactRef) -> ArtifactInfo:
        self._authorize(ref.uri)
        try:
            response = await self._client.head(ref.uri, headers=self._headers())
            response.raise_for_status()
        except Exception as exc:
            raise normalize_exception(exc, operation="artifact.http.info") from exc
        content_length = response.headers.get("content-length")
        etag = response.headers.get("etag", "").strip('"')
        return ArtifactInfo(
            uri=ref.uri,
            content_type=response.headers.get("content-type"),
            size=int(content_length) if content_length and content_length.isdigit() else None,
            checksum=etag if etag.startswith("sha256:") else None,
            metadata={"source": "http"},
        )

    async def write(
        self,
        data: bytes,
        *,
        filename: str,
        content_type: str | None = None,
        metadata: dict | None = None,
    ) -> ArtifactRef:
        if len(data) > self._settings.max_bytes:
            raise resource_error(
                "Artifact exceeds the configured size limit",
                size=len(data),
                limit=self._settings.max_bytes,
            )
        if not self._settings.http_base_url:
            raise resource_error(
                "artifacts.http_base_url is required to write HTTP artifacts"
            )
        safe_name = Path(filename).name or "artifact.bin"
        target = f"{self._settings.http_base_url.rstrip('/')}/{quote(safe_name)}"
        digest = hashlib.sha256(data).hexdigest()
        headers = {
            **self._headers(),
            "content-type": content_type or mimetypes.guess_type(safe_name)[0] or "application/octet-stream",
            "x-checksum-sha256": digest,
        }
        try:
            response = await self._client.put(target, content=data, headers=headers)
            response.raise_for_status()
        except Exception as exc:
            raise normalize_exception(exc, operation="artifact.http.write") from exc
        uri = response.headers.get("location") or target
        return ArtifactRef(
            uri=uri,
            content_type=headers["content-type"],
            size=len(data),
            checksum=f"sha256:{digest}",
            metadata=metadata or {},
        )

    async def close(self) -> None:
        await self._client.aclose()


def create_artifact_store(settings: ArtifactSettings) -> ArtifactStore:
    if not settings.enabled:
        return DisabledArtifactStore()
    if settings.provider == "http":
        return HttpArtifactStore(settings)
    return LocalArtifactStore(settings)

