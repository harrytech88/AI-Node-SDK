# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Per-attempt scope that produces fresh NodeContext instances."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from dw_sdk.artifacts.store import ArtifactStore
from dw_sdk.config.schemas import MemorySettings
from dw_sdk.contracts.envelopes import ArtifactRef, ExecutionMetadata
from dw_sdk.errors.base import concurrency_error
from dw_sdk.llm.service import LLMService, TracedLLMService
from dw_sdk.mcp.client import ToolInvoker
from dw_sdk.memory.models import MemoryScope
from dw_sdk.memory.service import MemoryService
from dw_sdk.memory.store import MemoryStore
from dw_sdk.node.base import BaseNode, NodeContext, NodeHooks
from dw_sdk.observability.telemetry import Telemetry, logger_for
from dw_sdk.observability.tracing import NoopTracer, TraceRecorder
from dw_sdk.resources.manifest import PackageResourceResolver
from dw_sdk.runtime.concurrency import CancellationHandle, Deadline
from dw_sdk.skills import AgentsInstructions, SkillCatalog


@dataclass
class GraphServices:
    """Service-scoped, concurrency-safe dependencies shared by Graphs."""

    llm: LLMService
    tools: ToolInvoker
    artifacts: ArtifactStore
    resources: PackageResourceResolver
    telemetry: Telemetry
    config: Mapping[str, Any]
    node_hooks: NodeHooks | None = None
    skills: SkillCatalog = field(default_factory=SkillCatalog)
    agents_md: AgentsInstructions = field(default_factory=AgentsInstructions)
    memory: MemoryStore | None = None
    memory_settings: MemorySettings = field(default_factory=MemorySettings)


class AttemptScope:
    """Execution/attempt-specific values. Never reuse across attempts."""

    def __init__(
        self,
        *,
        execution: ExecutionMetadata,
        services: GraphServices,
        deadline: Deadline,
        cancellation: CancellationHandle,
        input_artifacts: Sequence[ArtifactRef] | None = None,
        tracer: TraceRecorder | None = None,
        memory_scope: MemoryScope | None = None,
    ) -> None:
        self.execution = execution
        self.services = services
        self.deadline = deadline
        self.cancellation = cancellation
        self.input_artifacts = list(input_artifacts or [])
        self.tracer = tracer or NoopTracer()
        self.memory_scope = memory_scope or MemoryScope.from_execution(execution)
        self._used_nodes: list[str] = []

    def context_for(self, node: BaseNode | str) -> NodeContext:
        node_id = node if isinstance(node, str) else node.id
        if node_id in self._used_nodes:
            # Sequential re-execution of a node on LangGraph resume is legal; the
            # list only exists to make accidental state sharing visible in tests.
            self._used_nodes.append(node_id)
        else:
            self._used_nodes.append(node_id)
        self.cancellation.check()
        self.deadline.check()
        llm: LLMService = self.services.llm
        if not isinstance(self.tracer, NoopTracer):
            llm = TracedLLMService(llm, self.tracer, node_id)
        memory = MemoryService(
            self.services.memory,
            scope=self.memory_scope,
            settings=self.services.memory_settings,
            telemetry=self.services.telemetry,
            source_execution_id=self.execution.execution_id,
            source_node_id=node_id,
        )
        return NodeContext(
            node_id=node_id,
            execution=self.execution,
            resources=self.services.resources,
            llm=llm,
            tools=self.services.tools,
            artifacts=self.services.artifacts,
            input_artifacts=self.input_artifacts,
            config=dict(self.services.config),
            logger=logger_for(
                f"dw.node.{node_id}",
                execution_id=self.execution.execution_id,
                attempt_id=self.execution.attempt_id,
                graph_id=self.execution.graph_id,
                node_id=node_id,
            ),
            telemetry=self.services.telemetry,
            tracer=self.tracer,
            deadline=self.deadline,
            cancellation=self.cancellation,
            hooks=self.services.node_hooks,
            skills=self.services.skills,
            agents_md=self.services.agents_md,
            memory=memory,
        )


def scope_from_config(config: Mapping[str, Any] | None) -> AttemptScope:
    """Read the attempt scope from a LangGraph RunnableConfig."""

    if not config:
        raise concurrency_error("Node scope is missing from Graph configuration")
    configurable = config.get("configurable") or {}
    scope = configurable.get("dw_scope")
    if not isinstance(scope, AttemptScope):
        raise concurrency_error("Node scope is missing from Graph configuration")
    return scope
