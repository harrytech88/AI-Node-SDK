# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Flowable External Worker REST client (version-adaptable thin adapter)."""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field

from dw_sdk.config.schemas import FlowableSettings
from dw_sdk.errors.base import normalize_exception, tool_error
from dw_sdk.observability.telemetry import Telemetry


class FlowableVariable(BaseModel):
    type: str = "string"
    value: Any = None
    value_info: dict[str, Any] | None = Field(default=None, alias="valueInfo")


class FlowableTask(BaseModel):
    id: str
    topic_name: str | None = Field(default=None, alias="topicName")
    worker_id: str | None = Field(default=None, alias="workerId")
    process_instance_id: str | None = Field(default=None, alias="processInstanceId")
    execution_id: str | None = Field(default=None, alias="executionId")
    process_definition_id: str | None = Field(default=None, alias="processDefinitionId")
    retries: int | None = None
    variables: dict[str, Any] = Field(default_factory=dict)

    def variable_values(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for name, raw in self.variables.items():
            if isinstance(raw, dict) and "value" in raw and "type" in raw:
                values[name] = raw["value"]
            else:
                values[name] = raw
        return values


class FlowableTaskHandler(Protocol):
    async def __call__(self, task: FlowableTask) -> Any: ...


class FlowableClient:
    def __init__(
        self,
        settings: FlowableSettings,
        *,
        telemetry: Telemetry | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._telemetry = telemetry or Telemetry(enabled=False)
        self._protocol = settings.protocol
        base = settings.base_url.rstrip("/")
        if self._protocol == "external_job":
            if base.endswith("/service"):
                base = base[: -len("/service")] + "/external-job-api"
            else:
                base = f"{base}/external-job-api"
        else:
            base = f"{base}/external-task"
        self._client = httpx.AsyncClient(
            base_url=base,
            auth=httpx.BasicAuth(settings.username, settings.password.get_secret_value()),
            timeout=settings.request_timeout_seconds,
            transport=transport,
        )

    @property
    def supports_lock_renewal(self) -> bool:
        return self._protocol == "external_task"

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._client.request(method, path, **kwargs)
            response.raise_for_status()
            return response
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            normalized = normalize_exception(exc, operation=f"flowable.{method} {path}")
            if isinstance(normalized, Exception) and normalized.retryable:
                raise normalized from exc
            raise normalized from exc

    async def fetch_and_lock(
        self,
        *,
        topics: list[dict[str, Any]] | None = None,
        max_tasks: int | None = None,
        lock_seconds: int | None = None,
    ) -> list[FlowableTask]:
        lock = lock_seconds or self._settings.lock_seconds
        if self._protocol == "external_job":
            response = await self._request(
                "POST",
                "/acquire/jobs",
                json={
                    "topic": self._settings.topic,
                    "lockDuration": f"PT{int(lock)}S",
                    "numberOfTasks": max_tasks or self._settings.max_tasks,
                    "workerId": self._settings.worker_id,
                },
            )
            tasks: list[FlowableTask] = []
            for item in response.json() or []:
                variables = {
                    variable.get("name"): {
                        "type": variable.get("type", "string"),
                        "value": variable.get("value"),
                    }
                    for variable in item.get("variables", [])
                    if variable.get("name")
                }
                tasks.append(
                    FlowableTask(
                        id=item["id"],
                        topicName=self._settings.topic,
                        workerId=item.get("lockOwner") or self._settings.worker_id,
                        processInstanceId=item.get("processInstanceId"),
                        executionId=item.get("executionId"),
                        processDefinitionId=item.get("processDefinitionId"),
                        retries=item.get("retries"),
                        variables=variables,
                    )
                )
            return tasks
        topic_list = topics or [
            {
                "topicName": self._settings.topic,
                "lockDuration": lock * 1000,
            }
        ]
        response = await self._request(
            "POST",
            "/fetchAndLock",
            json={
                "workerId": self._settings.worker_id,
                "maxTasks": max_tasks or self._settings.max_tasks,
                "usePriority": True,
                "topics": topic_list,
            },
        )
        return [FlowableTask.model_validate(item) for item in response.json() or []]

    def _variables(self, values: dict[str, Any]) -> dict[str, Any] | list[dict[str, Any]]:
        converted: dict[str, Any] = {}
        for name, value in values.items():
            if value is None:
                continue
            if isinstance(value, bool):
                converted[name] = {"type": "boolean", "value": value}
            elif isinstance(value, int):
                converted[name] = {"type": "long", "value": value}
            elif isinstance(value, float):
                converted[name] = {"type": "double", "value": value}
            elif isinstance(value, (dict, list)):
                converted[name] = {"type": "json", "value": value}
            else:
                converted[name] = {"type": "string", "value": str(value)}
        if self._protocol == "external_job":
            return [{"name": name, **variable} for name, variable in converted.items()]
        return converted

    async def complete(self, task_id: str, variables: dict[str, Any]) -> None:
        path = f"/acquire/jobs/{task_id}/complete" if self._protocol == "external_job" else f"/{task_id}/complete"
        await self._request(
            "POST",
            path,
            json={"workerId": self._settings.worker_id, "variables": self._variables(variables)},
        )

    async def bpmn_error(
        self,
        task_id: str,
        *,
        error_code: str,
        error_message: str,
        variables: dict[str, Any] | None = None,
    ) -> None:
        if self._protocol == "external_job":
            await self._request(
                "POST",
                f"/acquire/jobs/{task_id}/bpmnError",
                json={
                    "workerId": self._settings.worker_id,
                    "errorCode": error_code,
                    "variables": self._variables(variables or {}),
                },
            )
            return
        await self._request(
            "POST",
            f"/{task_id}/bpmnError",
            json={
                "workerId": self._settings.worker_id,
                "errorCode": error_code,
                "errorMessage": error_message,
                "variables": self._variables(variables or {}),
            },
        )

    async def failure(
        self,
        task_id: str,
        *,
        error_message: str,
        error_details: str | None = None,
        retries: int = 0,
        retry_timeout_ms: int = 0,
        variables: dict[str, Any] | None = None,
    ) -> None:
        if self._protocol == "external_job":
            payload: dict[str, Any] = {
                "workerId": self._settings.worker_id,
                "errorMessage": error_message,
                "errorDetails": error_details,
                "retries": retries,
            }
            if retry_timeout_ms:
                payload["retryTimeout"] = f"PT{max(1, retry_timeout_ms // 1000)}S"
            await self._request(
                "POST", f"/acquire/jobs/{task_id}/fail", json=payload
            )
            return
        await self._request(
            "POST",
            f"/{task_id}/failure",
            json={
                "workerId": self._settings.worker_id,
                "errorMessage": error_message,
                "errorDetails": error_details,
                "retries": retries,
                "retryTimeout": retry_timeout_ms,
                "variables": self._variables(variables or {}),
            },
        )

    async def extend_lock(self, task_id: str, *, new_duration_seconds: int | None = None) -> None:
        if self._protocol == "external_job":
            # Flowable 7.1's external job API has no lock-extension endpoint.
            return
        await self._request(
            "POST",
            f"/{task_id}/extendLock",
            json={
                "workerId": self._settings.worker_id,
                "newDuration": (new_duration_seconds or self._settings.lock_seconds) * 1000,
            },
        )

    async def unlock(self, task_id: str) -> None:
        if self._protocol == "external_job":
            await self._request(
                "POST",
                f"/unacquire/jobs/{task_id}",
                json={"workerId": self._settings.worker_id},
            )
            return
        await self._request(
            "POST",
            f"/{task_id}/unlock",
            json={"workerId": self._settings.worker_id},
        )

    async def close(self) -> None:
        await self._client.aclose()


def flowable_variable_error(message: str, **details: Any):
    return tool_error(message, retryable=False, **details)
