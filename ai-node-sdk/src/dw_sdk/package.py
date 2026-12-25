# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Package entry-point contracts owned by the DW package (not a registry)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import Version
from pydantic import BaseModel

from dw_sdk.contracts.envelopes import ArtifactRef, ResumeMode
from dw_sdk.resources.manifest import PackageResourceResolver
from dw_sdk.skills import AgentsInstructions, SkillCatalog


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
    api_version: str = "dw-sdk/v1"
    requires_sdk: str = ">=2.0,<3.0"
    description: str | None = None
    compatibility_id: str | None = None
    config: Mapping[str, Any] = field(default_factory=dict)
    skills: SkillCatalog = field(default_factory=SkillCatalog)
    agents_md: AgentsInstructions = field(default_factory=AgentsInstructions)

    def compute_compatibility_id(self) -> str:
        if self.compatibility_id:
            return self.compatibility_id
        graph_ids = ",".join(sorted(self.graphs))
        config_fingerprint = hashlib.sha256(
            json.dumps(self.config, sort_keys=True, default=str).encode()
        ).hexdigest()
        raw = (
            f"{self.package_id}:{self.version}:{self.api_version}:"
            f"{self.requires_sdk}:{graph_ids}:"
            f"{self.resources.fingerprint()}:{self.skills.fingerprint()}:"
            f"{self.agents_md.fingerprint()}:{config_fingerprint}"
        ).encode()
        return hashlib.sha256(raw).hexdigest()[:32]

    def validate_sdk(self, current_version: str) -> None:
        try:
            required = SpecifierSet(self.requires_sdk)
        except InvalidSpecifier as exc:
            raise ValueError(
                f"DWPackage.requires_sdk is invalid: {self.requires_sdk!r}"
            ) from exc
        try:
            installed = Version(current_version)
        except Exception as exc:  # pragma: no cover - defensive
            raise ValueError(f"Invalid SDK version: {current_version!r}") from exc
        if installed not in required:
            raise ValueError(
                "This DW package requires SDK "
                f"{self.requires_sdk}, but the installed SDK is {current_version}. "
                "Install a compatible ai-dw-sdk version or update the package metadata."
            )

    def validate(self) -> None:
        if not self.package_id:
            raise ValueError("DWPackage.package_id is required")
        if not re.fullmatch(r"dw-sdk/v\d+", self.api_version):
            raise ValueError(
                "DWPackage.api_version must match 'dw-sdk/v<number>'"
            )
        try:
            SpecifierSet(self.requires_sdk)
        except InvalidSpecifier as exc:
            raise ValueError(
                f"DWPackage.requires_sdk is invalid: {self.requires_sdk!r}"
            ) from exc
        from dw_sdk import __version__

        self.validate_sdk(__version__)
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
