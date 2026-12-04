# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Postgres checkpointer wiring tests (skipped unless DW_TEST_POSTGRES_DSN is set)."""

from __future__ import annotations

import os

import pytest
from dw_sdk.config.schemas import CheckpointSettings
from pydantic import SecretStr

DSN = os.environ.get("DW_TEST_POSTGRES_DSN", "")
pytestmark = pytest.mark.skipif(not DSN, reason="DW_TEST_POSTGRES_DSN not configured")


async def test_postgres_checkpointer_uses_reconnecting_pool():
    from ai_node_service.persistence.checkpoint import create_checkpointer
    from psycopg_pool import AsyncConnectionPool

    settings = CheckpointSettings(backend="postgres", dsn=SecretStr(DSN), setup=False)
    async with create_checkpointer(settings) as saver:
        assert isinstance(saver.conn, AsyncConnectionPool)


def test_checkpoint_pool_settings_are_validated():
    from dw_sdk.config.schemas import ConfigError, ConfigLoader, CoreSettings

    with pytest.raises(ConfigError):
        ConfigLoader(
            env={
                "DW_CHECKPOINT__POOL_MIN_SIZE": "10",
                "DW_CHECKPOINT__POOL_MAX_SIZE": "2",
            }
        ).load(CoreSettings)
