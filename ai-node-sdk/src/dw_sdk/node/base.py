# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Node contract and execution-scoped context."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Generic, Protocol, TypeVar

from dw_sdk.artifacts.store import ArtifactStore
from dw_sdk.config.schemas import MemorySettings
from dw_sdk.contracts.envelopes import ArtifactRef, ExecutionMetadata
from dw_sdk.errors.base import TechnicalError, normalize_exception
from dw_sdk.llm.service import LLMService
from dw_sdk.mcp.client import ToolInvoker
from dw_sdk.memory.models import MemoryScope
from dw_sdk.memory.service import MemoryService
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.observability.tracing import TraceRecorder
from dw_sdk.resources.manifest import PackageResourceResolver
from dw_sdk.runtime.concurrency import CancellationHandle, Deadline
from dw_sdk.skills import AgentsInstructions, SkillCatalog

InputT = TypeVar("InputT")
OutputT = TypeVar("OutputT")


@dataclass(frozen=True)
class NodeRetryPolicy:
    """Opt-in per-Node retry policy for transient technical failures."""

    max_attempts: int = 1
    backoff_seconds: float = 0.0
    retry_codes: frozenset[str] = frozenset()

    def should_retry(self, error: TechnicalError, attempt: int) -> bool:
        if attempt >= self.max_attempts or not error.retryable:
            return False
        return not self.retry_codes or error.code in self.retry_codes


class NodeHooks(Protocol):
    async def before_node(
        self, node: BaseNode, input: Any, context: NodeContext
    ) -> None: ...

    async def after_node(
        self, node: BaseNode, output: dict[str, Any], context: NodeContext
    ) -> None: ...

    async def on_error(
        self, node: BaseNode, error: TechnicalError, context: NodeContext
    ) -> None: ...


class NodeContext:
    """A fresh context per Node execution.

    Contains no execution-specific mutable state outside this instance. Shared
    services (LLM client, HTTP pools) must themselves be concurrency-safe.
    """

    __slots__ = (
        "node_id",
        "execution",
        "resources",
        "llm",
        "tools",
        "artifacts",
        "input_artifacts",
        "config",
        "logger",
        "telemetry",
        "tracer",
        "deadline",
        "cancellation",
        "hooks",
        "skills",
        "agents_md",
        "memory",
    )

    def __init__(
        self,
        *,
        node_id: str,
        execution: ExecutionMetadata,
        resources: PackageResourceResolver,
        llm: LLMService,
        tools: ToolInvoker,
        artifacts: ArtifactStore,
        input_artifacts: Sequence[ArtifactRef],
        config: dict[str, Any],
        logger: Any,
        telemetry: Telemetry,
        tracer: TraceRecorder,
        deadline: Deadline,
        cancellation: CancellationHandle,
        hooks: NodeHooks | None = None,
        skills: SkillCatalog | None = None,
        agents_md: AgentsInstructions | None = None,
        memory: MemoryService | None = None,
    ) -> None:
        self.node_id = node_id
        self.execution = execution
        self.resources = resources
        self.llm = llm
        self.tools = tools
        self.artifacts = artifacts
        self.input_artifacts = list(input_artifacts)
        self.config = config
        self.logger = logger
        self.telemetry = telemetry
        self.tracer = tracer
        self.deadline = deadline
        self.cancellation = cancellation
        self.hooks = hooks
        self.skills = skills or SkillCatalog()
        self.agents_md = agents_md or AgentsInstructions()
        self.memory = memory or MemoryService(
            None,
            scope=MemoryScope.from_execution(execution),
            settings=MemorySettings(),
        )

    def check_active(self) -> None:
        self.cancellation.check()
        self.deadline.check()

    def side_effect_key(self, operation: str) -> str:
        """Stable idempotency key across safe retries (attempt id excluded)."""

        return f"{self.execution.execution_id}:{self.node_id}:{operation}"

    def scoped_correlation_id(self, external_id: str) -> str:
        """Namespace an external thread/subject id to this execution.

        Two executions may legitimately wait on the same external thread id. The
        event producer must send back the scoped value returned here; use it
        whenever a Graph author does not fully control the external id.
        """

        if not external_id:
            raise ValueError("external correlation id must not be empty")
        return f"{self.execution.execution_id}:{external_id}"

    def agent_instructions(self, *, skills: Sequence[str] = ()) -> str:
        """Render package AGENTS.md instructions and selected skills.

        Selected skills are appended in the order provided. Unknown skill names
        raise ``KeyError``.
        """

        blocks: list[str] = []
        agents_text = self.agents_md.render()
        if agents_text:
            blocks.append(agents_text)
        if skills:
            blocks.append(self.skills.render(skills))
        return "\n\n".join(blocks)

    async def call_tool(
        self,
        tool: str,
        arguments: dict[str, Any],
        *,
        operation: str | None = None,
        idempotency_key: str | None = None,
        timeout: float | None = None,
    ):
        """Invoke a tool with cancellation fencing and an idempotency key.

        The key is stable across retries of the same logical execution. A
        cancellation observed before or after the call is surfaced; side effects
        still require downstream idempotency, since distributed cancellation
        cannot roll back a call already accepted by another system.
        """

        self.check_active()
        key = idempotency_key or self.side_effect_key(operation or tool)
        remaining = self.deadline.remaining() if timeout is None else timeout
        started = time.perf_counter()
        await self.tracer.emit(
            "mcp.tool.start", node_id=self.node_id, metadata={"tool": tool}
        )
        try:
            result = await self.tools.invoke(
                tool,
                arguments,
                idempotency_key=key,
                timeout=remaining,
            )
            self.check_active()
        except Exception as exc:
            error = normalize_exception(exc, operation=f"mcp.{tool}")
            await self.tracer.emit(
                "mcp.tool.end",
                node_id=self.node_id,
                status="error",
                duration_ms=(time.perf_counter() - started) * 1000.0,
                metadata={"tool": tool},
                error_code=error.code,
            )
            raise
        await self.tracer.emit(
            "mcp.tool.end",
            node_id=self.node_id,
            status="ok",
            duration_ms=(time.perf_counter() - started) * 1000.0,
            output=result.content,
            metadata={"tool": tool},
        )
        return result

    @property
    def execution_id(self) -> str:
        return self.execution.execution_id

    @property
    def attempt_id(self) -> str:
        return self.execution.attempt_id


class BaseNode(ABC, Generic[InputT, OutputT]):
    """One lightweight Node abstraction with async execution.

    Nodes may be reused across executions. Never store mutable execution state on
    ``self``; use ``NodeContext`` and local variables instead.
    """

    node_id: str | None = None
    input_schema: type[InputT] | None = None
    output_schema: type[OutputT] | None = None
    retry_policy: NodeRetryPolicy | None = None

    @property
    def id(self) -> str:
        if self.node_id:
            return self.node_id
        name = type(self).__name__
        return name.removesuffix("Node").lower() or name.lower()

    @abstractmethod
    async def execute(self, input: Any, context: NodeContext) -> Any:
        raise NotImplementedError


class FunctionNode(BaseNode[dict, dict]):
    """Convenience Node for small functions without a class hierarchy."""

    def __init__(self, fn, *, node_id: str | None = None) -> None:
        self._fn = fn
        self.node_id = node_id or getattr(fn, "__name__", "function-node")

    async def execute(self, input: Any, context: NodeContext) -> Any:
        result = self._fn(input, context)
        if hasattr(result, "__await__"):
            return await result
        return result
