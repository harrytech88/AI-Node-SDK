# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Load the single DW package exposed by this service deployment."""

from __future__ import annotations

import importlib

from dw_sdk.errors.base import resource_error, validation_error
from dw_sdk.package import DWPackage


def load_package(target: str) -> DWPackage:
    """Import ``module:factory`` and return the package-owned dispatch mapping."""

    if ":" not in target:
        raise resource_error("Package target must use module:factory syntax", target=target)
    module_name, factory_name = target.split(":", 1)
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise resource_error("DW package module could not be imported", target=target) from exc
    factory = getattr(module, factory_name, None)
    if factory is None:
        raise resource_error("DW package factory was not found", target=target)
    try:
        package = factory()
    except Exception as exc:
        raise resource_error("DW package factory failed", target=target) from exc
    if not isinstance(package, DWPackage):
        raise validation_error("DW package factory must return a DWPackage", target=target)
    package.validate()
    return package
