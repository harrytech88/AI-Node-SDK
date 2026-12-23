# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""AI Node Service lifecycle: package, stores, Graph compilation, workers."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from dw_sdk.artifacts.store import ArtifactStore, create_artifact_store
from dw_sdk.config.schemas import ConfigError
from dw_sdk.errors.base import checkpoint_error, resource_error
from dw_sdk.evaluation.runner import EvaluationEmitter, EvaluationPublisher
from dw_sdk.execution.memory import MemoryExecutionStore
from dw_sdk.execution.models import ExecutionStore
from dw_sdk.execution.scope import GraphServices
from dw_sdk.integrations.flowable.client import FlowableClient
from dw_sdk.integrations.flowable.worker import FlowableWorker
from dw_sdk.llm.service import LLMService, OpenAIProvider
from dw_sdk.mcp.client import DisabledToolInvoker, ToolInvoker
from dw_sdk.mcp.router import create_mcp_tool_invoker
from dw_sdk.memory.store import InMemoryMemoryStore, MemoryStore
from dw_sdk.observability.telemetry import Telemetry, configure_logging, setup_telemetry
from dw_sdk.package import DWPackage
from dw_sdk.runtime.concurrency import ConcurrencyLimiter, GracefulStop

from ai_node_service.events.ingress import EventIngress
from ai_node_service.metrics import MetricsRegistry
from ai_node_service.package import load_package
from ai_node_service.persistence.checkpoint import create_checkpointer
from ai_node_service.persistence.memory import PostgresMemoryStore
from ai_node_service.persistence.postgres import PostgresExecutionStore
from ai_node_service.runtime.async_invocation import AsyncInvocationWorker
from ai_node_service.runtime.engine import ExecutionEngine
from ai_node_service.runtime.recovery import RecoveryWorker
from ai_node_service.runtime.webhook import AsyncWebhookPublisher
from ai_node_service.settings import AppSettings

logger = logging.getLogger(__name__)


