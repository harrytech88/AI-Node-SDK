# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Convenience adapter for using SDK Nodes inside native LangGraph Graphs."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langchain_core.runnables import RunnableConfig

from dw_sdk.execution.scope import scope_from_config
from dw_sdk.node.base import BaseNode
from dw_sdk.node.runner import run_node


def as_langgraph_node(
    node: BaseNode,
    *,
    input_key: str | None = None,
    output_key: str | None = None,
) -> Callable[..., Any]:
    """Wrap a Node as a LangGraph node callable.

    ``input_key`` extracts one state field; otherwise the whole state is passed.
    ``output_key`` nests the result; otherwise the result is merged into state.
    """

    async def _node(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        scope = scope_from_config(config)
        raw_input = state if input_key is None else state.get(input_key, {})
        result = await run_node(node, raw_input, scope.context_for(node))
        if output_key is None:
            return result
        return {output_key: result}

    _node.__name__ = node.id.replace("-", "_")
    return _node
