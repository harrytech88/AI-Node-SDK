# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Second internal pilot DW built only on public SDK contracts."""

from __future__ import annotations

from pathlib import Path
from typing import Any, TypedDict

from dw_sdk import DWPackage, GraphSpec, PackageResourceResolver, ResumeMode
from langgraph.graph import END, START, StateGraph


class PilotState(TypedDict, total=False):
    value: int


def build_pilot_graph(services: Any, checkpointer: Any):
    graph = StateGraph(PilotState)
    graph.add_node("noop", lambda state: {"value": int(state.get("value", 0))})
    graph.add_edge(START, "noop")
    graph.add_edge("noop", END)
    return graph.compile(checkpointer=checkpointer)


def create_pilot_package() -> DWPackage:
    root = Path(__file__).parents[1] / "sample_dw" / "resources"
    resolver = PackageResourceResolver(root)
    resolver.load_all()
    return DWPackage(
        package_id="pilot-dw",
        version="1.0.0",
        api_version="dw-sdk/v1",
        requires_sdk=">=1.0,<2.0",
        graphs={
            "pilot": GraphSpec(
                graph_id="pilot",
                builder=build_pilot_graph,
                description="Minimal second pilot DW",
                allowed_resume_modes=frozenset({ResumeMode.EVENT}),
            )
        },
        resources=resolver,
    )
