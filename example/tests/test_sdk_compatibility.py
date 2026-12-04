# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Golden DW contract checks against the public SDK surface."""

from __future__ import annotations

import dw_sdk
import pytest
from pilot_dw import create_pilot_package
from sample_dw.main import create_package


def test_public_sdk_imports_are_available():
    for name in [
        "BaseNode",
        "FunctionNode",
        "NodeContext",
        "NodeHooks",
        "NodeRetryPolicy",
        "GraphInvocation",
        "GraphResult",
        "DWPackage",
        "GraphSpec",
        "PackageResourceResolver",
        "LLMService",
        "MCPToolClient",
        "ArtifactStore",
        "TechnicalError",
        "BusinessError",
    ]:
        assert hasattr(dw_sdk, name), name


def test_golden_dw_declares_compatible_sdk_contract():
    package = create_package()
    assert package.api_version == "dw-sdk/v1"
    assert package.requires_sdk == ">=1.0,<2.0"
    package.validate()
    package.validate_sdk(dw_sdk.__version__)


def test_golden_dw_rejects_incompatible_sdk():
    package = create_package()
    package.requires_sdk = ">=99.0,<100.0"
    with pytest.raises(ValueError, match="requires SDK"):
        package.validate_sdk(dw_sdk.__version__)


def test_golden_dw_rejects_invalid_api_version():
    package = create_package()
    package.api_version = "v1"
    with pytest.raises(ValueError, match="api_version"):
        package.validate()


def test_second_pilot_dw_builds_and_validates():
    package = create_pilot_package()
    package.validate()
    package.validate_sdk(dw_sdk.__version__)
    graph = package.graphs["pilot"].builder(None, None)
    assert graph is not None
