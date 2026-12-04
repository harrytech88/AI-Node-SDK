# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Nodes that demonstrate normalized business/technical error mapping."""

from __future__ import annotations

from typing import Literal

from dw_sdk.errors.base import BusinessError
from dw_sdk.node.base import BaseNode, NodeContext
from pydantic import BaseModel


class FailureInput(BaseModel):
    mode: Literal["success", "business", "technical"] = "success"


class FailureOutput(BaseModel):
    ok: bool
    mode: str


class FailureNode(BaseNode[FailureInput, FailureOutput]):
    node_id = "failure-demo"
    input_schema = FailureInput
    output_schema = FailureOutput

    async def execute(self, input: FailureInput, context: NodeContext) -> FailureOutput:
        if input.mode == "business":
            raise BusinessError(
                "DEMO_REJECTED",
                "The demo business rule rejected this request.",
                details={"mode": input.mode},
                bpmn_error_code="DEMO_REJECTED",
            )
        if input.mode == "technical":
            raise RuntimeError("Simulated technical failure in failure-demo graph")
        return FailureOutput(ok=True, mode=input.mode)
