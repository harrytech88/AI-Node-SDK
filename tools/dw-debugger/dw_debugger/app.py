# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Standalone DW debugger backend."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

STATIC_DIR = Path(__file__).parent / "static"


class Settings(BaseModel):
    ai_node_url: str = "http://localhost:8000"
    ai_api_token: str | None = None
    ai_debug_token: str | None = None
    flowable_url: str = "http://localhost:8080/flowable-rest/service"
    flowable_username: str = "rest-admin"
    flowable_password: str = "test"
    debugger_api_token: str | None = None
    timeout_seconds: float = 15.0

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            ai_node_url=os.environ.get("AI_NODE_URL", "http://localhost:8000"),
            ai_api_token=os.environ.get("AI_API_TOKEN") or None,
            ai_debug_token=os.environ.get("AI_DEBUG_TOKEN") or None,
            flowable_url=os.environ.get(
                "FLOWABLE_URL", "http://localhost:8080/flowable-rest/service"
            ),
            flowable_username=os.environ.get("FLOWABLE_USERNAME", "rest-admin"),
            flowable_password=os.environ.get("FLOWABLE_PASSWORD", "test"),
            debugger_api_token=os.environ.get("DEBUGGER_API_TOKEN") or None,
            timeout_seconds=float(os.environ.get("DEBUGGER_TIMEOUT_SECONDS", "15")),
        )


