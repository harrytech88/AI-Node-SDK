# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Sample Graph demonstrating process-scoped memory between AI Nodes."""

from __future__ import annotations

from typing import Any, TypedDict

from dw_sdk.integrations.langgraph import as_langgraph_node
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from sample_dw.nodes.process_memory import (
    RecallMemoryNode,
    RememberMemoryNode,
)


class ProcessMemoryInput(BaseModel):
    customer_id: str
    note: str


class ProcessMemoryOutput(BaseModel):
    customer_id: str
    scope: str
    memory: str


class ProcessMemoryState(TypedDict, total=False):
    customer_id: str
    note: str
    scope: str
    saved: bool
    memory: str


def build_process_memory(services: Any, checkpointer: Any):
    graph = StateGraph(ProcessMemoryState)
    graph.add_node("remember", as_langgraph_node(RememberMemoryNode()))
    graph.add_node("recall", as_langgraph_node(RecallMemoryNode()))
    graph.add_edge(START, "remember")
    graph.add_edge("remember", "recall")
    graph.add_edge("recall", END)
    return graph.compile(checkpointer=checkpointer)


__all__ = ["ProcessMemoryInput", "ProcessMemoryOutput", "build_process_memory"]