class ServiceRuntime:
    def __init__(
        self,
        settings: AppSettings,
        *,
        package: DWPackage | None = None,
        store: ExecutionStore | None = None,
        checkpointer: Any | None = None,
        llm: LLMService | None = None,
        tools: ToolInvoker | None = None,
        artifacts: ArtifactStore | None = None,
        memory: MemoryStore | None = None,
        telemetry: Telemetry | None = None,
        metrics: MetricsRegistry | None = None,
        start_workers: bool = True,
    ) -> None:
        self.settings = settings
        self._package_override = package
        self._store_override = store
        self._checkpointer_override = checkpointer
        self._llm_override = llm
        self._tools_override = tools
        self._artifacts_override = artifacts
        self._memory_override = memory
        self._telemetry_override = telemetry
        self.metrics = metrics or MetricsRegistry()
        self._start_workers = start_workers

        self.package: DWPackage | None = None
        self.store: ExecutionStore | None = None
        self.memory_store: MemoryStore | None = None
        self.checkpointer: Any | None = None
        self.telemetry: Telemetry = telemetry or Telemetry(enabled=False)
        self.services: GraphServices | None = None
        self.engine: ExecutionEngine | None = None
        self.ingress: EventIngress | None = None
        self.recovery: RecoveryWorker | None = None
        self.async_worker: AsyncInvocationWorker | None = None
        self.webhook_publisher: AsyncWebhookPublisher | None = None
        self.flowable_worker: FlowableWorker | None = None
        self.flowable_client: FlowableClient | None = None
        self.evaluation_emitter: EvaluationEmitter | None = None
        self.evaluation_publisher: EvaluationPublisher | None = None

        self._tasks: list[asyncio.Task] = []
        self._stop = GracefulStop()
        self._checkpointer_manager: Any | None = None
        self._owns_store = store is None
        self._owns_memory = memory is None
        self._owns_clients: list[Any] = []
        self.ready = False
        self.startup_error: str | None = None

    async def start(self) -> None:
        if self.ready:
            return
        # Reset after a previous stop/failed start so a retry can start workers.
        self._stop = GracefulStop()
        try:
            await self._start()
        except BaseException:
            logger.exception("Service startup failed; cleaning up partial resources")
            try:
                await self.stop()
            except Exception:
                logger.warning("Partial-start cleanup failed", exc_info=True)
            raise

    async def _start(self) -> None:
        settings = self.settings
        configure_logging(settings.log_level, json_logs=settings.service.json_logs)
        self._validate_security()
        self.telemetry = self._telemetry_override or setup_telemetry(settings.telemetry)

        self.package = self._package_override or load_package(settings.service.package)
        if settings.runtime.resource_overrides:
            self.package.resources = self.package.resources.with_overrides(
                settings.runtime.resource_overrides
            )
        self.package.resources.validate_overrides()
        self.package.validate()
        self._validate_package_identity(self.package)

        self.store = self._store_override or self._create_store()
        await self.store.initialize()
        if not await self.store.ping():
            raise checkpoint_error("Execution store is not reachable")

        self.memory_store = (
            self._memory_override
            if self._memory_override is not None
            else self._build_memory_store()
        )
        if self.memory_store is not None:
            await self.memory_store.initialize()
            if not await self.memory_store.ping():
                raise checkpoint_error("Memory store is not reachable")

        if self._checkpointer_override is not None:
            self.checkpointer = self._checkpointer_override
        else:
            self._checkpointer_manager = create_checkpointer(
                settings.checkpoint, database_dsn=settings.database.dsn_value
            )
            self.checkpointer = await self._checkpointer_manager.__aenter__()
            if settings.checkpoint.backend == "memory":
                environment = settings.environment.lower()
                if environment not in {"local", "test", "dev", "development"}:
                    logger.warning(
                        "Non-durable in-memory LangGraph checkpointer is active outside local/test"
                    )

        llm = self._llm_override or self._build_llm()
        tools = self._tools_override or self._build_tools()
        artifacts = self._artifacts_override or self._build_artifacts()
        if self._llm_override is None:
            self._owns_clients.append(llm)
        if self._tools_override is None:
            self._owns_clients.append(tools)

        config_snapshot = settings.model_dump(mode="json")
        self.services = GraphServices(
            llm=llm,
            tools=tools,
            artifacts=artifacts,
            resources=self.package.resources,
            telemetry=self.telemetry,
            config=config_snapshot,
            skills=self.package.skills,
            agents_md=self.package.agents_md,
            memory=self.memory_store,
            memory_settings=settings.memory,
        )

        compiled: dict[str, Any] = {}
        for graph_id, spec in self.package.graphs.items():
            try:
                compiled[graph_id] = spec.builder(self.services, self.checkpointer)
            except Exception as exc:
                raise resource_error(
                    "Graph could not be compiled", graph_id=graph_id
                ) from exc

        self.evaluation_emitter = EvaluationEmitter(
            settings.evaluation,
            self.store,
            capture_content=settings.telemetry.capture_content,
        )
        self.evaluation_publisher = EvaluationPublisher(settings.evaluation, self.store)

        self.engine = ExecutionEngine(
            package_id=self.package.package_id,
            package_version=self.package.version,
            compatibility_id=self.package.compute_compatibility_id(),
            graph_specs=self.package.graphs,
            graphs=compiled,
            store=self.store,
            settings=settings,
            services=self.services,
            telemetry=self.telemetry,
            checkpointer=self.checkpointer,
            limiter=ConcurrencyLimiter(
                settings.runtime.global_concurrency, settings.runtime.per_graph_concurrency
            ),
            evaluation=self.evaluation_emitter,
            on_suspended=self._on_suspended,
        )
        self.ingress = EventIngress(
            settings=settings, store=self.store, engine=self.engine, telemetry=self.telemetry
        )

        if self._start_workers:
            self._start_background_workers()

        self.ready = True
        logger.info(
            "AI Node Service ready",
            extra={
                "package_id": self.package.package_id,
                "package_version": self.package.version,
                "graphs": sorted(self.package.graphs),
            },
        )

    def _validate_security(self) -> None:
        if (
            self.settings.events.secret is None
            and not self.settings.events.insecure_dev_mode
        ):
            raise ConfigError(
                "Event ingress secret is not configured and insecure_dev_mode is disabled"
            )

    def _validate_package_identity(self, package: DWPackage) -> None:
        configured = self.settings.package
        # Defaults mean "not configured"; DWPackage remains the source of truth.
        if configured.id not in {"", "dw-package"} and configured.id != package.package_id:
            raise ConfigError(
                "Configured package id does not match the loaded DW package: "
                f"config={configured.id!r}, package={package.package_id!r}"
            )
        if configured.version not in {"", "0.0.0"} and configured.version != package.version:
            raise ConfigError(
                "Configured package version does not match the loaded DW package: "
                f"config={configured.version!r}, package={package.version!r}"
            )

    def _create_store(self) -> ExecutionStore:
        dsn = self.settings.database.dsn_value
        if dsn:
            return PostgresExecutionStore(
                dsn,
                min_size=self.settings.database.pool_min_size,
                max_size=self.settings.database.pool_max_size,
                command_timeout=self.settings.database.command_timeout_seconds,
                schema_name=self.settings.database.schema_name,
                metrics=self.metrics,
                telemetry=self.telemetry,
            )
        environment = self.settings.environment.lower()
        if environment not in {"local", "test", "dev", "development"}:
            raise checkpoint_error(
                "DATABASE DSN is required outside local/test; in-memory store is not durable"
            )
        logger.warning("Using non-durable in-memory execution store")
        return MemoryExecutionStore()

    def _build_llm(self) -> LLMService:
        if not self.settings.llm.enabled:
            return LLMService(None, self.settings.llm, telemetry=self.telemetry)
        if not self.settings.llm.base_url.strip() or not self.settings.llm.model.strip():
            raise ConfigError(
                "llm.base_url and llm.model are required when llm.enabled=true"
            )
        provider = OpenAIProvider(self.settings.llm)
        return LLMService(provider, self.settings.llm, telemetry=self.telemetry)

    def _build_tools(self) -> ToolInvoker:
        if not self.settings.mcp.enabled:
            return DisabledToolInvoker()
        if not self.settings.mcp.servers and not self.settings.mcp.base_url.strip():
            raise ConfigError("mcp.base_url is required when mcp.enabled=true")
        return create_mcp_tool_invoker(self.settings.mcp, telemetry=self.telemetry)

    def _build_artifacts(self) -> ArtifactStore:
        return create_artifact_store(self.settings.artifacts)

    def _build_memory_store(self) -> MemoryStore | None:
        memory = self.settings.memory
        if not memory.enabled:
            return None
        if memory.backend == "memory":
            environment = self.settings.environment.lower()
            if environment not in {"local", "test", "dev", "development"}:
                raise ConfigError(
                    "memory.backend=memory is only allowed in local/test; "
                    "use memory.backend=postgres for durable process memory"
                )
            logger.warning("Using non-durable in-memory process memory store")
            return InMemoryMemoryStore()
        dsn = memory.dsn_value or self.settings.database.dsn_value
        if not dsn:
            raise ConfigError(
                "memory.backend=postgres requires memory.dsn or database.dsn"
            )
        return PostgresMemoryStore(
            dsn,
            min_size=self.settings.database.pool_min_size,
            max_size=self.settings.database.pool_max_size,
            command_timeout=self.settings.database.command_timeout_seconds,
            schema_name=self.settings.database.schema_name,
            metrics=self.metrics,
            telemetry=self.telemetry,
        )

    def _start_background_workers(self) -> None:
        if self.settings.service.start_recovery_worker and self.recovery is None:
            self.recovery = RecoveryWorker(
                settings=self.settings,
                store=self.store,  # type: ignore[arg-type]
                ingress=self.ingress,  # type: ignore[arg-type]
                telemetry=self.telemetry,
                evaluation_publisher=self.evaluation_publisher,
                checkpointer=self.checkpointer,
                memory_store=self.memory_store,
            )
            self._tasks.append(asyncio.create_task(self.recovery.run(), name="dw-recovery"))
        if (
            self.settings.runtime.async_invocation_enabled
            and self.engine is not None
            and self.async_worker is None
        ):
            self.async_worker = AsyncInvocationWorker(
                settings=self.settings,
                store=self.store,  # type: ignore[arg-type]
                engine=self.engine,
                telemetry=self.telemetry,
            )
            self._tasks.append(
                asyncio.create_task(self.async_worker.run(), name="dw-async-invocation")
            )
        if (
            self.settings.runtime.async_webhook_enabled
            and self.webhook_publisher is None
        ):
            self.webhook_publisher = AsyncWebhookPublisher(
                settings=self.settings,
                store=self.store,  # type: ignore[arg-type]
                telemetry=self.telemetry,
            )
            self._tasks.append(
                asyncio.create_task(
                    self.webhook_publisher.run(), name="dw-async-webhook"
                )
            )
        if self.settings.flowable.enabled and self.engine is not None:
            from dw_sdk.config.schemas import FlowableSettings

            flowable_settings: FlowableSettings = self.settings.flowable
            self.flowable_client = FlowableClient(flowable_settings, telemetry=self.telemetry)
            self.flowable_worker = FlowableWorker(
                self.flowable_client,
                self.engine.invoke_flowable,
                flowable_settings,
                telemetry=self.telemetry,
            )
            self._tasks.append(
                asyncio.create_task(self.flowable_worker.run(), name="dw-flowable-worker")
            )

    async def _on_suspended(self, execution_id: str, correlation_ids: list[str]) -> None:
        # Event-arrival-during-suspension-commit: durable inbox is scanned after the
        # suspension metadata commit so no wake-up is lost.
        if self.ingress is not None:
            await self.ingress.process_pending(limit=20)

    async def stop(self) -> None:
        self._stop.request()
        if self.flowable_worker is not None:
            self.flowable_worker.request_stop()
        if self.recovery is not None:
            self.recovery.request_stop()
        if self.async_worker is not None:
            self.async_worker.request_stop()
        if self.webhook_publisher is not None:
            self.webhook_publisher.request_stop()
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*self._tasks, return_exceptions=True),
                    timeout=max(1.0, self.settings.runtime.shutdown_grace_seconds),
                )
            except TimeoutError:
                logger.warning("Background worker drain timed out")
        self._tasks.clear()
        if self.flowable_client is not None:
            await self.flowable_client.close()
        for client in self._owns_clients:
            try:
                await client.close()
            except Exception:
                logger.debug("client close failed", exc_info=True)
        self._owns_clients.clear()
        if self.webhook_publisher is not None:
            await self.webhook_publisher.close()
            self.webhook_publisher = None
        if self.services is not None:
            close_artifacts = getattr(self.services.artifacts, "close", None)
            if close_artifacts is not None:
                try:
                    await close_artifacts()
                except Exception:
                    logger.debug("artifact store close failed", exc_info=True)
        if self.memory_store is not None and self._owns_memory:
            await self.memory_store.close()
        self.memory_store = None
        if self.store is not None and self._owns_store:
            await self.store.close()
        if self._checkpointer_manager is not None:
            await self._checkpointer_manager.__aexit__(None, None, None)
            self._checkpointer_manager = None
        self.ready = False

    async def readiness(self) -> tuple[bool, dict[str, Any]]:
        details: dict[str, Any] = {
            "ready": self.ready,
            "startup_error": self.startup_error,
            "package": self.package.package_id if self.package else None,
            "checkpoint_backend": self.settings.checkpoint.backend,
        }
        if not self.ready or self.store is None:
            return False, details
        details["store"] = await self.store.ping()
        details["checkpointer"] = await self._checkpointer_ready()
        if self.settings.memory.enabled:
            details["memory"] = (
                await self.memory_store.ping()
                if self.memory_store is not None
                else False
            )
        ready = bool(details["store"] and details["checkpointer"])
        if self.settings.memory.enabled:
            ready = ready and bool(details.get("memory"))
        return ready, details

    async def _checkpointer_ready(self) -> bool:
        if self.checkpointer is None:
            return False
        if self.settings.checkpoint.backend == "memory":
            return True
        probe = getattr(self.checkpointer, "aget_tuple", None)
        if probe is None:
            return True
        try:
            await probe(
                {"configurable": {"thread_id": "__readiness_probe__"}}
            )
            return True
        except Exception:
            logger.warning("Checkpointer readiness probe failed", exc_info=True)
            return False
