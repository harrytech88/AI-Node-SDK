# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""SDK-managed Node lifecycle: validation, context, tracing, normalization."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from dw_sdk.errors.base import normalize_exception, validation_error
from dw_sdk.node.base import BaseNode, NodeContext


def _serializable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return value


async def run_node(node: BaseNode, raw_input: Any, context: NodeContext) -> dict[str, Any]:
    context.check_active()
    started = time.perf_counter()
    await context.tracer.emit(
        "node.start",
        node_id=node.id,
        input=_serializable(raw_input),
    )

    validated_input: Any = raw_input
    if node.input_schema is not None:
        try:
            if isinstance(raw_input, BaseModel):
                validated_input = node.input_schema.model_validate(raw_input.model_dump())
            else:
                validated_input = node.input_schema.model_validate(raw_input)
        except PydanticValidationError as exc:
            error = normalize_exception(exc, operation=f"node.{node.id}.input")
            await context.tracer.emit(
                "node.error",
                node_id=node.id,
                status="error",
                input=_serializable(raw_input),
                error_code=error.code,
                duration_ms=(time.perf_counter() - started) * 1000.0,
            )
            raise error from exc

    attempt = 0
    while True:
        attempt += 1
        if context.hooks is not None:
            await context.hooks.before_node(node, validated_input, context)
        try:
            with context.telemetry.span(
                "node.execute",
                {
                    "node.id": node.id,
                    "graph.id": context.execution.graph_id,
                    "execution.id": context.execution.execution_id,
                    "attempt.id": context.execution.attempt_id,
                    "node.attempt": attempt,
                },
            ):
                result = await node.execute(validated_input, context)
                context.check_active()
        except Exception as exc:
            node_error: Any = (
                exc
                if hasattr(exc, "code")
                else normalize_exception(exc, operation=f"node.{node.id}")
            )
            if context.hooks is not None:
                await context.hooks.on_error(node, node_error, context)
            policy = node.retry_policy
            if policy is not None and policy.should_retry(node_error, attempt):
                await context.tracer.emit(
                    "node.retry",
                    node_id=node.id,
                    status="retry",
                    input=_serializable(validated_input),
                    error_code=getattr(node_error, "code", type(exc).__name__),
                    metadata={"attempt": attempt},
                )
                await asyncio.sleep(policy.backoff_seconds * attempt)
                continue
            await context.tracer.emit(
                "node.error",
                node_id=node.id,
                status="error",
                input=_serializable(validated_input),
                error_code=getattr(node_error, "code", type(exc).__name__),
                duration_ms=(time.perf_counter() - started) * 1000.0,
            )
            if node_error is exc:
                raise
            raise node_error from exc
        finally:
            context.telemetry.record_histogram(
                "node.duration",
                (time.perf_counter() - started) * 1000.0,
                {"node.id": node.id, "graph.id": context.execution.graph_id},
            )
        if context.hooks is not None:
            await context.hooks.after_node(node, _serializable(result), context)
        break

    if node.output_schema is not None:
        try:
            if isinstance(result, BaseModel):
                validated_output = node.output_schema.model_validate(result.model_dump())
            else:
                validated_output = node.output_schema.model_validate(result)
        except PydanticValidationError as exc:
            error = normalize_exception(exc, operation=f"node.{node.id}.output")
            await context.tracer.emit(
                "node.error",
                node_id=node.id,
                status="error",
                input=_serializable(validated_input),
                output=_serializable(result),
                error_code=error.code,
                duration_ms=(time.perf_counter() - started) * 1000.0,
            )
            raise error from exc
        output = (
            validated_output.model_dump(mode="json")
            if isinstance(validated_output, BaseModel)
            else dict(validated_output)
        )
    elif isinstance(result, BaseModel):
        output = result.model_dump(mode="json")
    elif result is None:
        output = {}
    elif not isinstance(result, dict):
        error = validation_error(
            "Node output must be a mapping or Pydantic model",
            node=node.id,
            output_type=type(result).__name__,
        )
        await context.tracer.emit(
            "node.error",
            node_id=node.id,
            status="error",
            input=_serializable(validated_input),
            output=_serializable(result),
            error_code=error.code,
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )
        raise error
    else:
        output = result

    await context.tracer.emit(
        "node.end",
        node_id=node.id,
        status="ok",
        input=_serializable(validated_input),
        output=output,
        duration_ms=(time.perf_counter() - started) * 1000.0,
    )
    return output
