# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Map Flowable task variables to the stable logical invocation contract."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from dw_sdk.contracts.envelopes import ArtifactRef, ResumeMode
from dw_sdk.errors.base import validation_error
from dw_sdk.integrations.flowable.client import FlowableTask


@dataclass
class FlowableInvocation:
    graph_id: str
    execution_id: str | None
    input: dict[str, Any]
    artifacts: list[ArtifactRef]
    metadata: dict[str, Any]
    is_resume: bool = False
    resume_mode: ResumeMode = ResumeMode.FLOWABLE
    resume_event: dict[str, Any] | None = None
    raw: dict[str, Any] = field(default_factory=dict)


def _as_dict(value: Any, name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise validation_error(f"Flowable variable {name!r} is not valid JSON") from exc
        if not isinstance(parsed, dict):
            raise validation_error(f"Flowable variable {name!r} must be a JSON object")
        return parsed
    raise validation_error(f"Flowable variable {name!r} must be an object")


def _as_artifacts(value: Any) -> list[ArtifactRef]:
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise validation_error("Flowable artifacts variable is not valid JSON") from exc
    if not isinstance(value, list):
        raise validation_error("Flowable artifacts variable must be a list")
    return [ArtifactRef.model_validate(item) for item in value]


def parse_flowable_task(task: FlowableTask) -> FlowableInvocation:
    values = task.variable_values()
    envelope = _as_dict(values.get("request"), "request")
    merged = {**envelope, **values}
    graph_id = merged.get("graph_id")
    if not graph_id:
        raise validation_error("Flowable task is missing graph_id")
    execution_id = merged.get("execution_id")
    metadata = _as_dict(merged.get("metadata"), "metadata")
    if merged.get("memory_scope") is not None and "memory_scope" not in metadata:
        metadata["memory_scope"] = str(merged["memory_scope"])
    metadata.update(
        {
            "flowable_task_id": task.id,
            "external_task_id": task.id,
            "flowable_process_instance_id": task.process_instance_id,
            "flowable_execution_id": task.execution_id,
            "flowable_topic": task.topic_name,
        }
    )
    resume_mode_raw = str(merged.get("resume_mode") or "flowable")
    try:
        resume_mode = ResumeMode(resume_mode_raw)
    except ValueError as exc:
        raise validation_error("Flowable resume_mode must be 'flowable' or 'event'") from exc
    resume_event = merged.get("resume_event") or merged.get("event")
    if isinstance(resume_event, str):
        resume_event = _as_dict(resume_event, "resume_event")
    elif resume_event is not None and not isinstance(resume_event, dict):
        raise validation_error("Flowable resume_event must be an object")
    resume_decision = merged.get("resume_decision")
    if resume_event is None and resume_decision is not None:
        resume_event = {
            "type": str(merged.get("resume_event_type") or "human.decision"),
            "payload": {"decision": str(resume_decision)},
        }
    is_resume = bool(
        merged.get("flowable_resume")
        or merged.get("is_resume")
        or merged.get("resume")
        or resume_event is not None
        or (
            str(merged.get("resume_mode") or "") == ResumeMode.FLOWABLE.value
            and merged.get("resume_input") is not None
        )
    )
    resume_input = merged.get("resume_input")
    if resume_event is None and resume_input is not None:
        resume_event = _as_dict(resume_input, "resume_input")
    if resume_event is not None:
        is_resume = True
    return FlowableInvocation(
        graph_id=str(graph_id),
        execution_id=str(execution_id) if execution_id else None,
        input=_as_dict(merged.get("input"), "input"),
        artifacts=_as_artifacts(merged.get("artifacts")),
        metadata={key: value for key, value in metadata.items() if value is not None},
        is_resume=is_resume,
        resume_mode=resume_mode,
        resume_event=resume_event,
        raw=merged,
    )
