# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from ai_node_service.cli import app
from ai_node_service.resources import (
    check_resource_manifests,
    discover_resource_manifests,
)
from typer.testing import CliRunner


def write_manifest_tree(root: Path) -> tuple[Path, str]:
    capability = root / "resources" / "demo"
    (capability / "prompts").mkdir(parents=True)
    prompt = capability / "prompts" / "system.md"
    prompt.write_text("new prompt content", encoding="utf-8")
    actual = hashlib.sha256(prompt.read_bytes()).hexdigest()
    manifest = capability / "manifest.yaml"
    manifest.write_text(
        "# keep this comment\n"
        "apiVersion: dw-sdk/v1\n"
        "kind: Capability\n"
        "metadata:\n"
        "  id: demo\n"
        "resources:\n"
        "  prompts/system:\n"
        "    path: prompts/system.md\n"
        '    sha256: "' + "0" * 64 + '"\n'
        '    version: "1.0"\n'
        "    media_type: text/markdown\n",
        encoding="utf-8",
    )
    return manifest, actual


def test_discover_check_and_sync_resource_hashes_preserves_formatting(tmp_path: Path) -> None:
    manifest, actual = write_manifest_tree(tmp_path)
    manifests = discover_resource_manifests([tmp_path])
    assert manifests == [manifest.resolve()]

    changes, _ = check_resource_manifests([tmp_path])
    assert len(changes) == 1
    assert changes[0].resource_id == "prompts/system"
    assert changes[0].new_sha256 == actual
    assert '"' + "0" * 64 + '"' in manifest.read_text()

    synced, _ = check_resource_manifests([tmp_path], write=True)
    assert synced[0].new_sha256 == actual
    text = manifest.read_text()
    assert '# keep this comment' in text
    assert f'sha256: "{actual}"' in text
    assert 'version: "1.0"' in text
    assert check_resource_manifests([tmp_path])[0] == []


def test_resource_hash_cli_check_and_sync(tmp_path: Path) -> None:
    manifest, actual = write_manifest_tree(tmp_path)
    runner = CliRunner()
    check = runner.invoke(
        app,
        ["resources", "check", "--path", str(tmp_path)],
        env={"COLUMNS": "200", "NO_COLOR": "1"},
    )
    assert check.exit_code == 1
    assert "MISMATCH" in check.output
    assert "prompts/system" in check.output

    sync = runner.invoke(
        app,
        ["resources", "sync", "--path", str(tmp_path)],
        env={"COLUMNS": "200", "NO_COLOR": "1"},
    )
    assert sync.exit_code == 0, sync.output
    assert f"sha256: \"{actual}\"" in manifest.read_text()

    check_again = runner.invoke(
        app,
        ["resources", "check", "--path", str(tmp_path)],
        env={"COLUMNS": "200", "NO_COLOR": "1"},
    )
    assert check_again.exit_code == 0, check_again.output
    assert "up to date" in check_again.output


def test_resource_hash_missing_file_fails(tmp_path: Path) -> None:
    manifest, _ = write_manifest_tree(tmp_path)
    (tmp_path / "resources" / "demo" / "prompts" / "system.md").unlink()
    with pytest.raises(FileNotFoundError):
        check_resource_manifests([tmp_path])
    assert "path: prompts/system.md" in manifest.read_text()
