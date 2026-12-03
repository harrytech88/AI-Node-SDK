"""LangGraph checkpoint backend selection.

The checkpointer owns Graph state. The execution ledger never duplicates it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from dw_sdk.config.schemas import CheckpointSettings
from dw_sdk.errors.base import checkpoint_error


@asynccontextmanager
async def create_checkpointer(
    settings: CheckpointSettings,
    *,
    database_dsn: str = "",
) -> AsyncIterator[Any]:
    backend = (settings.backend or "memory").lower()
    if backend == "memory":
        from langgraph.checkpoint.memory import InMemorySaver

        yield InMemorySaver()
        return
    if backend == "postgres":
        dsn = settings.dsn.get_secret_value() or database_dsn
        if not dsn:
            raise checkpoint_error("PostgreSQL checkpoint DSN is required")
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        manager = AsyncPostgresSaver.from_conn_string(dsn)
        saver = await manager.__aenter__()
        try:
            if settings.setup:
                await saver.setup()
            yield saver
        finally:
            await manager.__aexit__(None, None, None)
        return
    raise checkpoint_error("Unsupported checkpoint backend", backend=backend)
