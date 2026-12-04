# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Failure demo Graph for BusinessError/TechnicalError Flowable mapping."""

from __future__ import annotations

from typing import TypedDict

from dw_sdk.integrations.langgraph import as_langgraph_node
from langgraph.graph import END, START, StateGraph

from sample_dw.nodes.failure import FailureInput, FailureNode, FailureOutput


class FailureState(TypedDict, total=False):
    mode: str
    ok: bool


def build_failure_demo(services, checkpointer):
    node = FailureNode()
    graph = StateGraph(FailureState)
    graph.add_node("failure_demo", as_langgraph_node(node))
    graph.add_edge(START, "failure_demo")
    graph.add_edge("failure_demo", END)
    return graph.compile(checkpointer=checkpointer)


__all__ = ["FailureInput", "FailureOutput", "build_failure_demo"]
