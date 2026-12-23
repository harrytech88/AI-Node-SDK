# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Node-level unit-test harness built on stable SDK contracts."""

from __future__ import annotations

import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from dw_sdk.artifacts.store import ArtifactStore, LocalArtifactStore
from dw_sdk.config.schemas import ArtifactSettings, LLMSettings, MemorySettings
from dw_sdk.contracts.envelopes import ArtifactRef, ExecutionMetadata
from dw_sdk.execution.scope import AttemptScope, GraphServices
from dw_sdk.llm.service import LLMService
from dw_sdk.memory.store import InMemoryMemoryStore, MemoryStore
from dw_sdk.node.base import BaseNode, NodeContext, NodeHooks
from dw_sdk.node.runner import run_node
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.package import DWPackage
from dw_sdk.resources.manifest import PackageResourceResolver
from dw_sdk.runtime.concurrency import CancellationHandle, Deadline
from dw_sdk.skills import AgentsInstructions, SkillCatalog
from dw_sdk.testing.fakes import FakeToolInvoker, ScriptedLLMProvider


class NodeTestHarness:
    """Run one Node in isolation with deterministic LLM, tool and artifact fakes.

    The harness builds a real ``AttemptScope`` and ``NodeContext`` using the
    same SDK runner used in production, but without the service, database,
    network, or real LLM/MCP endpoints.

    Example:
        harness = NodeTestHarness(
            llm_responses=['{"answer": "ok"}'],
            tools={"crm.lookup": {"customer_id": "c1"}},
        )
        result = await harness.run(MyNode(), {"question": "status"})
        assert result == {"answer": "ok"}
        assert harness.provider is not None
        assert harness.provider.calls
        assert harness.tools.calls[0][0] == "crm.lookup"

    Pass ``package=create_package()`` (or ``resources=...``) when the Node reads
    versioned package resources. Pass ``tmp_path / "artifacts"`` as
    ``artifacts_dir`` to control where local artifacts are written.
    """

    def __init__(
        self,
        *,
        package: DWPackage | None = None,
        resources: PackageResourceResolver | None = None,
        llm_responses: Sequence[Any] | str | None = None,
        llm_model: str = "test-model",
        tools: Mapping[str, Any] | FakeToolInvoker | None = None,
        artifacts: ArtifactStore | None = None,
        artifacts_dir: str | Path | None = None,
        config: Mapping[str, Any] | None = None,
        telemetry: Telemetry | None = None,
        node_hooks: NodeHooks | None = None,
        skills: SkillCatalog | None = None,
        agents_md: AgentsInstructions | None = None,
        memory: MemoryStore | None = None,
        memory_settings: MemorySettings | None = None,
        execution_id: str = "test-execution",
        attempt_id: str = "test-attempt",
        graph_id: str = "node-test",
        package_id: str | None = None,
        package_version: str | None = None,
        deadline_seconds: float = 30.0,
    ) -> None:
        self._tempdirs: list[tempfile.TemporaryDirectory[str]] = []
        self._closed = False

        self.package_id = package_id or (
            package.package_id if package is not None else "test-package"
        )
        self.package_version = package_version or (
            package.version if package is not None else "0.0.0"
        )
        self.execution_id = execution_id
        self.attempt_id = attempt_id
        self.graph_id = graph_id
        self.deadline_seconds = deadline_seconds
        self.telemetry = telemetry or Telemetry(enabled=False)

        self.resources = resources or (
            package.resources if package is not None else self._default_resources()
        )
        self.provider: ScriptedLLMProvider | None = None
        self.llm = self._build_llm(llm_responses, llm_model)
        self.tools = (
            tools if isinstance(tools, FakeToolInvoker) else FakeToolInvoker(dict(tools or {}))
        )
        self.artifacts = artifacts or self._default_artifacts(artifacts_dir)
        self.skills = (
            skills
            if skills is not None
            else (package.skills if package is not None else SkillCatalog())
        )
        self.agents_md = (
            agents_md
            if agents_md is not None
            else (package.agents_md if package is not None else AgentsInstructions())
        )
        if memory_settings is None:
            memory_settings = MemorySettings(enabled=memory is not None)
        if memory is None and memory_settings.enabled:
            memory = InMemoryMemoryStore()
        self.memory = memory
        self.memory_settings = memory_settings
        self.services = GraphServices(
            llm=self.llm,
            tools=self.tools,
            artifacts=self.artifacts,
            resources=self.resources,
            telemetry=self.telemetry,
            config=dict(config or {}),
            node_hooks=node_hooks,
            skills=self.skills,
            agents_md=self.agents_md,
            memory=self.memory,
            memory_settings=self.memory_settings,
        )
        self.scope: AttemptScope | None = None
        self.context: NodeContext | None = None

    def _new_tempdir(self) -> Path:
        temp = tempfile.TemporaryDirectory(prefix="dw-node-test-")
        self._tempdirs.append(temp)
        return Path(temp.name)

    def _default_resources(self) -> PackageResourceResolver:
        root = self._new_tempdir() / "resources"
        capability = root / "test-package"
        capability.mkdir(parents=True)
        (capability / "manifest.yaml").write_text(
            "apiVersion: dw-sdk/v1\n"
            "kind: Capability\n"
            "metadata:\n"
            "  id: test-package\n"
            "resources: {}\n",
            encoding="utf-8",
        )
        resolver = PackageResourceResolver(root)
        resolver.load_all()
        return resolver

    def _default_artifacts(self, directory: str | Path | None) -> LocalArtifactStore:
        base_dir = Path(directory) if directory is not None else self._new_tempdir() / "artifacts"
        return LocalArtifactStore(ArtifactSettings(base_dir=str(base_dir)))

    def _build_llm(
        self,
        llm_responses: Sequence[Any] | str | None,
        llm_model: str,
    ) -> LLMService:
        if llm_responses is None:
            return LLMService(
                None,
                LLMSettings(enabled=False),
                telemetry=self.telemetry,
            )
        responses = (
            [llm_responses] if isinstance(llm_responses, str) else list(llm_responses)
        )
        self.provider = ScriptedLLMProvider(responses)
        settings = LLMSettings(
            enabled=True,
            base_url="http://test.invalid/v1",
            model=llm_model,
            max_retries=0,
        )
        return LLMService(self.provider, settings, telemetry=self.telemetry)

    def make_scope(
        self,
        *,
        execution: ExecutionMetadata | None = None,
        execution_id: str | None = None,
        attempt_id: str | None = None,
        graph_id: str | None = None,
        deadline_seconds: float | None = None,
        cancellation: CancellationHandle | None = None,
        input_artifacts: Sequence[ArtifactRef] | None = None,
        tracer: Any | None = None,
    ) -> AttemptScope:
        """Create a fresh execution scope for one Node invocation."""

        metadata = execution or ExecutionMetadata(
            package_id=self.package_id,
            package_version=self.package_version,
            graph_id=graph_id or self.graph_id,
            execution_id=execution_id or self.execution_id,
            attempt_id=attempt_id or self.attempt_id,
        )
        return AttemptScope(
            execution=metadata,
            services=self.services,
            deadline=Deadline.after(
                self.deadline_seconds
                if deadline_seconds is None
                else deadline_seconds
            ),
            cancellation=cancellation or CancellationHandle(),
            input_artifacts=list(input_artifacts or []),
            tracer=tracer,
        )

    async def run(
        self,
        node: BaseNode | type[BaseNode],
        raw_input: Any,
        *,
        execution: ExecutionMetadata | None = None,
        execution_id: str | None = None,
        attempt_id: str | None = None,
        graph_id: str | None = None,
        deadline_seconds: float | None = None,
        cancellation: CancellationHandle | None = None,
        input_artifacts: Sequence[ArtifactRef] | None = None,
        tracer: Any | None = None,
    ) -> dict[str, Any]:
        """Run one Node through the SDK runner and return its JSON-ready output."""

        if self._closed:
            raise RuntimeError("NodeTestHarness is closed")
        node_instance = node() if isinstance(node, type) else node
        scope = self.make_scope(
            execution=execution,
            execution_id=execution_id,
            attempt_id=attempt_id,
            graph_id=graph_id,
            deadline_seconds=deadline_seconds,
            cancellation=cancellation,
            input_artifacts=input_artifacts,
            tracer=tracer,
        )
        context = scope.context_for(node_instance)
        self.scope = scope
        self.context = context
        return await run_node(node_instance, raw_input, context)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for temp in self._tempdirs:
            temp.cleanup()
        self._tempdirs.clear()

    def __enter__(self) -> NodeTestHarness:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
