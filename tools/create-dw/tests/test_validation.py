# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import pytest
from create_dw.validation import (
    derive_dw_id,
    derive_package_name,
    parse_components,
    validate_dw_id,
    validate_package_name,
    validate_project_name,
    validate_sdk_mode,
)


def test_name_derivation() -> None:
    assert derive_package_name("my-dw") == "my_dw"
    assert derive_package_name("123-dw") == "dw_123_dw"
    assert derive_dw_id("My DW.v1") == "my-dw-v1"


def test_validators_reject_invalid_values() -> None:
    with pytest.raises(ValueError):
        validate_project_name("../escape")
    with pytest.raises(ValueError):
        validate_package_name("Bad-Name")
    with pytest.raises(ValueError):
        validate_package_name("class")
    with pytest.raises(ValueError):
        validate_dw_id("Bad ID")


def test_component_parsing() -> None:
    assert parse_components("docker,ci") == frozenset({"docker", "ci"})
    assert parse_components(None) == frozenset({"tests", "lint", "git", "install"})
    with pytest.raises(ValueError):
        parse_components("docker,unknown")


def test_sdk_mode_validation() -> None:
    assert validate_sdk_mode("package") == "package"
    assert validate_sdk_mode("local") == "local"
    assert validate_sdk_mode("vendored") == "vendored"
    with pytest.raises(ValueError):
        validate_sdk_mode("registry")
