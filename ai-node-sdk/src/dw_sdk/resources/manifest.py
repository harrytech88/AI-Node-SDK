# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Capability manifest models and package-local resource resolution."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, TypeVar

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from dw_sdk.errors.base import resource_error
from dw_sdk.skills import SkillSpec, skill_from_text

TModel = TypeVar("TModel", bound=BaseModel)


class ResourceKind(str, Enum):
    INSTRUCTION = "instruction"
    PROMPT = "prompt"
    TEMPLATE = "template"
    SCHEMA = "schema"
    SAMPLE = "sample"
    SKILL = "skill"

    @classmethod
    def from_resource_id(cls, resource_id: str) -> ResourceKind:
        head = resource_id.split("/", 1)[0].lower()
        mapping = {
            "instruction": cls.INSTRUCTION,
            "instructions": cls.INSTRUCTION,
            "prompt": cls.PROMPT,
            "prompts": cls.PROMPT,
            "template": cls.TEMPLATE,
            "templates": cls.TEMPLATE,
            "schema": cls.SCHEMA,
            "schemas": cls.SCHEMA,
            "sample": cls.SAMPLE,
            "samples": cls.SAMPLE,
            "skill": cls.SKILL,
            "skills": cls.SKILL,
        }
        if head not in mapping:
            raise ValueError(
                f"Resource id {resource_id!r} must start with one of: "
                "instruction, prompts, templates, schemas, samples, skills"
            )
        return mapping[head]


class ResourceEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1)
    version: str = Field(min_length=1)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    media_type: str | None = None
    description: str | None = None

    @field_validator("version", mode="before")
    @classmethod
    def _version_as_string(cls, value: Any) -> str:
        return str(value)


class CapabilityMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, pattern=r"^[a-z0-9][a-z0-9-]*$")
    description: str | None = None


class CapabilityManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    api_version: str = Field(alias="apiVersion", pattern=r"^dw-sdk/v\d+$")
    kind: str = Field(pattern=r"^Capability$")
    metadata: CapabilityMetadata
    resources: dict[str, ResourceEntry]

    @model_validator(mode="before")
    @classmethod
    def _flatten_resources(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        raw = data.get("resources")
        if not isinstance(raw, dict):
            return data
        flattened: dict[str, Any] = {}

        def walk(node: Mapping[str, Any], prefix: str) -> None:
            for key, value in node.items():
                resource_id = f"{prefix}/{key}" if prefix else str(key)
                if isinstance(value, Mapping) and "path" in value:
                    flattened[resource_id] = value
                elif isinstance(value, Mapping):
                    walk(value, resource_id)
                else:
                    raise ValueError(f"Invalid resource declaration at {resource_id}")

        walk(raw, "")
        for resource_id in flattened:
            ResourceKind.from_resource_id(resource_id)
        data = dict(data)
        data["resources"] = flattened
        return data

    @property
    def capability_id(self) -> str:
        return self.metadata.id

    def validate_files(self, capability_dir: Path) -> None:
        root = capability_dir.resolve()
        for resource_id, entry in self.resources.items():
            path = (capability_dir / entry.path).resolve()
            try:
                path.relative_to(root)
            except ValueError as exc:
                raise resource_error(
                    "Resource path escapes the capability directory",
                    capability=self.metadata.id,
                    resource=resource_id,
                ) from exc
            if not path.is_file():
                raise resource_error(
                    "Declared resource file is missing",
                    capability=self.metadata.id,
                    resource=resource_id,
                    version=entry.version,
                )
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            if actual != entry.sha256:
                raise resource_error(
                    "Resource content hash does not match the manifest",
                    capability=self.metadata.id,
                    resource=resource_id,
                    version=entry.version,
                    expected=entry.sha256,
                    actual=actual,
                )


def load_manifest(path: str | Path) -> CapabilityManifest:
    manifest_path = Path(path)
    if not manifest_path.is_file():
        raise resource_error("Capability manifest not found", path=str(manifest_path))
    try:
        loaded = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        return CapabilityManifest.model_validate(loaded)
    except Exception as exc:
        if hasattr(exc, "code"):
            raise
        raise resource_error(
            "Capability manifest is invalid", path=str(manifest_path), reason=str(exc)
        ) from exc


@dataclass(frozen=True)
class Resource:
    capability_id: str
    resource_id: str
    version: str
    kind: ResourceKind
    path: str
    media_type: str | None
    content: str
    overridden: bool = False


class PackageResourceResolver:
    """Resolves resources only inside this DW package; never across packages."""

    def __init__(
        self,
        resources_root: str | Path,
        *,
        overrides: Mapping[str, str] | None = None,
        cache: bool = True,
    ) -> None:
        self.resources_root = Path(resources_root)
        self.overrides = dict(overrides or {})
        self._cache_enabled = cache
        self._manifests: dict[str, CapabilityManifest] = {}
        self._capability_dirs: dict[str, Path] = {}
        self._content_cache: dict[tuple[str, str, str], str] = {}
        self._fingerprint_cache: str | None = None
        self._loaded = False

    def load_all(self) -> dict[str, CapabilityManifest]:
        if not self.resources_root.is_dir():
            raise resource_error(
                "Package resources directory does not exist", path=str(self.resources_root)
            )
        manifests: dict[str, CapabilityManifest] = {}
        dirs: dict[str, Path] = {}
        candidates = list(self.resources_root.glob("*/manifest.yaml"))
        if (self.resources_root / "manifest.yaml").is_file():
            candidates.append(self.resources_root / "manifest.yaml")
        if not candidates:
            raise resource_error(
                "No capability manifest found in package resources",
                path=str(self.resources_root),
            )
        for manifest_path in candidates:
            manifest = load_manifest(manifest_path)
            capability_dir = manifest_path.parent
            manifest.validate_files(capability_dir)
            if manifest.capability_id in manifests:
                raise resource_error(
                    "Duplicate capability id in package resources",
                    capability=manifest.capability_id,
                )
            manifests[manifest.capability_id] = manifest
            dirs[manifest.capability_id] = capability_dir
        self._manifests = manifests
        self._capability_dirs = dirs
        self._loaded = True
        return manifests

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            self.load_all()

    def validate_overrides(self) -> None:
        self._ensure_loaded()
        for key in self.overrides:
            parts = key.split("/")
            if len(parts) < 2:
                raise resource_error("Override key must be <capability>/<resource>", key=key)
            capability_id, resource_id = parts[0], "/".join(parts[1:])
            manifest = self._manifests.get(capability_id)
            if manifest is None or resource_id not in manifest.resources:
                raise resource_error(
                    "Runtime override targets an undeclared resource", key=key
                )

    def with_overrides(self, overrides: Mapping[str, str]) -> PackageResourceResolver:
        clone = PackageResourceResolver(
            self.resources_root, overrides=overrides, cache=self._cache_enabled
        )
        clone._manifests = dict(self._manifests)
        clone._capability_dirs = dict(self._capability_dirs)
        clone._content_cache = dict(self._content_cache)
        clone._fingerprint_cache = None
        clone._loaded = self._loaded
        clone.validate_overrides()
        return clone

    def capability_ids(self) -> list[str]:
        self._ensure_loaded()
        return sorted(self._manifests)

    def list_resources(self, capability_id: str) -> dict[str, ResourceEntry]:
        self._ensure_loaded()
        manifest = self._manifests.get(capability_id)
        if manifest is None:
            raise resource_error("Unknown capability", capability=capability_id)
        return dict(manifest.resources)

    def get(
        self,
        capability_id: str,
        resource_id: str,
        version: str | None = None,
    ) -> Resource:
        self._ensure_loaded()
        manifest = self._manifests.get(capability_id)
        if manifest is None:
            raise resource_error("Unknown capability", capability=capability_id)
        entry = manifest.resources.get(resource_id)
        if entry is None:
            raise resource_error(
                "Unknown resource", capability=capability_id, resource=resource_id
            )
        if version is not None and str(version) != entry.version:
            raise resource_error(
                "Requested resource version does not exist",
                capability=capability_id,
                resource=resource_id,
                requested_version=str(version),
                declared_version=entry.version,
            )
        kind = ResourceKind.from_resource_id(resource_id)
        override_key = f"{capability_id}/{resource_id}"
        overridden = override_key in self.overrides
        if overridden:
            content = self.overrides[override_key]
        else:
            cache_key = (capability_id, resource_id, entry.version)
            if self._cache_enabled and cache_key in self._content_cache:
                content = self._content_cache[cache_key]
            else:
                capability_dir = self._capability_dirs[capability_id]
                path = (capability_dir / entry.path).resolve()
                try:
                    path.relative_to(capability_dir.resolve())
                except ValueError as exc:
                    raise resource_error(
                        "Resource path escapes the capability directory",
                        capability=capability_id,
                        resource=resource_id,
                    ) from exc
                if not path.is_file():
                    raise resource_error(
                        "Resource file is missing",
                        capability=capability_id,
                        resource=resource_id,
                        version=entry.version,
                    )
                content = path.read_text(encoding="utf-8")
                if self._cache_enabled:
                    self._content_cache[cache_key] = content
        return Resource(
            capability_id=capability_id,
            resource_id=resource_id,
            version=entry.version,
            kind=kind,
            path=entry.path,
            media_type=entry.media_type,
            content=content,
            overridden=overridden,
        )

    def fingerprint(self) -> str:
        """Deterministic content fingerprint for checkpoint compatibility."""

        self._ensure_loaded()
        if self._fingerprint_cache is not None:
            return self._fingerprint_cache
        digest = hashlib.sha256()
        for capability_id in sorted(self._manifests):
            manifest = self._manifests[capability_id]
            digest.update(f"capability\0{capability_id}\0".encode())
            for resource_id in sorted(manifest.resources):
                entry = manifest.resources[resource_id]
                resource = self.get(capability_id, resource_id, entry.version)
                digest.update(
                    f"resource\0{resource_id}\0{entry.version}\0".encode()
                )
                digest.update(resource.content.encode("utf-8"))
                digest.update(b"\0")
        self._fingerprint_cache = digest.hexdigest()
        return self._fingerprint_cache

    def get_text(
        self, capability_id: str, resource_id: str, version: str | None = None
    ) -> str:
        return self.get(capability_id, resource_id, version).content

    def get_skill(
        self,
        capability_id: str,
        resource_id: str,
        version: str | None = None,
    ) -> SkillSpec:
        """Resolve a manifest-declared ``skills/...`` resource as a SkillSpec."""

        resource = self.get(capability_id, resource_id, version)
        if resource.kind is not ResourceKind.SKILL:
            raise resource_error(
                "Resource is not a skill",
                capability=capability_id,
                resource=resource_id,
            )
        self._ensure_loaded()
        manifest = self._manifests[capability_id]
        entry = manifest.resources[resource_id]
        skill_md = (self._capability_dirs[capability_id] / entry.path).resolve()
        return skill_from_text(resource.content, skill_md)

    def list_skills(self, capability_id: str | None = None) -> list[SkillSpec]:
        """Load all manifest-declared skills, optionally for one capability."""

        self._ensure_loaded()
        if capability_id is not None:
            if capability_id not in self._manifests:
                raise resource_error("Unknown capability", capability=capability_id)
            capability_ids = [capability_id]
        else:
            capability_ids = self.capability_ids()
        skills: list[SkillSpec] = []
        for cap in capability_ids:
            manifest = self._manifests[cap]
            for resource_id in sorted(manifest.resources):
                if ResourceKind.from_resource_id(resource_id) is ResourceKind.SKILL:
                    skills.append(self.get_skill(cap, resource_id))
        return sorted(skills, key=lambda skill: skill.name)

    def get_json(
        self, capability_id: str, resource_id: str, version: str | None = None
    ) -> Any:
        resource = self.get(capability_id, resource_id, version)
        try:
            return json.loads(resource.content)
        except json.JSONDecodeError as exc:
            raise resource_error(
                "Resource is not valid JSON",
                capability=capability_id,
                resource=resource_id,
                version=resource.version,
            ) from exc

    def get_schema(
        self,
        capability_id: str,
        resource_id: str,
        version: str | None = None,
    ) -> dict[str, Any]:
        resource = self.get(capability_id, resource_id, version)
        if resource.kind != ResourceKind.SCHEMA:
            raise resource_error(
                "Resource is not a JSON Schema",
                capability=capability_id,
                resource=resource_id,
            )
        try:
            schema = json.loads(resource.content)
        except json.JSONDecodeError as exc:
            raise resource_error(
                "Schema resource is not valid JSON",
                capability=capability_id,
                resource=resource_id,
            ) from exc
        if not isinstance(schema, dict):
            raise resource_error(
                "JSON Schema resource must be a JSON object",
                capability=capability_id,
                resource=resource_id,
            )
        import jsonschema

        try:
            jsonschema.Draft202012Validator.check_schema(schema)
        except jsonschema.SchemaError as exc:
            raise resource_error(
                "Schema resource is not a valid JSON Schema",
                capability=capability_id,
                resource=resource_id,
                reason=exc.message,
            ) from exc
        return schema

    def get_model(
        self,
        capability_id: str,
        resource_id: str,
        model: type[TModel],
        version: str | None = None,
    ) -> TModel:
        resource = self.get(capability_id, resource_id, version)
        try:
            return model.model_validate_json(resource.content)
        except Exception as exc:
            raise resource_error(
                "Resource does not match the requested schema",
                capability=capability_id,
                resource=resource_id,
                version=resource.version,
            ) from exc
