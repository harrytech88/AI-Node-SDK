# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from create_dw.generator import GenerateOptions, ProjectGenerator
from create_dw.main import app
from typer.testing import CliRunner


def clean_env() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("COV_", "COVERAGE"))
    }


def options(target: Path, **overrides) -> GenerateOptions:
    values = {
        "target": target,
        "project_name": target.name,
        "package_name": target.name.replace("-", "_"),
        "dw_id": target.name.replace("_", "-"),
        "template": "minimal",
        "components": frozenset({"tests", "lint"}),
        "git": False,
        "install": False,
    }
    values.update(overrides)
    return GenerateOptions(**values)


def test_minimal_generation_validates_and_tests(tmp_path: Path) -> None:
    target = tmp_path / "my-dw"
    generator = ProjectGenerator(options(target))
    paths, messages = generator.write(), []
    assert paths
    assert messages == []
    assert (target / "pyproject.toml").is_file()
    assert (target / "my_dw" / "main.py").is_file()
    assert (target / "tests" / "test_package.py").is_file()
    assert not (target / "Dockerfile").exists()
    assert not (target / ".github" / "workflows" / "ci.yml").exists()

    manifest = yaml.safe_load(
        (target / "my_dw" / "resources" / "my-dw" / "manifest.yaml").read_text()
    )
    entry = manifest["resources"]["prompts/system"]
    content = (target / "my_dw" / "resources" / "my-dw" / "prompts/system.md").read_bytes()
    assert entry["sha256"] == hashlib.sha256(content).hexdigest()

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=target,
        capture_output=True,
        text=True,
        env=clean_env(),
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_full_generation_all_components(tmp_path: Path) -> None:
    target = tmp_path / "full-dw"
    components = frozenset(
        {
            "docker",
            "compose",
            "ci",
            "tests",
            "lint",
            "precommit",
            "vscode",
            "devcontainer",
        }
    )
    ProjectGenerator(
        options(target, template="full", components=components)
    ).write()
    for relative in [
        "Dockerfile",
        ".dockerignore",
        "docker-compose.dev.yml",
        ".github/workflows/ci.yml",
        ".pre-commit-config.yaml",
        ".vscode/settings.json",
        ".devcontainer/devcontainer.json",
        "full_dw/nodes/advisor.py",
        "full_dw/graphs/approval.py",
        "full_dw/resources/full-dw/schemas/answer.json",
    ]:
        assert (target / relative).is_file(), relative
    advisor = (target / "full_dw" / "nodes" / "advisor.py").read_text()
    assert "generate_structured" in advisor
    assert "call_tool" in advisor
    assert "artifacts.write" in advisor

    compile_result = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", "."],
        cwd=target,
        capture_output=True,
        text=True,
        env=clean_env(),
    )
    assert compile_result.returncode == 0, compile_result.stderr
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=target,
        capture_output=True,
        text=True,
        env=clean_env(),
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_sdk_path_uses_local_files_not_pyproject(tmp_path: Path) -> None:
    target = tmp_path / "local-dw"
    sdk_path = tmp_path / "ai-node-sdk"
    sdk_path.mkdir()
    ProjectGenerator(options(target, sdk_path=sdk_path)).write()
    assert (target / ".dw-local-sdk").read_text().strip() == str(sdk_path.resolve())
    script = target / "scripts" / "use-local-sdk.sh"
    assert script.is_file()
    assert script.stat().st_mode & 0o111
    pyproject = (target / "pyproject.toml").read_text()
    assert "[tool.uv.sources]" not in pyproject
    assert "editable" not in pyproject


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    target = tmp_path / "dry-dw"
    generator = ProjectGenerator(options(target, dry_run=True))
    paths = generator.write()
    assert paths
    assert not target.exists()


def test_non_empty_target_requires_force(tmp_path: Path) -> None:
    target = tmp_path / "existing"
    target.mkdir()
    (target / "keep.txt").write_text("keep")
    with pytest.raises(FileExistsError):
        ProjectGenerator(options(target)).write()
    ProjectGenerator(options(target, force=True)).write()
    assert not (target / "keep.txt").exists()
    assert (target / "pyproject.toml").is_file()


def test_cli_non_interactive(tmp_path: Path) -> None:
    target = tmp_path / "cli-dw"
    runner = CliRunner()
    result = runner.invoke(
        app,
        [str(target), "--template", "event", "--no-input", "--no-git", "--no-install"],
    )
    assert result.exit_code == 0, result.output
    assert (target / "cli_dw" / "graphs" / "followup.py").is_file()
