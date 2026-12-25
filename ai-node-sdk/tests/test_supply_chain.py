# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]


def test_dockerfiles_use_pinned_base_images():
    dockerfiles = [
        ROOT / "deploy/docker/Dockerfile",
        ROOT / "mockup-services/Dockerfile",
        ROOT / "tools/dw-debugger/Dockerfile",
    ]
    for path in dockerfiles:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.startswith("FROM "):
                continue
            image = line.split()[1]
            assert "@sha256:" in image, f"{path} base image is not pinned: {line}"


def test_compose_images_are_pinned():
    for path in [ROOT / "docker-compose.all.yml", ROOT / "docker-compose.yml"]:
        for line in path.read_text(encoding="utf-8").splitlines():
            match = re.match(r"^\s+image:\s+(\S+)", line)
            if not match:
                continue
            assert "@sha256:" in match.group(1), (
                f"{path} compose image is not pinned: {line.strip()}"
            )


def test_runtime_image_uses_frozen_uv_lock():
    dockerfile = (ROOT / "deploy/docker/Dockerfile").read_text(encoding="utf-8")
    assert "uv sync --frozen" in dockerfile
    assert "uv.lock" in dockerfile
    assert (ROOT / "uv.lock").is_file()


def test_workspace_versions_are_release_aligned():
    import re

    root = ROOT
    package_versions = []
    for path in [
        root / "ai-node-sdk/pyproject.toml",
        root / "example/pyproject.toml",
        root / "mockup-services/pyproject.toml",
        root / "tools/dw-debugger/pyproject.toml",
        root / "tools/create-dw/pyproject.toml",
    ]:
        match = re.search(r'^version = "([^"]+)"', path.read_text(encoding="utf-8"), re.M)
        assert match is not None
        package_versions.append(match.group(1))
    assert len(set(package_versions)) == 1
    assert package_versions[0] == "2.0.1"

    sdk_pyproject = (root / "ai-node-sdk/pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "ai-dw-sdk"' in sdk_pyproject
    version_file = (root / "ai-node-sdk/src/dw_sdk/__init__.py").read_text(encoding="utf-8")
    assert '__version__ = "2.0.1"' in version_file
    sample_version = (root / "example/sample_dw/version.py").read_text(encoding="utf-8")
    assert 'PACKAGE_VERSION = "2.0.1"' in sample_version
    create_dw_version = (
        root / "tools/create-dw/src/create_dw/__init__.py"
    ).read_text(encoding="utf-8")
    assert '__version__ = "2.0.1"' in create_dw_version
