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
