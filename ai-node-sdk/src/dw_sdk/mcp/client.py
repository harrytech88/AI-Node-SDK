"""Thin, permission-respecting client for Platform-authorized MCP tools."""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field

from dw_sdk.config.schemas import MCPSettings
from dw_sdk.errors.base import (
    ErrorCategory,
    TechnicalError,
    normalize_exception,
    tool_error,
)
from dw_sdk.observability.telemetry import Telemetry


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

    The client never discovers tools, grants permissions, or exposes server
    credentials to Nodes.
    """

    def __init__(
        self,
        settings: MCPSettings,
        *,
        telemetry: Telemetry | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._allowed = set(settings.allowed_tools)
        self._telemetry = telemetry or Telemetry(enabled=False)
        headers = {"accept": "application/json"}
        if settings.token:
            headers["authorization"] = f"Bearer {settings.token.get_secret_value()}"
        self._client = httpx.AsyncClient(
            base_url=settings.base_url.rstrip("/"),
            headers=headers,
            timeout=settings.timeout_seconds,
            transport=transport,
        )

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
        deadline = min(self._settings.timeout_seconds, timeout) if timeout else self._settings.timeout_seconds
        attempt = 0
        with self._telemetry.span("mcp.tool.invoke", {"tool.name": tool}):
            while True:
                try:
                    response = await self._client.post(
                        f"/v1/tools/{tool}/invoke",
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
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    error = normalize_exception(exc, operation=f"mcp.{tool}")
                    attempt += 1
                    if not error.retryable or attempt > self._settings.max_retries:
                        self._telemetry.increment(
                            "mcp.tool.errors", attributes={"tool.name": tool, "error.code": error.code}
                        )
                        raise error from exc
                    await asyncio.sleep(min(2.0, 0.25 * (2 ** (attempt - 1))))

    async def close(self) -> None:
        await self._client.aclose()
