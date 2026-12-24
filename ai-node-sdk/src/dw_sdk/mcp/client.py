# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""MCP tool client: platform HTTP contract and streamable HTTP JSON-RPC."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field

from dw_sdk.config.schemas import MCPServerSettings
from dw_sdk.errors.base import (
    ErrorCategory,
    TechnicalError,
    normalize_exception,
    tool_error,
)
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.tools import ToolSpec


class ToolResult(BaseModel):
    content: Any = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class DisabledToolInvoker:
    """Fails explicitly when MCP access is disabled by configuration."""

    async def invoke(
        self,
        tool: str,
        arguments: dict[str, Any],
        *,
        idempotency_key: str | None = None,
        timeout: float | None = None,
    ) -> ToolResult:
        raise TechnicalError(
            ErrorCategory.TOOL,
            "MCP tool access is disabled for this deployment.",
            details={"tool": tool, "reason": "mcp_disabled"},
            retryable=False,
            code="TOOL_DISABLED",
        )


class ToolInvoker(Protocol):
    async def invoke(
        self,
        tool: str,
        arguments: dict[str, Any],
        *,
        idempotency_key: str | None = None,
        timeout: float | None = None,
    ) -> ToolResult: ...


class MCPToolClient:
    """Calls only tools explicitly declared by the package and allowed by policy.

    ``platform_http`` uses the internal platform contract
    ``POST /v1/tools/{tool}/invoke``. ``mcp_streamable_http`` speaks JSON-RPC
    (MCP Streamable HTTP) with initialize/session handling, JSON and SSE
    responses, and ``tools/call`` only for declared tools.
    """

    def __init__(
        self,
        settings: MCPServerSettings,
        *,
        telemetry: Telemetry | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._allowed = set(settings.allowed_tools)
        self._telemetry = telemetry or Telemetry(enabled=False)
        self._base_url = settings.base_url.rstrip("/")
        headers = {"accept": "application/json"}
        if settings.token:
            headers["authorization"] = f"Bearer {settings.token.get_secret_value()}"
        self._client = httpx.AsyncClient(
            headers=headers,
            timeout=settings.timeout_seconds,
            transport=transport,
        )
        self._mcp_session_id: str | None = None
        self._mcp_initialized = False
        self._mcp_lock = asyncio.Lock()
        self._rpc_id = 0

    @property
    def allowed_tools(self) -> frozenset[str]:
        return frozenset(self._allowed)

    async def invoke(
        self,
        tool: str,
        arguments: dict[str, Any],
        *,
        idempotency_key: str | None = None,
        timeout: float | None = None,
    ) -> ToolResult:
        if tool not in self._allowed:
            raise TechnicalError(
                ErrorCategory.TOOL,
                "Tool is not declared or authorized for this package.",
                details={"tool": tool},
                retryable=False,
                code="TOOL_UNAUTHORIZED",
            )
        deadline = (
            min(self._settings.timeout_seconds, timeout)
            if timeout
            else self._settings.timeout_seconds
        )
        attempt = 0
        with self._telemetry.span("mcp.tool.invoke", {"tool.name": tool}):
            while True:
                try:
                    if self._settings.transport == "mcp_streamable_http":
                        return await self._invoke_mcp(
                            tool, arguments, idempotency_key, deadline
                        )
                    return await self._invoke_platform_http(
                        tool, arguments, idempotency_key, deadline
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    error = normalize_exception(exc, operation=f"mcp.{tool}")
                    attempt += 1
                    if not error.retryable or attempt > self._settings.max_retries:
                        self._telemetry.increment(
                            "mcp.tool.errors",
                            attributes={"tool.name": tool, "error.code": error.code},
                        )
                        raise error from exc
                    await asyncio.sleep(min(2.0, 0.25 * (2 ** (attempt - 1))))

    async def _invoke_platform_http(
        self,
        tool: str,
        arguments: dict[str, Any],
        idempotency_key: str | None,
        deadline: float,
    ) -> ToolResult:
        response = await self._client.post(
            f"{self._base_url}/v1/tools/{tool}/invoke",
            json={"arguments": arguments, "idempotency_key": idempotency_key},
            timeout=deadline,
        )
        if response.status_code == 404:
            raise tool_error("Tool was not found on the platform.", tool=tool)
        if response.status_code in {401, 403}:
            raise TechnicalError(
                ErrorCategory.TOOL,
                "Tool access was denied by the platform.",
                details={"tool": tool, "status_code": response.status_code},
                retryable=False,
                code="TOOL_UNAUTHORIZED",
            )
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict) and "content" in data:
            return ToolResult(
                content=data.get("content"),
                metadata=dict(data.get("metadata") or {}),
            )
        return ToolResult(content=data)

    def _mcp_headers(self) -> dict[str, str]:
        headers = {
            "accept": "application/json, text/event-stream",
            "content-type": "application/json",
        }
        if self._settings.token:
            headers["authorization"] = (
                f"Bearer {self._settings.token.get_secret_value()}"
            )
        if self._mcp_session_id:
            headers["mcp-session-id"] = self._mcp_session_id
        return headers

    async def _ensure_mcp_initialized(self, deadline: float) -> None:
        if self._mcp_initialized:
            return
        async with self._mcp_lock:
            if self._mcp_initialized:
                return
            await self._rpc(
                "initialize",
                {
                    "protocolVersion": self._settings.protocol_version,
                    "capabilities": {},
                    "clientInfo": {"name": "dw-ai-node-sdk", "version": "2.0.0"},
                },
                deadline,
            )
            await self._rpc("notifications/initialized", {}, deadline, notify=True)
            self._mcp_initialized = True

    async def _invoke_mcp(
        self,
        tool: str,
        arguments: dict[str, Any],
        idempotency_key: str | None,
        deadline: float,
    ) -> ToolResult:
        await self._ensure_mcp_initialized(deadline)
        result = await self._rpc(
            "tools/call",
            {
                "name": tool,
                "arguments": arguments,
                "_meta": {"idempotency_key": idempotency_key},
            },
            deadline,
        )
        if result.get("isError"):
            raise tool_error("MCP tool returned an error result.", tool=tool)
        return self._mcp_result(result)

    async def _rpc(
        self,
        method: str,
        params: dict[str, Any],
        deadline: float,
        *,
        notify: bool = False,
    ) -> dict[str, Any]:
        request_id: int | None = None
        if not notify:
            self._rpc_id += 1
            request_id = self._rpc_id
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
        }
        if request_id is not None:
            payload["id"] = request_id
        response = await self._client.post(
            self._base_url,
            json=payload,
            headers=self._mcp_headers(),
            timeout=deadline,
        )
        session_id = response.headers.get("mcp-session-id")
        if session_id:
            self._mcp_session_id = session_id
        if notify:
            if response.status_code >= 400:
                response.raise_for_status()
            return {}
        response.raise_for_status()
        message = self._parse_rpc_response(response, request_id)
        error = message.get("error")
        if error:
            raise tool_error(
                "MCP JSON-RPC request failed.",
                mcp_code=error.get("code") if isinstance(error, dict) else None,
            )
        result = message.get("result")
        return result if isinstance(result, dict) else {"value": result}

    @staticmethod
    def _parse_rpc_response(
        response: httpx.Response, request_id: int | None
    ) -> dict[str, Any]:
        content_type = response.headers.get("content-type", "")
        if "text/event-stream" in content_type:
            for line in response.text.splitlines():
                if not line.startswith("data:"):
                    continue
                raw = line[len("data:") :].strip()
                if not raw:
                    continue
                try:
                    message = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if isinstance(message, dict) and message.get("id") == request_id:
                    return message
            raise tool_error("MCP stream ended without a matching response.")
        data = response.json()
        if not isinstance(data, dict):
            raise tool_error("MCP returned an invalid JSON-RPC response.")
        return data

    @staticmethod
    def _mcp_result(result: dict[str, Any]) -> ToolResult:
        if "structuredContent" in result:
            content = result["structuredContent"]
        else:
            parts = result.get("content") or []
            texts = [
                item.get("text", "")
                for item in parts
                if isinstance(item, dict) and item.get("type") == "text"
            ]
            if len(texts) == 1:
                try:
                    content = json.loads(texts[0])
                except json.JSONDecodeError:
                    content = texts[0]
            elif texts:
                content = texts
            else:
                content = result.get("value")
        return ToolResult(
            content=content,
            metadata={
                "mcp": {
                    key: value
                    for key, value in result.items()
                    if key not in {"content", "structuredContent"}
                }
            },
        )

    async def list_tools(
        self,
        *,
        timeout: float | None = None,
        allowed_only: bool = True,
    ) -> list[ToolSpec]:
        """Discover MCP tools through ``tools/list`` (Streamable HTTP transport).

        ``platform_http`` has no discovery contract; declare ToolSpecs locally
        for that transport. By default only tools in ``allowed_tools`` are
        returned. Pass ``allowed_only=False`` for configuration discovery.
        """

        if self._settings.transport != "mcp_streamable_http":
            raise TechnicalError(
                ErrorCategory.TOOL,
                "Tool discovery requires the mcp_streamable_http transport.",
                details={"transport": self._settings.transport},
                retryable=False,
                code="TOOL_LIST_UNSUPPORTED",
            )
        deadline = (
            min(self._settings.timeout_seconds, timeout)
            if timeout
            else self._settings.timeout_seconds
        )
        await self._ensure_mcp_initialized(deadline)
        specs: list[ToolSpec] = []
        cursor: str | None = None
        while True:
            params: dict[str, Any] = {} if cursor is None else {"cursor": cursor}
            result = await self._rpc("tools/list", params, deadline)
            raw_tools = result.get("tools") or []
            if not isinstance(raw_tools, list):
                raise tool_error("MCP tools/list returned an invalid tools payload.")
            for item in raw_tools:
                if not isinstance(item, Mapping) or not item.get("name"):
                    raise tool_error("MCP tools/list returned an invalid tool entry.")
                schema = item.get("inputSchema") or {"type": "object", "properties": {}}
                if not isinstance(schema, Mapping):
                    raise tool_error(
                        "MCP tool inputSchema must be a JSON object.",
                        tool=str(item["name"]),
                    )
                schema_dict = dict(schema)
                schema_dict.setdefault("type", "object")
                specs.append(
                    ToolSpec(
                        name=str(item["name"]),
                        description=str(item.get("description") or ""),
                        input_schema=schema_dict,
                        metadata={"mcp": {"title": item.get("title")}},
                    )
                )
            next_cursor = result.get("nextCursor")
            if not next_cursor:
                break
            cursor = str(next_cursor)
        if allowed_only:
            specs = [spec for spec in specs if spec.name in self._allowed]
        return specs

    async def close(self) -> None:
        await self._client.aclose()
