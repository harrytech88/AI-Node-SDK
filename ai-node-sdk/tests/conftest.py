# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Shared test fixtures for SDK, service, and sample package tests."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from ai_node_service.runtime.engine import ExecutionEngine
from ai_node_service.settings import load_app_settings
from dw_sdk.artifacts.store import LocalArtifactStore
from dw_sdk.contracts.envelopes import ArtifactRef
from dw_sdk.execution.memory import MemoryExecutionStore
from dw_sdk.execution.scope import GraphServices
from dw_sdk.llm.service import LLMService
from dw_sdk.memory.store import InMemoryMemoryStore
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.testing.fakes import FakeToolInvoker, ScriptedLLMProvider
from langgraph.checkpoint.memory import InMemorySaver
from sample_dw.main import create_package

ROOT = Path(__file__).parents[2]
EXAMPLE = ROOT / "example"
LOW_RISK_ANALYSIS = {
    "summary": "Low-risk agreement.",
    "risk_score": 12,
    "issues": [],
    "recommendation": "approve",
}
HIGH_RISK_ANALYSIS = {
    "summary": "High-risk agreement.",
    "risk_score": 91,
    "issues": ["Unlimited liability"],
    "recommendation": "reject",
}


@dataclass
class EngineHarness:
    engine: ExecutionEngine
    store: MemoryExecutionStore
    artifacts: LocalArtifactStore
    tools: FakeToolInvoker
    llm: LLMService
    settings: Any
    package: Any
    saver: InMemorySaver
    services: GraphServices

    async def artifact(self, text: str, name: str = "input.txt") -> ArtifactRef:
        return await self.artifacts.write(text.encode("utf-8"), filename=name)


@pytest.fixture
def engine_factory(tmp_path):
    async def make(
        responses: Sequence[str] | None = None,
        *,
        tools: FakeToolInvoker | None = None,
        settings_mutator=None,
    ) -> EngineHarness:
        settings = load_app_settings([EXAMPLE / "dw.yaml"])
        settings.artifacts.base_dir = str(tmp_path / "artifacts")
        settings.runtime.persist_final_output = True
        settings.llm.max_retries = 0
        settings.events.insecure_dev_mode = True
        settings.runtime.event_retry_backoff_seconds = 0.0
        if settings_mutator:
            settings_mutator(settings)
        package = create_package()
        responses = list(responses or [json.dumps(LOW_RISK_ANALYSIS)] * 10)
        llm = LLMService(
            ScriptedLLMProvider(responses), settings.llm, telemetry=Telemetry(enabled=False)
        )
        tool_invoker = tools or FakeToolInvoker(
            {
                "compliance.lookup": {"policy": "v1", "result": "pass"},
                "teams.send_message": {"message_id": "msg-1", "thread_id": "thread-1"},
                "email.send": {"email_id": "email-1", "thread_id": "email-thread-1"},
                "db.customer.get": {
                    "customer": {
                        "customer_id": "cust-1",
                        "name": "Alice Nguyen",
                        "email": "alice@example.test",
                        "tier": "gold",
                        "region": "SG",
                    }
                },
                "db.orders.list": {
                    "orders": [
                        {
                            "order_id": "ord-1001",
                            "customer_id": "cust-1",
                            "product_id": "laptop-pro",
                            "product_name": "ProBook X",
                            "status": "delivered",
                            "purchased_at": "2026-11-20",
                            "warranty_until": "2027-11-20",
                            "total": 1499.0,
                        }
                    ]
                },
                "kb.search": {
                    "chunks": [
                        {
                            "chunk_id": "kb-returns-1",
                            "doc_id": "returns-policy",
                            "title": "Return policy",
                            "text": "Delivered products can be returned within 30 days.",
                            "score": 4.0,
                            "citation": "returns-policy#kb-returns-1",
                        }
                    ]
                },
                "catalog.search": {
                    "candidates": [
                        {
                            "product_id": "laptop-budget",
                            "name": "BudgetBook 14",
                            "category": "laptop",
                            "price": 799,
                            "features": ["16GB RAM", "512GB SSD"],
                        },
                        {
                            "product_id": "laptop-pro",
                            "name": "ProBook X",
                            "category": "laptop",
                            "price": 1499,
                            "features": ["32GB RAM", "high-performance CPU"],
                        },
                        {
                            "product_id": "laptop-support",
                            "name": "CareBook 15",
                            "category": "laptop",
                            "price": 1199,
                            "features": ["24GB RAM", "3 year support"],
                        },
                    ]
                },
            }
        )
        artifacts = LocalArtifactStore(settings.artifacts)
        services = GraphServices(
            llm=llm,
            tools=tool_invoker,
            artifacts=artifacts,
            resources=package.resources,
            telemetry=Telemetry(enabled=False),
            config={},
            skills=package.skills,
            agents_md=package.agents_md,
            memory=InMemoryMemoryStore() if settings.memory.enabled else None,
            memory_settings=settings.memory,
        )
        saver = InMemorySaver()
        compiled = {gid: spec.builder(services, saver) for gid, spec in package.graphs.items()}
        store = MemoryExecutionStore()
        await store.initialize()
        engine = ExecutionEngine(
            package_id=package.package_id,
            package_version=package.version,
            compatibility_id=package.compute_compatibility_id(),
            graph_specs=package.graphs,
            graphs=compiled,
            store=store,
            settings=settings,
            services=services,
            telemetry=Telemetry(enabled=False),
            checkpointer=saver,
            worker_id="test-worker",
        )
        return EngineHarness(
            engine=engine,
            store=store,
            artifacts=artifacts,
            tools=tool_invoker,
            llm=llm,
            settings=settings,
            package=package,
            saver=saver,
            services=services,
        )

    return make


@pytest.fixture
def sample_package():
    return create_package()
