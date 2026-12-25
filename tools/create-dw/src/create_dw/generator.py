# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Project generation for create-dw."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass, field
from datetime import date
from importlib.resources import files
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from create_dw.validation import DEFAULT_COMPONENTS, DEFAULT_SDK_MODE

TEMPLATE_ROOT = Path(str(files("create_dw") / "templates"))
ENV = Environment(
    loader=FileSystemLoader(str(TEMPLATE_ROOT)),
    undefined=StrictUndefined,
    keep_trailing_newline=True,
    autoescape=False,
)


@dataclass(frozen=True)
class GenerateOptions:
    target: Path
    project_name: str
    package_name: str
    dw_id: str
    template: str = "minimal"
    components: frozenset[str] = DEFAULT_COMPONENTS
    sdk_range: str = ">=2.0,<3.0"
    sdk_mode: str = DEFAULT_SDK_MODE
    readme_language: str = "en"
    sdk_path: Path | None = None
    force: bool = False
    dry_run: bool = False
    install: bool = True
    git: bool = True
    extra: dict[str, str] = field(default_factory=dict)


def _render(template: str, context: dict) -> str:
    return ENV.get_template(template).render(**context).lstrip("\n")


@dataclass(frozen=True)
class VendorSpec:
    packages_dir: Path
    pyproject: Path
    source_root: Path
    version: str
    commit: str
    dependencies: tuple[str, ...]
    license_file: Path | None


