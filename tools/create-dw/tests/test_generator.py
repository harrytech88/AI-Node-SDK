# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import hashlib
import os
import re
import shutil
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


def test_default_sdk_mode_is_package(tmp_path: Path) -> None:
    target = tmp_path / "default-dw"
    assert options(target).sdk_mode == "package"
    ProjectGenerator(options(target)).write()
    assert not (target / "dw_sdk").exists()
    assert not (target / "VENDORED_SDK.md").exists()
    assert '"ai-dw-sdk>=2.0,<3.0"' in (target / "pyproject.toml").read_text()


def test_generated_config_disables_optional_integrations(tmp_path: Path) -> None:
    target = tmp_path / "safe-dw"
    ProjectGenerator(options(target)).write()
    config = (target / "dw.yaml").read_text()
    assert "llm:\n  enabled: false" in config
    assert "mcp:\n  enabled: false" in config
    assert "${DW_LLM_BASE_URL}" not in config
    assert "${DW_MCP_BASE_URL}" not in config
    assert "${DW_FLOWABLE_BASE_URL}" not in config
    parsed = yaml.safe_load(config)
    assert parsed["llm"]["enabled"] is False
    assert parsed["llm"]["base_url"] == ""
    assert parsed["llm"]["model"] == ""
    assert parsed["mcp"]["enabled"] is False
    assert parsed["mcp"]["allowed_tools"] == []
    assert parsed["memory"]["enabled"] is False


def test_generated_project_checks_resource_hashes_on_commit(tmp_path: Path) -> None:
    target = tmp_path / "hook-dw"
    components = frozenset({"tests", "lint", "precommit", "git"})
    generator = ProjectGenerator(
        options(target, components=components, git=True)
    )
    generator.write()
    messages = generator.post_actions()

    hook = target / "scripts" / "hooks" / "pre-commit"
    assert hook.is_file()
    assert hook.stat().st_mode & 0o111
    hook_text = hook.read_text()
    assert 'resources check --path "hook_dw/resources"' in hook_text
    assert "resources sync --path hook_dw/resources" in hook_text
    install = target / "scripts" / "install-git-hooks.sh"
    assert install.is_file()
    assert install.stat().st_mode & 0o111
    precommit = (target / ".pre-commit-config.yaml").read_text()
    assert "id: resource-hashes" in precommit
    if shutil.which("git"):
        assert "installed resource checksum pre-commit hook" in messages
        assert (target / ".git" / "hooks" / "pre-commit").is_file()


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
    ProjectGenerator(
        options(target, sdk_mode="local", sdk_path=sdk_path)
    ).write()
    assert (target / ".dw-local-sdk").read_text().strip() == str(sdk_path.resolve())
    script = target / "scripts" / "use-local-sdk.sh"
    assert script.is_file()
    assert script.stat().st_mode & 0o111
    pyproject = (target / "pyproject.toml").read_text()
    assert "[tool.uv.sources]" not in pyproject
    assert "editable" not in pyproject


def make_fake_sdk(root: Path) -> Path:
    ai_node_sdk = root / "ai-node-sdk"
    packages = ai_node_sdk / "src"
    (packages / "dw_sdk").mkdir(parents=True)
    (packages / "ai_node_service").mkdir(parents=True)
    (packages / "dw_sdk" / "__init__.py").write_text(
        '"""fake sdk"""\n\n__version__ = "2.0.1"\n'
    )
    (packages / "ai_node_service" / "__init__.py").write_text("")
    (ai_node_sdk / "pyproject.toml").write_text(
        "[project]\n"
        'name = "ai-dw-sdk"\n'
        'version = "2.0.1"\n'
        'dependencies = ["pydantic>=2.9,<3", "httpx>=0.27,<1"]\n'
    )
    (root / "LICENSE").write_text("MIT License\n")
    return root


def test_vendored_sdk_generation(tmp_path: Path) -> None:
    target = tmp_path / "vendor-dw"
    sdk_root = make_fake_sdk(tmp_path / "DW-AI-NODE-SDK")
    ProjectGenerator(
        options(target, sdk_mode="vendored", sdk_path=sdk_root)
    ).write()

    assert (target / "dw_sdk" / "__init__.py").is_file()
    assert (target / "ai_node_service" / "__init__.py").is_file()
    assert not (target / ".dw-local-sdk").exists()
    assert (target / "VENDORED_SDK.md").is_file()
    assert (target / "THIRD_PARTY_LICENSES" / "ai-dw-sdk-LICENSE").is_file()
    assert (target / "tests" / "test_vendored_sdk.py").is_file()

    pyproject = (target / "pyproject.toml").read_text()
    assert '"ai-dw-sdk' not in pyproject
    assert '"pydantic>=2.9,<3"' in pyproject
    assert '"dw_sdk", "ai_node_service"' in pyproject
    assert '"dw_sdk/**" = ["I001"]' in pyproject

    script = target / "scripts" / "update-vendored-sdk.sh"
    assert script.is_file()
    assert script.stat().st_mode & 0o111
    assert script.read_text().startswith("#!/usr/bin/env bash")

    provenance = (target / "VENDORED_SDK.md").read_text()
    assert "2.0.1" in provenance
    assert "DW-AI-NODE-SDK" in provenance


def test_vendored_sdk_from_real_checkout_runs(tmp_path: Path) -> None:
    repo_root = Path(__file__).parents[3]
    target = tmp_path / "real-vendor-dw"
    ProjectGenerator(
        options(target, sdk_mode="vendored", sdk_path=repo_root)
    ).write()

    pyproject = (target / "pyproject.toml").read_text()
    assert '"ai-dw-sdk' not in pyproject
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=target,
        capture_output=True,
        text=True,
        env=clean_env(),
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_cli_vendored_warns_and_generates(tmp_path: Path) -> None:
    target = tmp_path / "cli-vendor-dw"
    sdk_root = make_fake_sdk(tmp_path / "sdk")
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            str(target),
            "--sdk-mode",
            "vendored",
            "--sdk-path",
            str(sdk_root),
            "--no-input",
            "--no-git",
            "--no-install",
        ],
        env={"COLUMNS": "200", "NO_COLOR": "1"},
    )
    assert result.exit_code == 0, result.output
    assert "WARNING" in result.output
    assert (target / "dw_sdk" / "__init__.py").is_file()


def test_cli_vendored_requires_sdk_path(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        app,
        [str(tmp_path / "bad-vendor-dw"), "--sdk-mode", "vendored", "--no-input"],
        env={"COLUMNS": "200", "NO_COLOR": "1"},
    )
    assert result.exit_code != 0
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert "--sdk-path" in plain
    assert "required" in plain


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
