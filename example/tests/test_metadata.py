# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path

import yaml
from sample_dw.version import PACKAGE_ID, PACKAGE_VERSION

EXAMPLE = Path(__file__).parents[1]


def test_version_source_matches_config_and_distribution():
    config = yaml.safe_load((EXAMPLE / "dw.yaml").read_text(encoding="utf-8"))
    assert config["package"]["id"] == PACKAGE_ID
    assert config["package"]["version"] == PACKAGE_VERSION
    assert version("sample-dw") == PACKAGE_VERSION