def _find_vendor_spec(path: Path) -> VendorSpec:
    """Locate an SDK checkout that contains both vendored packages."""

    source = path.expanduser().resolve()
    candidates = [
        (source, source / "pyproject.toml"),
        (source, source.parent / "pyproject.toml"),
        (source / "src", source / "pyproject.toml"),
        (source / "ai-node-sdk" / "src", source / "ai-node-sdk" / "pyproject.toml"),
        (source / "ai-node-sdk", source / "ai-node-sdk" / "pyproject.toml"),
    ]
    seen: set[tuple[Path, Path]] = set()
    for packages_dir, pyproject in candidates:
        candidate = (packages_dir, pyproject)
        if candidate in seen:
            continue
        seen.add(candidate)
        if not (packages_dir / "dw_sdk" / "__init__.py").is_file():
            continue
        if not (packages_dir / "ai_node_service" / "__init__.py").is_file():
            continue
        if not pyproject.is_file():
            continue

        init = (packages_dir / "dw_sdk" / "__init__.py").read_text(encoding="utf-8")
        match = re.search(r'__version__\s*=\s*"([^"]+)"', init)
        if match is None:
            raise ValueError(f"cannot determine SDK version from {packages_dir / 'dw_sdk'}")
        version = match.group(1)

        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        dependencies = tuple(data.get("project", {}).get("dependencies", []))
        if not dependencies:
            raise ValueError(
                f"cannot read runtime dependencies from {pyproject}; "
                "point --sdk-path at an ai-node-sdk checkout"
            )

        commit_result = subprocess.run(
            ["git", "-C", str(packages_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
        )
        commit = (
            commit_result.stdout.strip()
            if commit_result.returncode == 0
            else "unknown"
        )

        root_result = subprocess.run(
            ["git", "-C", str(packages_dir), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
        )
        source_root = (
            Path(root_result.stdout.strip())
            if root_result.returncode == 0
            else packages_dir
        )

        license_file = None
        for candidate_license in (
            source_root / "LICENSE",
            packages_dir.parent / "LICENSE",
            packages_dir.parent.parent / "LICENSE",
            packages_dir.parent.parent.parent / "LICENSE",
        ):
            if candidate_license.is_file():
                license_file = candidate_license
                break

        return VendorSpec(
            packages_dir=packages_dir,
            pyproject=pyproject,
            source_root=source_root,
            version=version,
            commit=commit,
            dependencies=dependencies,
            license_file=license_file,
        )

    raise ValueError(
        f"vendored SDK source not found under {source}; expected dw_sdk and "
        "ai_node_service plus an ai-node-sdk pyproject.toml"
    )


class ProjectGenerator:
    def __init__(self, options: GenerateOptions) -> None:
        self.options = options
        self.vendor: VendorSpec | None = None
        if options.sdk_mode == "vendored":
            if options.sdk_path is None:
                raise ValueError("vendored SDK mode requires --sdk-path")
            self.vendor = _find_vendor_spec(options.sdk_path)
        elif options.sdk_mode == "local" and options.sdk_path is None:
            raise ValueError("local SDK mode requires --sdk-path")
        self.context = {
            "project_name": options.project_name,
            "package_name": options.package_name,
            "dw_id": options.dw_id,
            "template": options.template,
            "components": options.components,
            "sdk_range": options.sdk_range,
            "sdk_mode": options.sdk_mode,
            "readme_language": options.readme_language,
            "sdk_path": str(options.sdk_path) if options.sdk_path else None,
            "sdk_version": self.vendor.version if self.vendor else None,
            "sdk_commit": self.vendor.commit if self.vendor else None,
            "sdk_source": (
                self.vendor.source_root.name if self.vendor else None
            ),
            "sdk_dependencies": self.vendor.dependencies if self.vendor else (),
            "sdk_license_found": (
                self.vendor.license_file is not None if self.vendor else False
            ),
            "vendored_date": date.today().isoformat(),
            **options.extra,
        }

    def render_files(self) -> dict[str, str]:
        opt = self.options
        package = opt.package_name
        files_map: dict[str, str] = {}

        def add(template: str, destination: str) -> None:
            files_map[destination] = _render(template, self.context)

        add("base/pyproject.toml.j2", "pyproject.toml")
        add("base/dw.yaml.j2", "dw.yaml")
        add("base/README.md.j2", "README.md")
        add("base/gitignore.j2", ".gitignore")
        add("base/package/__init__.py.j2", f"{package}/__init__.py")
        add("base/package/main.py.j2", f"{package}/main.py")
        add("base/package/nodes/hello.py.j2", f"{package}/nodes/hello.py")
        add("base/package/graphs/hello.py.j2", f"{package}/graphs/hello.py")
        add("components/git-hooks/pre-commit.sh.j2", "scripts/hooks/pre-commit")
        add(
            "components/git-hooks/install-git-hooks.sh.j2",
            "scripts/install-git-hooks.sh",
        )

        resources = [
            {
                "id": "prompts/system",
                "path": "prompts/system.md",
                "version": "1.0",
                "media_type": "text/markdown",
                "content": _render("base/resources/system.md.j2", self.context),
            }
        ]
        if opt.template == "full":
            resources.append(
                {
                    "id": "schemas/answer",
                    "path": "schemas/answer.json",
                    "version": "1.0",
                    "media_type": "application/schema+json",
                    "content": _render(
                        "full/resources/answer.json.j2", self.context
                    ),
                }
            )
        for resource in resources:
            digest = hashlib.sha256(resource["content"].encode("utf-8")).hexdigest()
            resource["sha256"] = digest
            files_map[
                f"{package}/resources/{opt.dw_id}/{resource['path']}"
            ] = resource["content"]
        files_map[f"{package}/resources/{opt.dw_id}/manifest.yaml"] = _render(
            "base/resources/manifest.yaml.j2",
            {**self.context, "resources": resources},
        )

        if opt.template in {"event", "full"}:
            add("event/package/nodes/followup.py.j2", f"{package}/nodes/followup.py")
            add("event/package/graphs/followup.py.j2", f"{package}/graphs/followup.py")
        if opt.template in {"flowable", "full"}:
            add("flowable/package/graphs/approval.py.j2", f"{package}/graphs/approval.py")
        if opt.template == "full":
            add("full/package/nodes/advisor.py.j2", f"{package}/nodes/advisor.py")
            add("full/package/graphs/advisor.py.j2", f"{package}/graphs/advisor.py")

        if opt.sdk_mode == "vendored":
            add("vendored/VENDORED_SDK.md.j2", "VENDORED_SDK.md")
            add(
                "vendored/update-vendored-sdk.sh.j2",
                "scripts/update-vendored-sdk.sh",
            )

        if "tests" in opt.components:
            add("base/tests/test_package.py.j2", "tests/test_package.py")
            add("base/tests/test_node.py.j2", "tests/test_node.py")
            if opt.sdk_mode == "vendored":
                add(
                    "vendored/tests/test_vendored_sdk.py.j2",
                    "tests/test_vendored_sdk.py",
                )
            if opt.template in {"event", "full"}:
                add("event/tests/test_event_contract.py.j2", "tests/test_event_contract.py")
            if opt.template in {"flowable", "full"}:
                add(
                    "flowable/tests/test_flowable_contract.py.j2",
                    "tests/test_flowable_contract.py",
                )
            if opt.template == "full":
                add("full/tests/test_advisor_contract.py.j2", "tests/test_advisor_contract.py")

        if "docker" in opt.components:
            add("components/docker/Dockerfile.j2", "Dockerfile")
            add("components/docker/dockerignore.j2", ".dockerignore")
        if "compose" in opt.components:
            add("components/compose/docker-compose.dev.yml.j2", "docker-compose.dev.yml")
        if "ci" in opt.components:
            add("components/ci/github-ci.yml.j2", ".github/workflows/ci.yml")
        if "precommit" in opt.components:
            add("components/precommit/pre-commit-config.yaml.j2", ".pre-commit-config.yaml")
        if "vscode" in opt.components:
            add("components/vscode/settings.json.j2", ".vscode/settings.json")
            add("components/vscode/extensions.json.j2", ".vscode/extensions.json")
        if "devcontainer" in opt.components:
            add(
                "components/devcontainer/devcontainer.json.j2",
                ".devcontainer/devcontainer.json",
            )
        if opt.sdk_mode == "local" and opt.sdk_path is not None:
            files_map[".dw-local-sdk"] = f"{opt.sdk_path.resolve()}\n"
            files_map["scripts/use-local-sdk.sh"] = _render(
                "components/local-sdk/use-local-sdk.sh.j2", self.context
            )
        return files_map

    def _vendored_paths(self) -> list[Path]:
        if self.vendor is None:
            return []
        return [
            self.options.target / "dw_sdk",
            self.options.target / "ai_node_service",
            self.options.target / "THIRD_PARTY_LICENSES" / "ai-dw-sdk-LICENSE",
        ]

    def write(self) -> list[Path]:
        opt = self.options
        files_map = self.render_files()
        if opt.dry_run:
            return [
                opt.target / path for path in sorted(files_map)
            ] + self._vendored_paths()

        target = opt.target
        if target.exists() and not target.is_dir():
            raise FileExistsError(f"target is not a directory: {target}")
        if target.exists() and any(target.iterdir()) and not opt.force:
            raise FileExistsError(
                f"target directory is not empty: {target}; use --force to overwrite"
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=".create-dw-", dir=target.parent))
        try:
            for relative, content in files_map.items():
                destination = temporary / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(content, encoding="utf-8")
                if destination.suffix == ".sh" or relative == "scripts/hooks/pre-commit":
                    destination.chmod(0o755)
            if self.vendor is not None:
                ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
                for package in ("dw_sdk", "ai_node_service"):
                    shutil.copytree(
                        self.vendor.packages_dir / package,
                        temporary / package,
                        ignore=ignore,
                    )
                licenses = temporary / "THIRD_PARTY_LICENSES"
                licenses.mkdir(parents=True, exist_ok=True)
                if self.vendor.license_file is not None:
                    shutil.copy2(
                        self.vendor.license_file,
                        licenses / "ai-dw-sdk-LICENSE",
                    )
                else:
                    (licenses / "ai-dw-sdk-LICENSE").write_text(
                        "No LICENSE file was found in the vendored SDK source. "
                        "Check the upstream project before distributing this build.\n",
                        encoding="utf-8",
                    )
            if target.exists():
                shutil.rmtree(target)
            os.replace(temporary, target)
        except Exception:
            shutil.rmtree(temporary, ignore_errors=True)
            raise
        return [
            target / path for path in sorted(files_map)
        ] + self._vendored_paths()

    def post_actions(self) -> list[str]:
        opt = self.options
        messages: list[str] = []
        if opt.dry_run:
            return messages
        if "git" in opt.components and opt.git and shutil.which("git"):
            subprocess.run(["git", "init"], cwd=opt.target, check=False, capture_output=True)
            messages.append("initialized git repository")
            hook_result = subprocess.run(
                ["bash", "scripts/install-git-hooks.sh"],
                cwd=opt.target,
                capture_output=True,
                text=True,
            )
            if hook_result.returncode != 0:
                raise RuntimeError(
                    "git hook installation failed: "
                    f"{hook_result.stderr.strip() or hook_result.stdout.strip()}"
                )
            messages.append("installed resource checksum pre-commit hook")
        if "install" in opt.components and opt.install and shutil.which("uv"):
            if opt.sdk_mode == "local":
                result = subprocess.run(
                    ["bash", "scripts/use-local-sdk.sh"],
                    cwd=opt.target,
                    capture_output=True,
                    text=True,
                )
                if result.returncode != 0:
                    raise RuntimeError(
                        f"local SDK setup failed: {result.stderr.strip() or result.stdout.strip()}"
                    )
                messages.append("installed local SDK into .venv")
            else:
                for command in (["uv", "lock"], ["uv", "sync"]):
                    result = subprocess.run(
                        command, cwd=opt.target, capture_output=True, text=True
                    )
                    if result.returncode != 0:
                        raise RuntimeError(
                            f"{' '.join(command)} failed: {result.stderr.strip() or result.stdout.strip()}"
                        )
                messages.append("installed dependencies with uv")
        return messages

    def tree(self, paths: list[Path]) -> str:
        root = self.options.target
        lines: list[str] = [f"{root.name}/"]
        for path in sorted(paths, key=lambda item: item.as_posix()):
            relative = path.relative_to(root)
            lines.append(f"  {relative.as_posix()}")
        return "\n".join(lines)


def generate(options: GenerateOptions) -> tuple[list[Path], list[str]]:
    generator = ProjectGenerator(options)
    paths = generator.write()
    messages = generator.post_actions()
    return paths, messages
