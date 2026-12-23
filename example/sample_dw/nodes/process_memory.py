# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Sample Nodes sharing process-scoped memory across Graph steps."""

from __future__ import annotations

from dw_sdk import BaseNode, NodeContext
from pydantic import BaseModel


class RememberMemoryInput(BaseModel):
    customer_id: str
    note: str


class RememberMemoryOutput(BaseModel):
    scope: str
    saved: bool


class RememberMemoryNode(BaseNode[RememberMemoryInput, RememberMemoryOutput]):
    node_id = "remember-memory"
    input_schema = RememberMemoryInput
    output_schema = RememberMemoryOutput

    async def execute(
        self, input: RememberMemoryInput, context: NodeContext
    ) -> RememberMemoryOutput:
        context.check_active()
        await context.memory.remember(
            input.note,
            kind="fact",
            key=f"customer:{input.customer_id}",
            tags=["process-memory", "customer"],
        )
        return RememberMemoryOutput(
            scope=context.memory.scope.scope_id,
            saved=True,
        )


class RecallMemoryInput(BaseModel):
    customer_id: str


class RecallMemoryOutput(BaseModel):
    scope: str
    memory: str


class RecallMemoryNode(BaseNode[RecallMemoryInput, RecallMemoryOutput]):
    node_id = "recall-memory"
    input_schema = RecallMemoryInput
    output_schema = RecallMemoryOutput

    async def execute(
        self, input: RecallMemoryInput, context: NodeContext
    ) -> RecallMemoryOutput:
        context.check_active()
        loaded = await context.memory.load(tags=["process-memory"])
        return RecallMemoryOutput(
            scope=context.memory.scope.scope_id,
            memory=loaded.render(),
        )
