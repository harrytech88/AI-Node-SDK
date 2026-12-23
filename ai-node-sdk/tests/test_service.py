# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

from pathlib import Path

import pytest
from ai_node_service.runtime.recovery import RecoveryWorker
from ai_node_service.runtime.service import ServiceRuntime
from ai_node_service.settings import load_app_settings
from dw_sdk.artifacts.store import DisabledArtifactStore
from dw_sdk.config.schemas import ConfigError, MCPServerSettings, MCPSettings
from dw_sdk.errors.base import TechnicalError
from dw_sdk.execution.memory import MemoryExecutionStore
from dw_sdk.execution.models import (
    CorrelationRecord,
    CorrelationStatus,
    ExecutionRecord,
    ExecutionStatus,
)
from dw_sdk.mcp.client import DisabledToolInvoker
from dw_sdk.mcp.router import MCPToolRouter
from dw_sdk.memory.store import InMemoryMemoryStore
from dw_sdk.observability.telemetry import Telemetry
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


def test_enabled_integrations_require_explicit_endpoints():
    configured = settings()
    configured.llm.enabled = True
    configured.llm.base_url = ""
    configured.llm.model = ""
    runtime = ServiceRuntime(configured)
    with pytest.raises(ConfigError):
        runtime._build_llm()

    configured.mcp.enabled = True
    configured.mcp.base_url = ""
    with pytest.raises(ConfigError):
        runtime._build_tools()

    configured.mcp.enabled = False
    assert isinstance(runtime._build_tools(), DisabledToolInvoker)


async def test_multi_server_mcp_settings_build_router():
    configured = settings()
    configured.mcp = MCPSettings(
        enabled=True,
        servers={
            "crm": MCPServerSettings(
                base_url="http://crm",
                allowed_tools=["crm.lookup"],
            ),
            "kb": MCPServerSettings(
                base_url="http://kb",
                allowed_tools=["kb.search"],
            ),
        },
    )
    runtime = ServiceRuntime(configured)
    tools = runtime._build_tools()
    assert isinstance(tools, MCPToolRouter)
    assert tools.routes == {"crm.lookup": "crm", "kb.search": "kb"}
    await tools.close()


def test_memory_backend_local_only_for_in_memory():
    configured = settings()
    configured.memory.enabled = True
    configured.memory.backend = "memory"
    configured.environment = "local"
    runtime = ServiceRuntime(configured)
    assert isinstance(runtime._build_memory_store(), InMemoryMemoryStore)

    configured.environment = "production"
    with pytest.raises(ConfigError):
        runtime._build_memory_store()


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
    runtime.memory_store = InMemoryMemoryStore()
    runtime.checkpointer = _FakeCheckpointer()
    ready, details = await runtime.readiness()
    assert ready is True
    assert details["store"] is True
    assert details["checkpointer"] is True
    assert details["memory"] is True

    runtime.checkpointer = _FakeCheckpointer(fail=True)
    ready, details = await runtime.readiness()
    assert ready is False
    assert details["checkpointer"] is False


class _MissingCheckpoint:
    async def aget_tuple(self, config):
        return None


class _BrokenCheckpoint:
    async def aget_tuple(self, config):
        raise RuntimeError("checkpoint store unavailable")


class _OrphanCheckpoint:
    def __init__(self, *, timestamp: str = "2020-01-01T00:00:00+00:00") -> None:
        self.timestamp = timestamp
        self.deleted: list[str] = []

    async def alist(self, config, *, limit=None):
        from types import SimpleNamespace

        yield SimpleNamespace(
            config={"configurable": {"thread_id": "orphan-thread"}},
            checkpoint={"ts": self.timestamp},
        )

    async def adelete_thread(self, thread_id: str) -> None:
        self.deleted.append(thread_id)


async def _waiting_execution(store, execution_id: str) -> None:
    await store.create_execution(
        ExecutionRecord(
            execution_id=execution_id,
            graph_id="g",
            package_id="p",
            package_version="1",
            compatibility_id="c",
            status=ExecutionStatus.PENDING,
            thread_id=execution_id,
        )
    )
    claim = await store.claim_attempt(
        execution_id,
        attempt_id=f"attempt-{execution_id}",
        trigger="test",
        resume_mode=None,
        from_statuses=[ExecutionStatus.PENDING],
        lease_seconds=60,
        worker_id="w",
    )
    assert claim is not None
    await store.suspend_execution(
        execution_id,
        claim.attempt.attempt_id,
        waiting_status=ExecutionStatus.WAITING_EXTERNAL,
        correlations=[
            CorrelationRecord(
                correlation_id=f"corr-{execution_id}",
                event_type="reply",
                execution_id=execution_id,
            )
        ],
        expires_at=None,
    )


