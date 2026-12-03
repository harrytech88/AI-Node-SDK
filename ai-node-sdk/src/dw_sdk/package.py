"""Package entry-point contracts owned by the DW package (not a registry)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from dw_sdk.contracts.envelopes import ArtifactRef, ResumeMode
from dw_sdk.resources.manifest import PackageResourceResolver


@dataclass(frozen=True)
class ResourceRef:
    """Pinned reference to an immutable capability resource."""

    capability_id: str
    resource_id: str
    version: str


@dataclass
class GraphSpec:
    """Explicit package-owned mapping from a stable graph_id to a Graph builder."""

    graph_id: str
    builder: Callable[[Any, Any], Any]  # (GraphServices, checkpointer) -> compiled graph
    input_model: type[BaseModel] | None = None
    output_model: type[BaseModel] | None = None
    description: str | None = None
    allowed_resume_modes: frozenset[ResumeMode] = field(
        default_factory=lambda: frozenset({ResumeMode.EVENT, ResumeMode.FLOWABLE})
    )
    artifact_extractor: Callable[[dict[str, Any]], list[ArtifactRef]] | None = None
    input_schema_resource: ResourceRef | None = None
    output_schema_resource: ResourceRef | None = None


@dataclass
class DWPackage:
    package_id: str
    version: str
    graphs: dict[str, GraphSpec]
    resources: PackageResourceResolver
    description: str | None = None
    compatibility_id: str | None = None
    config: Mapping[str, Any] = field(default_factory=dict)

    def compute_compatibility_id(self) -> str:
        if self.compatibility_id:
            return self.compatibility_id
        graph_ids = ",".join(sorted(self.graphs))
        config_fingerprint = hashlib.sha256(
            json.dumps(self.config, sort_keys=True, default=str).encode()
        ).hexdigest()
        raw = (
            f"{self.package_id}:{self.version}:{graph_ids}:"
            f"{self.resources.fingerprint()}:{config_fingerprint}"
        ).encode()
        return hashlib.sha256(raw).hexdigest()[:32]

    def validate(self) -> None:
        if not self.package_id:
            raise ValueError("DWPackage.package_id is required")
        if not self.graphs:
            raise ValueError("DWPackage must expose at least one Graph")
        for graph_id, spec in self.graphs.items():
            if graph_id != spec.graph_id:
                raise ValueError(f"Graph mapping key {graph_id!r} does not match spec.graph_id")
            if not callable(spec.builder):
                raise ValueError(f"Graph {graph_id!r} has no callable builder")
            for field_name in ("input_schema_resource", "output_schema_resource"):
                ref = getattr(spec, field_name)
                if ref is not None:
                    self.resources.get_schema(
                        ref.capability_id, ref.resource_id, ref.version
                    )
        self.resources.load_all()
