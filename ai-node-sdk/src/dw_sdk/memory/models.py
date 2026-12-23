# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Memory scope, entry, query and rendered-context models."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from dw_sdk.contracts.envelopes import ExecutionMetadata, new_id, utcnow


class MemoryScope(BaseModel):
    """Identity for a shared memory namespace.

    The package id keeps DWs isolated; ``scope_id`` is normally derived from a
    Flowable process instance id, an explicit ``memory_scope``, or the
    execution id fallback.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    package_id: str = Field(min_length=1)
    scope_id: str = Field(min_length=1)

    @classmethod
    def from_execution(cls, metadata: ExecutionMetadata) -> MemoryScope:
        explicit = metadata.metadata.get("memory_scope")
        if explicit is not None and str(explicit).strip():
            scope_id = str(explicit).strip()
        elif metadata.flowable_process_instance_id:
            scope_id = f"process:{metadata.flowable_process_instance_id}"
        elif metadata.metadata.get("flowable_process_instance_id"):
            scope_id = f"process:{metadata.metadata['flowable_process_instance_id']}"
        else:
            scope_id = f"execution:{metadata.execution_id}"
        return cls(package_id=metadata.package_id, scope_id=scope_id)

    @property
    def label(self) -> str:
        return f"{self.package_id}:{self.scope_id}"


class MemoryEntry(BaseModel):
    """One durable memory item."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("mem"))
    package_id: str = Field(min_length=1)
    scope_id: str = Field(min_length=1)
    namespace: str = Field(default="default", min_length=1)
    kind: str = Field(default="note", min_length=1)
    content: str = Field(min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    source_execution_id: str | None = None
    source_node_id: str | None = None
    dedupe_key: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime | None = None

    def is_expired(self, now: datetime | None = None) -> bool:
        if self.expires_at is None:
            return False
        return self.expires_at <= (now or utcnow())


class MemoryQuery(BaseModel):
    """Filter/order controls for loading memory entries."""

    model_config = ConfigDict(extra="forbid")

    namespace: str | None = None
    kinds: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    text: str | None = None
    limit: int = Field(default=100, ge=1, le=1000)
    include_expired: bool = False


class MemoryContext(BaseModel):
    """Selected memory entries plus prompt-ready text."""

    model_config = ConfigDict(extra="forbid")

    scope: MemoryScope
    entries: list[MemoryEntry] = Field(default_factory=list)
    text: str = ""
    truncated: bool = False
    max_chars: int | None = None

    def render(self) -> str:
        return self.text

    def __str__(self) -> str:
        return self.text
