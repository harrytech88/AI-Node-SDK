"""Node contract and execution-scoped context."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Any, Generic, TypeVar

from dw_sdk.artifacts.store import ArtifactStore
from dw_sdk.contracts.envelopes import ArtifactRef, ExecutionMetadata
from dw_sdk.llm.service import LLMService
from dw_sdk.mcp.client import ToolInvoker
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.observability.tracing import TraceRecorder
from dw_sdk.resources.manifest import PackageResourceResolver
from dw_sdk.runtime.concurrency import CancellationHandle, Deadline

InputT = TypeVar("InputT")
OutputT = TypeVar("OutputT")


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

    def check_active(self) -> None:
        self.cancellation.check()
        self.deadline.check()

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
