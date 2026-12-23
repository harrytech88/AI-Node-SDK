# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

import pytest
from dw_sdk.config.schemas import ConfigError, ConfigLoader, CoreSettings


def test_llm_and_mcp_default_to_disabled_and_unconfigured():
    settings = CoreSettings()
    assert settings.llm.enabled is False
    assert settings.llm.base_url == ""
    assert settings.llm.model == ""
    assert settings.mcp.enabled is False
    assert settings.mcp.base_url == ""


def test_config_precedence(tmp_path):
    config = tmp_path / "dw.yaml"
    config.write_text(
        "environment: file\nllm:\n  model: file-model\n  temperature: 0.5\n", encoding="utf-8"
    )
    loader = ConfigLoader(
        [config],
        env={"DW_LLM__MODEL": "env-model", "DW_ENVIRONMENT": "env"},
        overrides={"llm": {"model": "override-model"}},
    )
    settings = loader.load(CoreSettings)
    assert settings.environment == "env"
    assert settings.llm.model == "override-model"
    assert settings.llm.temperature == 0.5


def test_env_reference_and_missing(tmp_path):
    config = tmp_path / "dw.yaml"
    config.write_text("llm:\n  api_key: ${LLM_KEY}\n", encoding="utf-8")
    settings = ConfigLoader([config], env={"LLM_KEY": "secret", "DW_": ""}).load(CoreSettings)
    assert settings.llm.api_key is not None
    assert settings.llm.api_key.get_secret_value() == "secret"
    assert '"api_key":"secret"' not in settings.model_dump_json()

    with pytest.raises(ConfigError):
        ConfigLoader([config], env={}).load(CoreSettings)


def test_dw_prefixed_env_reference_is_not_a_config_override(tmp_path):
    config = tmp_path / "dw.yaml"
    config.write_text(
        "database:\n  dsn: ${DW_DATABASE_DSN}\n", encoding="utf-8"
    )
    settings = ConfigLoader(
        [config],
        env={"DW_DATABASE_DSN": "postgresql://example/db"},
    ).load(CoreSettings)
    assert settings.database.dsn_value == "postgresql://example/db"


def test_invalid_section_rejected(tmp_path):
    config = tmp_path / "dw.yaml"
    config.write_text("runtime:\n  global_concurrency: 0\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        ConfigLoader([config], env={}).load(CoreSettings)


def test_per_graph_concurrency_validated(tmp_path):
    config = tmp_path / "dw.yaml"
    config.write_text(
        "runtime:\n  per_graph_concurrency:\n    doc: 0\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError):
        ConfigLoader([config], env={}).load(CoreSettings)


def test_env_values_parsed_as_yaml():
    settings = ConfigLoader(
        env={
            "DW_RUNTIME__GLOBAL_CONCURRENCY": "3",
            "DW_TELEMETRY__ENABLED": "true",
            "DW_MCP__ALLOWED_TOOLS": '["a.b", "c.d"]',
        }
    ).load(CoreSettings)
    assert settings.runtime.global_concurrency == 3
    assert settings.telemetry.enabled is True
    assert settings.mcp.allowed_tools == ["a.b", "c.d"]


def test_control_env_vars_are_not_parsed_as_config():
    # CI exports this for Postgres tests; it must not become a settings key.
    settings = ConfigLoader(env={"DW_TEST_POSTGRES_DSN": "postgresql://example"}).load(
        CoreSettings
    )
    assert settings.environment == "local"


def test_database_pool_settings_are_validated():
    with pytest.raises(ConfigError):
        ConfigLoader(
            env={"DW_DATABASE__POOL_MIN_SIZE": "10", "DW_DATABASE__POOL_MAX_SIZE": "2"}
        ).load(CoreSettings)
    settings = ConfigLoader(
        env={"DW_DATABASE__POOL_MIN_SIZE": "2", "DW_DATABASE__POOL_MAX_SIZE": "8"}
    ).load(CoreSettings)
    assert settings.database.pool_min_size == 2
    assert settings.database.pool_max_size == 8


def test_database_schema_name_is_validated():
    settings = ConfigLoader(env={"DW_DATABASE__SCHEMA_NAME": "dw_test"}).load(CoreSettings)
    assert settings.database.schema_name == "dw_test"
    with pytest.raises(ConfigError):
        ConfigLoader(env={"DW_DATABASE__SCHEMA_NAME": "bad-name;"}).load(CoreSettings)


def test_cross_field_backoff_validation():
    with pytest.raises(ConfigError):
        ConfigLoader(
            env={
                "DW_RUNTIME__EVENT_RETRY_BACKOFF_SECONDS": "10",
                "DW_RUNTIME__EVENT_RETRY_BACKOFF_MAX_SECONDS": "5",
            }
        ).load(CoreSettings)


def test_cross_field_checkpoint_dsn_validation():
    with pytest.raises(ConfigError):
        ConfigLoader(env={"DW_CHECKPOINT__BACKEND": "postgres"}).load(CoreSettings)
    settings = ConfigLoader(
        env={
            "DW_CHECKPOINT__BACKEND": "postgres",
            "DW_DATABASE__DSN": "postgresql://example/db",
        }
    ).load(CoreSettings)
    assert settings.checkpoint.backend == "postgres"


def test_cross_field_artifact_prefix_validation():
    with pytest.raises(ConfigError):
        ConfigLoader(
            env={"DW_ARTIFACTS__ALLOWED_URI_PREFIXES": '["https://example"]'}
        ).load(CoreSettings)
    settings = ConfigLoader(
        env={"DW_ARTIFACTS__ALLOWED_URI_PREFIXES": '["file://inputs"]'}
    ).load(CoreSettings)
    assert settings.artifacts.allowed_uri_prefixes == ["file://inputs"]


def test_memory_defaults_and_postgres_dsn_validation():
    settings = CoreSettings()
    assert settings.memory.enabled is False
    assert settings.memory.backend == "memory"
    with pytest.raises(ConfigError):
        ConfigLoader(
            env={
                "DW_MEMORY__ENABLED": "true",
                "DW_MEMORY__BACKEND": "postgres",
            }
        ).load(CoreSettings)
    configured = ConfigLoader(
        env={
            "DW_MEMORY__ENABLED": "true",
            "DW_MEMORY__BACKEND": "postgres",
            "DW_DATABASE__DSN": "postgresql://example/db",
        }
    ).load(CoreSettings)
    assert configured.memory.backend == "postgres"


def test_async_webhook_requires_allowlist():
    with pytest.raises(ConfigError):
        ConfigLoader(env={"DW_RUNTIME__ASYNC_WEBHOOK_ENABLED": "true"}).load(
            CoreSettings
        )
    with pytest.raises(ConfigError):
        ConfigLoader(
            env={
                "DW_RUNTIME__ASYNC_WEBHOOK_ENABLED": "true",
                "DW_RUNTIME__ASYNC_WEBHOOK_ALLOWLIST": '["ftp://hooks"]',
            }
        ).load(CoreSettings)
    settings = ConfigLoader(
        env={
            "DW_RUNTIME__ASYNC_WEBHOOK_ENABLED": "true",
            "DW_RUNTIME__ASYNC_WEBHOOK_ALLOWLIST": '["https://hooks.example.test/"]',
        }
    ).load(CoreSettings)
    assert settings.runtime.async_webhook_allowlist == ["https://hooks.example.test/"]
