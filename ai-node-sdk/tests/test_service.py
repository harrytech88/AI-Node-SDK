from __future__ import annotations

from pathlib import Path

import pytest
from ai_node_service.runtime.service import ServiceRuntime
from ai_node_service.settings import load_app_settings
from dw_sdk.artifacts.store import DisabledArtifactStore
from dw_sdk.config.schemas import ConfigError
from dw_sdk.errors.base import TechnicalError
from dw_sdk.execution.memory import MemoryExecutionStore
from dw_sdk.mcp.client import DisabledToolInvoker
from sample_dw.main import create_package

EXAMPLE = Path(__file__).parents[2] / "example"


class _FakeCheckpointer:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    async def aget_tuple(self, config):
        self.calls += 1
        if self.fail:
            raise RuntimeError("checkpoint unavailable")
        return None


def settings():
    return load_app_settings([EXAMPLE / "dw.yaml"])


def test_package_identity_is_validated():
    runtime = ServiceRuntime(settings())
    package = create_package()
    runtime.settings.package.id = "wrong-package"
    with pytest.raises(ConfigError):
        runtime._validate_package_identity(package)

    runtime.settings.package.id = package.package_id
    runtime.settings.package.version = "9.9.9"
    with pytest.raises(ConfigError):
        runtime._validate_package_identity(package)

    runtime.settings.package.version = package.version
    runtime._validate_package_identity(package)


def test_feature_flags_disable_tools_and_artifacts():
    configured = settings()
    configured.mcp.enabled = False
    configured.artifacts.enabled = False
    runtime = ServiceRuntime(configured)
    assert isinstance(runtime._build_tools(), DisabledToolInvoker)
    assert isinstance(runtime._build_artifacts(), DisabledArtifactStore)


async def test_disabled_tools_fail_explicitly():
    runtime = ServiceRuntime(settings())
    configured = settings()
    configured.mcp.enabled = False
    runtime.settings = configured
    with pytest.raises(TechnicalError) as error:
        await runtime._build_tools().invoke("catalog.search", {})
    assert error.value.code == "TOOL_DISABLED"
    assert error.value.retryable is False


async def test_checkpointer_readiness_probe():
    configured = settings()
    configured.checkpoint.backend = "postgres"
    runtime = ServiceRuntime(configured)
    runtime.checkpointer = _FakeCheckpointer()
    assert await runtime._checkpointer_ready() is True

    runtime.checkpointer = _FakeCheckpointer(fail=True)
    assert await runtime._checkpointer_ready() is False


async def test_readiness_reports_both_store_and_checkpointer():
    configured = settings()
    configured.checkpoint.backend = "postgres"
    runtime = ServiceRuntime(configured)
    runtime.ready = True
    runtime.store = MemoryExecutionStore()
    await runtime.store.initialize()
    runtime.checkpointer = _FakeCheckpointer()
    ready, details = await runtime.readiness()
    assert ready is True
    assert details["store"] is True
    assert details["checkpointer"] is True

    runtime.checkpointer = _FakeCheckpointer(fail=True)
    ready, details = await runtime.readiness()
    assert ready is False
    assert details["checkpointer"] is False