class AIClient:
    def __init__(
        self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        headers = {"accept": "application/json"}
        if settings.ai_api_token:
            headers["x-api-token"] = settings.ai_api_token
        if settings.ai_debug_token:
            headers["x-debug-token"] = settings.ai_debug_token
        self._client = httpx.AsyncClient(
            base_url=settings.ai_node_url.rstrip("/"),
            headers=headers,
            timeout=settings.timeout_seconds,
            transport=transport,
        )

    async def list_executions(self, limit: int = 20) -> list[dict[str, Any]]:
        response = await self._client.get("/v1/executions", params={"limit": limit})
        response.raise_for_status()
        return response.json().get("executions", [])

    async def get_execution(self, execution_id: str) -> dict[str, Any] | None:
        response = await self._client.get(f"/v1/executions/{execution_id}")
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    async def get_trace(self, execution_id: str) -> dict[str, Any]:
        response = await self._client.get(
            f"/v1/debug/executions/{execution_id}/trace", params={"limit": 2000}
        )
        response.raise_for_status()
        return response.json()

    async def get_state(self, execution_id: str) -> dict[str, Any]:
        response = await self._client.get(
            f"/v1/debug/executions/{execution_id}/state"
        )
        response.raise_for_status()
        return response.json()

    async def close(self) -> None:
        await self._client.aclose()


class FlowableClient:
    def __init__(
        self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=settings.flowable_url.rstrip("/"),
            auth=httpx.BasicAuth(settings.flowable_username, settings.flowable_password),
            timeout=settings.timeout_seconds,
            transport=transport,
            headers={"accept": "application/json"},
        )

    async def _get(
        self, path: str, *, params: dict[str, Any] | None = None
    ) -> Any | None:
        response = await self._client.get(path, params=params)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    async def find_process(
        self, *, process_instance_id: str | None = None, business_key: str | None = None
    ) -> dict[str, Any] | None:
        if process_instance_id:
            runtime = await self._get(f"/runtime/process-instances/{process_instance_id}")
            if runtime:
                return {"source": "runtime", "process": runtime}
            historic = await self._get(
                f"/history/historic-process-instances/{process_instance_id}"
            )
            if historic:
                return {"source": "history", "process": historic}
            return None
        if business_key:
            runtime = await self._get(
                "/runtime/process-instances",
                params={"businessKey": business_key, "size": 1},
            )
            if runtime and runtime.get("data"):
                return {"source": "runtime", "process": runtime["data"][0]}
            historic = await self._get(
                "/history/historic-process-instances",
                params={"businessKey": business_key, "size": 1},
            )
            if historic and historic.get("data"):
                return {"source": "history", "process": historic["data"][0]}
        return None

    async def process_trace(
        self, *, process_instance_id: str | None = None, business_key: str | None = None
    ) -> dict[str, Any]:
        found = await self.find_process(
            process_instance_id=process_instance_id, business_key=business_key
        )
        if found is None:
            return {"found": False, "process": None, "activities": [], "tasks": [], "variables": []}
        process = found["process"]
        pid = process.get("id")
        variables: Any = await self._get(f"/runtime/process-instances/{pid}/variables")
        if variables is None:
            history = await self._get(
                "/history/historic-variable-instances",
                params={"processInstanceId": pid, "size": 300},
            )
            variables = (history or {}).get("data", [])
        activities_response = await self._get(
            "/history/historic-activity-instances",
            params={
                "processInstanceId": pid,
                "size": 300,
                "sort": "startTime",
                "order": "asc",
            },
        )
        tasks = await self._get(
            "/runtime/tasks", params={"processInstanceId": pid, "size": 100}
        )
        if tasks is None or not tasks.get("data"):
            tasks = await self._get(
                "/history/historic-task-instances",
                params={"processInstanceId": pid, "size": 100, "sort": "startTime", "order": "asc"},
            )
        normalized_variables = []
        for item in variables or []:
            variable = item.get("variable", item)
            normalized_variables.append(
                {
                    "name": variable.get("name"),
                    "type": variable.get("type"),
                    "value": variable.get("value"),
                    "scope": variable.get("scope"),
                }
            )
        return {
            "found": True,
            "source": found["source"],
            "process": process,
            "activities": (activities_response or {}).get("data", []),
            "tasks": (tasks or {}).get("data", []),
            "variables": normalized_variables,
        }

    async def close(self) -> None:
        await self._client.aclose()


def create_app(
    *,
    settings: Settings | None = None,
    ai_transport: httpx.AsyncBaseTransport | None = None,
    flowable_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    ai = AIClient(settings, transport=ai_transport)
    flowable = FlowableClient(settings, transport=flowable_transport)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            yield
        finally:
            await ai.close()
            await flowable.close()

    app = FastAPI(
        title="DW Debugger",
        description="Trace AI Node graphs and Flowable processes side by side.",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.ai = ai
    app.state.flowable = flowable

    @app.middleware("http")
    async def _auth(request, call_next):
        expected = settings.debugger_api_token
        if not expected:
            return await call_next(request)
        path = request.url.path
        if path in {"/", "/healthz"} or path.startswith("/static"):
            return await call_next(request)
        supplied = request.headers.get("x-debugger-token") or request.query_params.get(
            "token"
        )
        if supplied != expected:
            return JSONResponse(
                status_code=401, content={"detail": "invalid_debugger_token"}
            )
        return await call_next(request)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/api/config")
    async def config():
        return {
            "ai_node_url": settings.ai_node_url,
            "flowable_url": settings.flowable_url,
            "debug_token_configured": bool(settings.ai_debug_token),
        }

    @app.get("/api/ai/executions")
    async def ai_executions(limit: int = Query(default=20, ge=1, le=100)):
        try:
            return {"executions": await ai.list_executions(limit)}
        except Exception as exc:
            return {"executions": [], "error": f"{type(exc).__name__}: {exc}"}

    @app.get("/api/ai/executions/{execution_id}")
    async def ai_execution(execution_id: str):
        try:
            record = await ai.get_execution(execution_id)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"ai_service_error: {exc}") from exc
        if record is None:
            raise HTTPException(status_code=404, detail="execution_not_found")
        return record

    @app.get("/api/debug/case")
    async def debug_case(
        execution_id: str | None = None,
        process_instance_id: str | None = None,
        business_key: str | None = None,
    ):
        if not any([execution_id, process_instance_id, business_key]):
            raise HTTPException(
                status_code=400,
                detail="provide execution_id, process_instance_id or business_key",
            )
        result: dict[str, Any] = {
            "ai": {},
            "flowable": {},
            "errors": [],
        }
        ai_execution_record: dict[str, Any] | None = None
        if execution_id:
            try:
                ai_execution_record = await ai.get_execution(execution_id)
                if ai_execution_record is not None:
                    result["ai"]["execution"] = ai_execution_record
                else:
                    result["errors"].append(f"ai_execution_not_found:{execution_id}")
            except Exception as exc:
                result["errors"].append(f"ai_execution:{type(exc).__name__}: {exc}")
        if execution_id:
            try:
                trace = await ai.get_trace(execution_id)
                for key in ("attempts", "events"):
                    result["ai"][key] = trace.get(key, [])
                if "execution" not in result["ai"] and trace.get("execution"):
                    result["ai"]["execution"] = trace["execution"]
            except Exception as exc:
                result["errors"].append(f"ai_trace:{type(exc).__name__}: {exc}")
        try:
            if execution_id:
                result["ai"]["state"] = await ai.get_state(execution_id)
        except Exception as exc:
            if execution_id:
                result["errors"].append(f"ai_state:{type(exc).__name__}: {exc}")

        metadata = (ai_execution_record or {}).get("metadata") or {}
        flowable_pid = process_instance_id or metadata.get("flowable_process_instance_id")
        flowable_business_key = business_key or execution_id
        if flowable_pid or flowable_business_key:
            try:
                result["flowable"] = await flowable.process_trace(
                    process_instance_id=flowable_pid,
                    business_key=None if flowable_pid else flowable_business_key,
                )
            except Exception as exc:
                result["errors"].append(
                    f"flowable:{type(exc).__name__}: {exc}"
                )

        return result

    @app.get("/api/flowable/process-instances")
    async def flowable_process_instances(
        business_key: str | None = None,
        process_definition_key: str | None = None,
        limit: int = Query(default=20, ge=1, le=100),
    ):
        params: dict[str, Any] = {"size": limit}
        if business_key:
            params["businessKey"] = business_key
        if process_definition_key:
            params["processDefinitionKey"] = process_definition_key
        try:
            runtime = await flowable._get("/runtime/process-instances", params=params)
            if runtime and runtime.get("data"):
                return {"source": "runtime", "processes": runtime["data"]}
            historic = await flowable._get(
                "/history/historic-process-instances", params=params
            )
            return {"source": "history", "processes": (historic or {}).get("data", [])}
        except Exception as exc:
            return {"processes": [], "error": f"{type(exc).__name__}: {exc}"}

    @app.get("/")
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()

__all__ = ["AIClient", "FlowableClient", "Settings", "app", "create_app"]
