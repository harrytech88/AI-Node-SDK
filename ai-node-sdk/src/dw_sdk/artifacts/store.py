"""Authorized artifact references and a local object-store adapter."""

from __future__ import annotations

import hashlib
import mimetypes
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import quote, unquote

from dw_sdk.config.schemas import ArtifactSettings
from dw_sdk.contracts.envelopes import ArtifactRef
from dw_sdk.errors.base import normalize_exception, resource_error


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
