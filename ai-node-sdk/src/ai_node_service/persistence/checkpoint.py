# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""LangGraph checkpoint backend selection.

The checkpointer owns Graph state. The execution ledger never duplicates it.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast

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
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool

        # Use a pool rather than a single connection so a PostgreSQL restart or
        # transient network failure is healed by psycopg_pool's connection check
        # instead of permanently breaking LangGraph checkpoint operations.
        pool = AsyncConnectionPool(
            conninfo=dsn,
            min_size=settings.pool_min_size,
            max_size=settings.pool_max_size,
            open=False,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
            },
            check=AsyncConnectionPool.check_connection,
        )
        await pool.open(wait=True, timeout=30.0)
        saver = AsyncPostgresSaver(conn=cast(Any, pool))
        try:
            if settings.setup:
                # Multiple replicas may run setup concurrently. LangGraph's
                # migration table is not safe for concurrent migrations, so
                # serialize setup with a PostgreSQL advisory lock.
                import psycopg

                # Use try-lock + bounded polling instead of a blocking advisory
                # lock. PostgreSQL's blocking lock can create a deadlock with
                # LangGraph's CREATE INDEX CONCURRENTLY while another setup
                # transaction holds a snapshot.
                lock_connection = None
                for _ in range(120):
                    candidate = await psycopg.AsyncConnection.connect(
                        dsn, autocommit=True
                    )
                    try:
                        acquired = await candidate.execute(
                            "SELECT pg_try_advisory_lock(%s)", (984322,)
                        )
                        row = await acquired.fetchone()
                        if row and row[0]:
                            lock_connection = candidate
                            break
                    finally:
                        if lock_connection is None:
                            await candidate.close()
                    await asyncio.sleep(0.5)
                if lock_connection is None:
                    raise checkpoint_error(
                        "Timed out waiting for LangGraph checkpoint setup lock"
                    )
                try:
                    await saver.setup()
                finally:
                    try:
                        await lock_connection.execute(
                            "SELECT pg_advisory_unlock(%s)", (984322,)
                        )
                    finally:
                        await lock_connection.close()
            yield saver
        finally:
            await pool.close()
        return
    raise checkpoint_error("Unsupported checkpoint backend", backend=backend)
