# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Package-local skill and AGENTS.md loading.

Skills and AGENTS.md files are loaded from the DW package filesystem. They are
not a central registry or a remote skill marketplace.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_SKILL_DIRECTORIES = ("skills", ".agents/skills")
_SKILL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


@dataclass(frozen=True)
class SkillSpec:
    """Definition of one package-local skill loaded from ``SKILL.md``.

    ``name`` and ``description`` normally come from YAML frontmatter. The
    Markdown body is stored in ``instructions``. ``files`` lists every file in
    the skill directory (including ``SKILL.md`` and references/scripts).
    """

    name: str
    description: str
    instructions: str
    path: Path
    allowed_tools: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    files: tuple[str, ...] = ()
    checksum: str = ""

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("SkillSpec.name is required")
        if not _SKILL_NAME_RE.fullmatch(self.name):
            raise ValueError(
                "SkillSpec.name must start with a letter/digit and contain only "
                "letters, digits, dot, underscore or dash"
            )

    def render(self) -> str:
        """Render this skill as prompt text."""

        return f"# Skill: {self.name}\n\n{self.instructions.strip()}"


class SkillCatalog:
    """Package-local collection of loaded SkillSpec objects."""

    def __init__(self, skills: Iterable[SkillSpec] = ()) -> None:
        self._skills: dict[str, SkillSpec] = {}
        for skill in skills:
            if not isinstance(skill, SkillSpec):
                raise TypeError("SkillCatalog accepts SkillSpec objects")
            if skill.name in self._skills:
                raise ValueError(f"duplicate skill name: {skill.name!r}")
            self._skills[skill.name] = skill

    def __iter__(self) -> Iterator[SkillSpec]:
        return iter(self.all())

    def __len__(self) -> int:
        return len(self._skills)

    def __bool__(self) -> bool:
        return bool(self._skills)

    def all(self) -> list[SkillSpec]:
        return [self._skills[name] for name in sorted(self._skills)]

    def names(self) -> list[str]:
        return sorted(self._skills)

    def get(self, name: str) -> SkillSpec | None:
        return self._skills.get(name)

    def require(self, name: str) -> SkillSpec:
        skill = self.get(name)
        if skill is None:
            raise KeyError(f"unknown skill: {name!r}")
        return skill

    def select(self, names: Iterable[str]) -> SkillCatalog:
        selected: list[SkillSpec] = []
        seen: set[str] = set()
        for name in names:
            skill = self.require(name)
            if skill.name not in seen:
                selected.append(skill)
                seen.add(skill.name)
        return SkillCatalog(selected)

    def render(self, names: Iterable[str] | None = None) -> str:
        """Render selected skills (or all skills) in deterministic order."""

        if names is None:
            skills = self.all()
        else:
            skills = [self.require(name) for name in names]
        return "\n\n".join(skill.render() for skill in skills)

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        for skill in self.all():
            digest.update(skill.name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(skill.description.encode("utf-8"))
            digest.update(b"\0")
            digest.update(skill.checksum.encode("utf-8"))
            digest.update(b"\0")
            for tool in skill.allowed_tools:
                digest.update(tool.encode("utf-8"))
                digest.update(b"\0")
        return digest.hexdigest()


@dataclass(frozen=True)
class AgentsDocument:
    """One AGENTS.md file loaded for a scope."""

    path: Path
    scope: str
    content: str
    checksum: str = ""


@dataclass(frozen=True)
class AgentsInstructions:
    """Ordered AGENTS.md documents, from broadest scope to most specific."""

    documents: tuple[AgentsDocument, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.documents)

    def __len__(self) -> int:
        return len(self.documents)

    def render(self) -> str:
        if not self.documents:
            return ""
        parts = []
        for document in self.documents:
            scope = document.scope or "."
            parts.append(
                f"# AGENTS.md ({scope})\n\n{document.content.strip()}"
            )
        return "\n\n".join(parts)

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        for document in self.documents:
            digest.update(document.scope.encode("utf-8"))
            digest.update(b"\0")
            digest.update(document.checksum.encode("utf-8"))
            digest.update(b"\0")
        return digest.hexdigest()


def _split_frontmatter(text: str, *, path: Path) -> tuple[dict[str, Any], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text.strip()
    closing = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            closing = index
            break
    if closing is None:
        raise ValueError(f"unterminated YAML frontmatter in {path}")
    raw_frontmatter = "\n".join(lines[1:closing])
    try:
        parsed = yaml.safe_load(raw_frontmatter) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML frontmatter in {path}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"frontmatter in {path} must be a mapping")
    return parsed, "\n".join(lines[closing + 1 :]).strip()


def _parse_allowed_tools(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return tuple(part for part in re.split(r"[,\s]+", value) if part)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return tuple(str(item) for item in value if str(item).strip())
    return (str(value),)


def _skill_checksum(
    skill_dir: Path,
    files: Sequence[str],
    *,
    skill_md_content: str | None = None,
) -> str:
    digest = hashlib.sha256()
    for relative in sorted(files):
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        if relative == "SKILL.md" and skill_md_content is not None:
            digest.update(skill_md_content.encode("utf-8"))
        else:
            digest.update((skill_dir / relative).read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def skill_from_text(text: str, skill_md: Path) -> SkillSpec:
    """Build a SkillSpec from SKILL.md text and its path (used by resources)."""

    skill_md = skill_md.resolve()
    skill_dir = skill_md.parent
    frontmatter, instructions = _split_frontmatter(text, path=skill_md)
    name = str(frontmatter.get("name") or skill_dir.name).strip()
    description = str(frontmatter.get("description") or "").strip()
    metadata = {
        key: value
        for key, value in frontmatter.items()
        if key not in {"name", "description", "allowed-tools", "allowed_tools"}
    }
    allowed_tools = _parse_allowed_tools(
        frontmatter.get("allowed-tools", frontmatter.get("allowed_tools"))
    )
    files = tuple(
        sorted(
            path.relative_to(skill_dir).as_posix()
            for path in skill_dir.rglob("*")
            if path.is_file()
        )
    )
    return SkillSpec(
        name=name,
        description=description,
        instructions=instructions,
        path=skill_dir,
        allowed_tools=allowed_tools,
        metadata=metadata,
        files=files,
        checksum=_skill_checksum(skill_dir, files, skill_md_content=text),
    )


def _load_skill_file(skill_md: Path) -> SkillSpec:
    return skill_from_text(skill_md.read_text(encoding="utf-8"), skill_md)


def load_skills(
    root: str | Path,
    *,
    directories: Sequence[str | Path] | None = None,
    missing_ok: bool = True,
) -> SkillCatalog:
    """Discover and load package-local skills from ``SKILL.md`` files.

    Preferred source is manifest-declared ``skills/...`` resources under
    ``<root>/resources``. Legacy filesystem directories ``<root>/skills`` and
    ``<root>/.agents/skills`` remain supported as fallback. Pass ``directories``
    to override the search locations. A directory may contain nested skill
    folders; every ``SKILL.md`` found is loaded and must have a unique skill
    name.
    """

    root_path = Path(root).expanduser().resolve()
    if not root_path.exists():
        raise FileNotFoundError(f"skills root does not exist: {root_path}")
    if not root_path.is_dir():
        raise NotADirectoryError(f"skills root must be a directory: {root_path}")

    resource_skills: list[SkillSpec] = []
    if directories is None:
        resources_root = root_path / "resources"
        has_manifest = resources_root.is_dir() and (
            (resources_root / "manifest.yaml").is_file()
            or any(resources_root.glob("*/manifest.yaml"))
        )
        if has_manifest:
            from dw_sdk.resources.manifest import PackageResourceResolver

            resolver = PackageResourceResolver(resources_root)
            resolver.load_all()
            resource_skills = resolver.list_skills()

    if directories is None:
        candidates = [root_path / item for item in DEFAULT_SKILL_DIRECTORIES]
        if (root_path / "SKILL.md").is_file():
            candidates.append(root_path)
    else:
        candidates = []
        for item in directories:
            candidate = Path(item).expanduser()
            candidates.append(candidate if candidate.is_absolute() else root_path / candidate)

    skill_files: dict[Path, Path] = {}
    for candidate in candidates:
        candidate = candidate.resolve()
        if candidate.is_file() and candidate.name == "SKILL.md":
            skill_files[candidate] = candidate
            continue
        if not candidate.is_dir():
            continue
        if (candidate / "SKILL.md").is_file():
            path = (candidate / "SKILL.md").resolve()
            skill_files[path] = path
        for path in candidate.rglob("SKILL.md"):
            resolved = path.resolve()
            skill_files[resolved] = resolved

    resource_names = {skill.name for skill in resource_skills}
    legacy_skills = [
        _load_skill_file(path)
        for path in sorted(skill_files)
    ]
    combined = list(resource_skills)
    for skill in legacy_skills:
        if skill.name in resource_names:
            continue
        combined.append(skill)

    if not combined and not missing_ok:
        raise FileNotFoundError(f"no SKILL.md files found under {root_path}")

    return SkillCatalog(combined)


def load_agents_md(
    root: str | Path,
    *,
    target: str | Path | None = None,
    missing_ok: bool = True,
) -> AgentsInstructions:
    """Load hierarchical ``AGENTS.md`` instructions from root down to target.

    ``root`` is the package/project boundary. ``target`` may be a subdirectory
    or a file inside it; all ``AGENTS.md`` files from root to that location are
    returned in broad-to-specific order. Only ``AGENTS.md`` in those ancestor
    directories is loaded; unrelated sibling directories are ignored.
    """

    root_path = Path(root).expanduser().resolve()
    if not root_path.exists():
        raise FileNotFoundError(f"AGENTS.md root does not exist: {root_path}")
    if root_path.is_file():
        if root_path.name != "AGENTS.md":
            raise NotADirectoryError(
                f"AGENTS.md root must be a directory or AGENTS.md file: {root_path}"
            )
        content = root_path.read_text(encoding="utf-8").strip()
        document = AgentsDocument(
            path=root_path,
            scope=".",
            content=content,
            checksum=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        )
        return AgentsInstructions(documents=(document,))

    if target is None:
        target_dir = root_path
    else:
        target_path = Path(target).expanduser()
        if not target_path.is_absolute():
            target_path = root_path / target_path
        target_path = target_path.resolve()
        if target_path != root_path and root_path not in target_path.parents:
            raise ValueError(f"AGENTS.md target must be inside root: {target_path}")
        target_dir = target_path.parent if target_path.is_file() else target_path

    relative_parts = target_dir.relative_to(root_path).parts
    directories = [root_path]
    current = root_path
    for part in relative_parts:
        current = current / part
        directories.append(current)

    documents: list[AgentsDocument] = []
    for directory in directories:
        agents_file = directory / "AGENTS.md"
        if not agents_file.is_file():
            continue
        content = agents_file.read_text(encoding="utf-8").strip()
        scope = "." if directory == root_path else directory.relative_to(root_path).as_posix()
        documents.append(
            AgentsDocument(
                path=agents_file.resolve(),
                scope=scope,
                content=content,
                checksum=hashlib.sha256(content.encode("utf-8")).hexdigest(),
            )
        )

    if not documents and not missing_ok:
        raise FileNotFoundError(f"no AGENTS.md found from {root_path} to {target_dir}")
    return AgentsInstructions(documents=tuple(documents))
