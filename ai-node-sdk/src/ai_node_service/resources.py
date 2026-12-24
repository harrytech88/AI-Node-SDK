# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Resource manifest checksum discovery, checking and synchronization."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import yaml
from yaml.nodes import MappingNode, ScalarNode

_SKIP_DIRS = {
    ".git",
    ".venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
}


@dataclass(frozen=True)
class ResourceHashChange:
    manifest: Path
    resource_id: str
    path: str
    old_sha256: str
    new_sha256: str
    line: int
    start: int
    end: int


def _top_mapping(node: yaml.Node | None) -> dict[str, yaml.Node]:
    if not isinstance(node, MappingNode):
        return {}
    return {
        key.value: value
        for key, value in node.value
        if isinstance(key, ScalarNode)
    }


def _scalar(node: yaml.Node | None, default: str = "") -> str:
    return node.value if isinstance(node, ScalarNode) else default


def _is_capability_manifest(path: Path) -> bool:
    try:
        node = yaml.compose(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    top = _top_mapping(node)
    kind = _scalar(top.get("kind"))
    api_version = _scalar(top.get("apiVersion"))
    return kind == "Capability" and api_version.startswith("dw-sdk/v")


def discover_resource_manifests(paths: Iterable[str | Path]) -> list[Path]:
    """Find capability ``manifest.yaml`` files under files/directories."""

    selected = [Path(path) for path in paths] or [Path.cwd()]
    found: set[Path] = set()
    for raw_path in selected:
        path = raw_path.expanduser().resolve()
        if not path.exists():
            raise FileNotFoundError(f"resource path does not exist: {path}")
        if path.is_file():
            found.add(path)
            continue
        if not path.is_dir():
            raise NotADirectoryError(f"resource path is not a directory: {path}")
        for root, dirs, files in os.walk(path):
            dirs[:] = [name for name in dirs if name not in _SKIP_DIRS]
            if "manifest.yaml" not in files:
                continue
            candidate = (Path(root) / "manifest.yaml").resolve()
            if _is_capability_manifest(candidate):
                found.add(candidate)
    return sorted(found)


def _iter_resource_entries(
    node: yaml.Node | None,
    prefix: tuple[str, ...] = (),
) -> Iterator[tuple[str, str, ScalarNode]]:
    if not isinstance(node, MappingNode):
        return
    mapping = _top_mapping(node)
    if "path" in mapping and "sha256" in mapping:
        path_node = mapping["path"]
        sha_node = mapping["sha256"]
        if isinstance(path_node, ScalarNode) and isinstance(sha_node, ScalarNode):
            resource_id = "/".join(prefix) if prefix else "?"
            yield resource_id, path_node.value, sha_node
        return
    for key_node, value_node in node.value:
        if isinstance(key_node, ScalarNode):
            yield from _iter_resource_entries(value_node, (*prefix, key_node.value))


def _scan_manifest(manifest: Path, *, write: bool) -> list[ResourceHashChange]:
    text = manifest.read_text(encoding="utf-8")
    try:
        node = yaml.compose(text)
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid manifest YAML: {manifest}: {exc}") from exc
    top = _top_mapping(node)
    if _scalar(top.get("kind")) != "Capability":
        raise ValueError(f"manifest is not a Capability manifest: {manifest}")
    if not _scalar(top.get("apiVersion")).startswith("dw-sdk/v"):
        raise ValueError(f"manifest apiVersion is not dw-sdk/v*: {manifest}")
    resources_node = top.get("resources")
    if not isinstance(resources_node, MappingNode):
        raise ValueError(f"manifest has no resources mapping: {manifest}")

    manifest_dir = manifest.parent.resolve()
    lines = text.splitlines(keepends=True) if write else []
    replacements: dict[int, list[tuple[int, int, str]]] = {}
    changes: list[ResourceHashChange] = []
    for resource_id, relative_path, sha_node in _iter_resource_entries(resources_node):
        resource_path = (manifest_dir / relative_path).resolve()
        try:
            resource_path.relative_to(manifest_dir)
        except ValueError as exc:
            raise ValueError(
                f"resource path escapes capability directory: {manifest} "
                f"{resource_id} -> {relative_path}"
            ) from exc
        if not resource_path.is_file():
            raise FileNotFoundError(
                f"resource file is missing: {manifest} {resource_id} -> {relative_path}"
            )
        actual = hashlib.sha256(resource_path.read_bytes()).hexdigest()
        if sha_node.value == actual:
            continue
        change = ResourceHashChange(
            manifest=manifest,
            resource_id=resource_id,
            path=relative_path,
            old_sha256=sha_node.value,
            new_sha256=actual,
            line=sha_node.start_mark.line,
            start=sha_node.start_mark.column,
            end=sha_node.end_mark.column,
        )
        changes.append(change)
        if write:
            if sha_node.start_mark.line != sha_node.end_mark.line:
                raise ValueError(
                    f"multiline sha256 is not supported: {manifest} {resource_id}"
                )
            original_line = lines[change.line]
            original_token = original_line[change.start : change.end]
            quote = original_token[0] if original_token[:1] in {"'", '"'} else ""
            replacements.setdefault(change.line, []).append(
                (change.start, change.end, f"{quote}{actual}{quote}")
            )

    if write and replacements:
        for line_index, items in replacements.items():
            line = lines[line_index]
            for start, end, replacement in sorted(
                items, key=lambda item: item[0], reverse=True
            ):
                line = line[:start] + replacement + line[end:]
            lines[line_index] = line
        manifest.write_text("".join(lines), encoding="utf-8")
    return changes


def check_resource_manifests(
    paths: Iterable[str | Path], *, write: bool = False
) -> tuple[list[ResourceHashChange], list[Path]]:
    """Check hashes, optionally rewriting stale ``sha256`` values in manifests."""

    manifests = discover_resource_manifests(paths)
    changes: list[ResourceHashChange] = []
    for manifest in manifests:
        changes.extend(_scan_manifest(manifest, write=write))
    changes.sort(key=lambda item: (str(item.manifest), item.resource_id))
    return changes, manifests