async def test_reconciliation_fails_waiting_execution_without_checkpoint():
    store = MemoryExecutionStore()
    await store.initialize()
    await _waiting_execution(store, "wait-no-checkpoint")
    worker = RecoveryWorker(
        settings=settings(),
        store=store,
        ingress=None,  # type: ignore[arg-type]
        telemetry=Telemetry(enabled=False),
        checkpointer=_MissingCheckpoint(),
    )
    assert await worker.reconcile_once() == 1
    record = await store.get_execution("wait-no-checkpoint")
    assert record.status == ExecutionStatus.FAILED
    assert record.error_code == "CHECKPOINT_MISSING"
    correlation = await store.get_correlation("corr-wait-no-checkpoint", "reply")
    assert correlation.status == CorrelationStatus.CANCELLED


async def test_reconciliation_does_not_fail_on_transient_probe_error():
    store = MemoryExecutionStore()
    await store.initialize()
    await _waiting_execution(store, "wait-probe-error")
    worker = RecoveryWorker(
        settings=settings(),
        store=store,
        ingress=None,  # type: ignore[arg-type]
        telemetry=Telemetry(enabled=False),
        checkpointer=_BrokenCheckpoint(),
    )
    assert await worker.reconcile_once() == 0
    record = await store.get_execution("wait-probe-error")
    assert record.status == ExecutionStatus.WAITING_EXTERNAL


async def test_orphan_checkpoint_scan_is_read_only():
    store = MemoryExecutionStore()
    await store.initialize()
    worker = RecoveryWorker(
        settings=settings(),
        store=store,
        ingress=None,  # type: ignore[arg-type]
        telemetry=Telemetry(enabled=False),
        checkpointer=_OrphanCheckpoint(),
    )
    assert await worker.scan_orphan_checkpoints() == 1
    # No ledger record is created or mutated by detection.
    assert await store.get_execution("orphan-thread") is None


async def test_orphan_checkpoint_cleanup_requires_explicit_enable():
    store = MemoryExecutionStore()
    await store.initialize()
    checkpointer = _OrphanCheckpoint()
    configured = settings()
    configured.runtime.orphan_checkpoint_retention_seconds = 0
    worker = RecoveryWorker(
        settings=configured,
        store=store,
        ingress=None,  # type: ignore[arg-type]
        telemetry=Telemetry(enabled=False),
        checkpointer=checkpointer,
    )
    assert await worker.cleanup_orphan_checkpoints() == 0
    assert checkpointer.deleted == []


async def test_orphan_checkpoint_cleanup_deletes_old_orphans():
    store = MemoryExecutionStore()
    await store.initialize()
    checkpointer = _OrphanCheckpoint()
    configured = settings()
    configured.runtime.orphan_checkpoint_cleanup_enabled = True
    configured.runtime.orphan_checkpoint_retention_seconds = 0
    worker = RecoveryWorker(
        settings=configured,
        store=store,
        ingress=None,  # type: ignore[arg-type]
        telemetry=Telemetry(enabled=False),
        checkpointer=checkpointer,
    )
    assert await worker.cleanup_orphan_checkpoints() == 1
    assert checkpointer.deleted == ["orphan-thread"]


async def test_orphan_checkpoint_cleanup_respects_retention():
    store = MemoryExecutionStore()
    await store.initialize()
    from datetime import UTC, datetime

    checkpointer = _OrphanCheckpoint(timestamp=datetime.now(UTC).isoformat())
    configured = settings()
    configured.runtime.orphan_checkpoint_cleanup_enabled = True
    configured.runtime.orphan_checkpoint_retention_seconds = 3600
    worker = RecoveryWorker(
        settings=configured,
        store=store,
        ingress=None,  # type: ignore[arg-type]
        telemetry=Telemetry(enabled=False),
        checkpointer=checkpointer,
    )
    assert await worker.cleanup_orphan_checkpoints() == 0
    assert checkpointer.deleted == []
