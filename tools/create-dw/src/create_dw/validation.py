# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Validation and component constants for create-dw."""

from __future__ import annotations

import keyword
import re
from collections.abc import Iterable

TEMPLATES = ("minimal", "event", "flowable", "full")
SDK_MODES = ("package", "local", "vendored")
DEFAULT_SDK_MODE = "package"
VENDORED_SDK_WARNING = (
    "Vendored SDK mode copies dw_sdk and ai_node_service into the project. "
    "The project will not receive SDK updates through uv; update the copy "
    "manually with scripts/update-vendored-sdk.sh."
)
COMPONENTS = (
    "docker",
    "compose",
    "ci",
    "tests",
    "lint",
    "precommit",
    "vscode",
    "devcontainer",
    "git",
    "install",
)
DEFAULT_COMPONENTS = frozenset({"tests", "lint", "git", "install"})
README_LANGUAGES = ("en", "vi", "bilingual")

_PACKAGE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_PROJECT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_DW_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def validate_sdk_mode(value: str) -> str:
    if value not in SDK_MODES:
        raise ValueError(
            f"unknown SDK mode {value!r}; valid: {', '.join(SDK_MODES)}"
        )
    return value


def validate_project_name(value: str) -> str:
    value = value.strip()
    if not value or value in {".", ".."}:
        raise ValueError("project directory name is required")
    if not _PROJECT_RE.fullmatch(value):
        raise ValueError(
            "project directory must start with a letter/digit and contain only "
            "letters, digits, dot, dash or underscore"
        )
    return value


def derive_package_name(value: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9_]+", "_", value).strip("_").lower()
    if not name or not name[0].isalpha():
        name = f"dw_{name}" if name else "dw"
    if keyword.iskeyword(name):
        name = f"{name}_dw"
    return name


def validate_package_name(value: str) -> str:
    if not _PACKAGE_RE.fullmatch(value):
        raise ValueError(
            "python package name must use lowercase letters, digits and underscores"
        )
    if keyword.iskeyword(value):
        raise ValueError("python package name must not be a Python keyword")
    return value


def derive_dw_id(value: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9]+", "-", value).strip("-").lower()
    return name or "my-dw"


def validate_dw_id(value: str) -> str:
    if not _DW_RE.fullmatch(value):
        raise ValueError(
            "DW package id must use lowercase letters, digits and dashes"
        )
    return value


def parse_components(values: str | Iterable[str] | None) -> frozenset[str]:
    if values is None:
        return frozenset(DEFAULT_COMPONENTS)
    if isinstance(values, str):
        items = [item.strip() for item in values.split(",") if item.strip()]
    else:
        items = [str(item).strip() for item in values if str(item).strip()]
    unknown = sorted(set(items) - set(COMPONENTS))
    if unknown:
        raise ValueError(
            f"unknown component(s): {', '.join(unknown)}; "
            f"valid: {', '.join(COMPONENTS)}"
        )
    return frozenset(items)
