# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Route MCP tool calls across multiple configured servers."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import httpx

from dw_sdk.config.schemas import MCPServerSettings, MCPSettings
from dw_sdk.errors.base import ErrorCategory, TechnicalError, tool_error
from dw_sdk.mcp.client import MCPToolClient, ToolInvoker, ToolResult
from dw_sdk.observability.telemetry import Telemetry
from dw_sdk.tools import ToolSpec


class MCPToolRouter:
    """ToolInvoker that routes each allowed tool name to one MCP server.

    Routing is derived from each server's ``allowed_tools`` allowlist. A tool
    may belong to only one server; duplicates are rejected at construction.
    """

    def __init__(
        self,
        servers: Mapping[str, MCPServerSettings | MCPToolClient],
        *,
        telemetry: Telemetry | None = None,
        transports: Mapping[str, httpx.AsyncBaseTransport] | None = None,
    ) -> None:
        if not servers:
            raise ValueError("MCPToolRouter requires at least one server")
        self._servers: dict[str, MCPToolClient] = {}
        self._routes: dict[str, str] = {}
        self._telemetry = telemetry or Telemetry(enabled=False)
        for name, server in servers.items():
            client = (
                server
                if isinstance(server, MCPToolClient)
                else MCPToolClient(
                    server,
                    telemetry=self._telemetry,
                    transport=(transports or {}).get(name),
                )
            )
            self._servers[name] = client
            for tool in sorted(client.allowed_tools):
                existing = self._routes.get(tool)
                if existing is not None:
                    raise ValueError(
                        f"tool {tool!r} is routed to multiple MCP servers: "
                        f"{existing}, {name}"
                    )
                self._routes[tool] = name

    @property
    def routes(self) -> dict[str, str]:
        return dict(self._routes)

    @property
    def server_names(self) -> list[str]:
        return sorted(self._servers)

    def server_for(self, tool: str) -> str | None:
        return self._routes.get(tool)

    async def invoke(
        self,
        tool: str,
        arguments: dict[str, Any],
        *,
        idempotency_key: str | None = None,
        timeout: float | None = None,
    ) -> ToolResult:
        server = self._routes.get(tool)
        if server is None:
            raise TechnicalError(
                ErrorCategory.TOOL,
                "Tool is not declared or authorized for this package.",
                details={"tool": tool},
                retryable=False,
                code="TOOL_UNAUTHORIZED",
            )
        return await self._servers[server].invoke(
            tool,
            arguments,
            idempotency_key=idempotency_key,
            timeout=timeout,
        )

    async def list_tools(
        self,
        *,
        timeout: float | None = None,
        allowed_only: bool = True,
    ) -> list[ToolSpec]:
        discovered: list[ToolSpec] = []
        owners: dict[str, str] = {}
        for name in sorted(self._servers):
            specs = await self._servers[name].list_tools(
                timeout=timeout, allowed_only=allowed_only
            )
            for spec in specs:
                owner = owners.get(spec.name)
                if owner is not None:
                    raise tool_error(
                        "MCP tool name is exposed by multiple servers.",
                        tool=spec.name,
                        servers=[owner, name],
                    )
                owners[spec.name] = name
                metadata = {**dict(spec.metadata), "mcp_server": name}
                discovered.append(replace(spec, metadata=metadata))
        return discovered

    async def close(self) -> None:
        await asyncio.gather(
            *(client.close() for client in self._servers.values()),
            return_exceptions=True,
        )


def create_mcp_tool_invoker(
    settings: MCPSettings,
    *,
    telemetry: Telemetry | None = None,
) -> ToolInvoker:
    """Create a single-server client or a multi-server router from settings."""

    if settings.servers:
        return MCPToolRouter(settings.servers, telemetry=telemetry)
    return MCPToolClient(settings, telemetry=telemetry)
