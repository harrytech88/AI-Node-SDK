# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Unified configuration: module-owned Pydantic schemas and one loader.

Precedence (lowest to highest): defaults -> config files -> environment ->
runtime overrides. Secrets are injected with ``${ENV_VAR}`` references or env
variables and are never accepted as plaintext package defaults.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, TypeVar

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

T = TypeVar("T", bound=BaseModel)

_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class ConfigError(ValueError):
    """Invalid or incomplete configuration."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class PackageIdentity(_Model):
    id: str = "dw-package"
    version: str = "0.0.0"
    description: str | None = None


class RuntimeSettings(_Model):
    global_concurrency: int = Field(default=16, ge=1, le=1024)
    per_graph_concurrency: dict[str, int] = Field(default_factory=dict)
    attempt_deadline_seconds: float = Field(default=300.0, gt=0)
    lease_seconds: float = Field(default=120.0, gt=0)
    heartbeat_seconds: float = Field(default=30.0, gt=0)
    shutdown_grace_seconds: float = Field(default=30.0, ge=0)
    persist_final_output: bool = False
    recovery_interval_seconds: float = Field(default=2.0, gt=0)
    event_max_attempts: int = Field(default=5, ge=1)
    event_grace_seconds: float = Field(default=300.0, ge=0)
    event_retry_backoff_seconds: float = Field(default=2.0, ge=0)
    event_retry_backoff_max_seconds: float = Field(default=60.0, ge=0)
    cancel_poll_seconds: float = Field(default=1.0, gt=0)
    async_invocation_enabled: bool = True
    async_invocation_max_attempts: int = Field(default=5, ge=1)
    async_invocation_poll_seconds: float = Field(default=2.0, gt=0)
    async_invocation_lease_seconds: float = Field(default=120.0, gt=0)
    async_invocation_retry_backoff_seconds: float = Field(default=2.0, ge=0)
    async_invocation_retry_backoff_max_seconds: float = Field(default=60.0, ge=0)
    async_webhook_enabled: bool = False
    async_webhook_allowlist: list[str] = Field(default_factory=list)
    async_webhook_timeout_seconds: float = Field(default=10.0, gt=0)
    async_webhook_poll_seconds: float = Field(default=2.0, gt=0)
    output_replay_mode: Literal["none", "ledger"] = "none"
    retry_mode: Literal["fail_fast", "restart"] = "fail_fast"
    execution_retention_days: int = Field(default=30, ge=1)
    retention_cleanup_interval_seconds: float = Field(default=3600.0, gt=0)
    orphan_checkpoint_scan_limit: int = Field(default=100, ge=0, le=1000)
    orphan_checkpoint_cleanup_enabled: bool = False
    orphan_checkpoint_retention_seconds: float = Field(default=86400.0, ge=0)
    resource_overrides: dict[str, str] = Field(default_factory=dict)

    @field_validator("per_graph_concurrency")
    @classmethod
    def _positive_limits(cls, value: dict[str, int]) -> dict[str, int]:
        for graph_id, limit in value.items():
            if limit < 1:
                raise ValueError(f"concurrency limit for {graph_id!r} must be >= 1")
        return value


class LLMSettings(_Model):
    # Disabled and unconfigured by default: deployments must opt in explicitly.
    enabled: bool = False
    base_url: str = ""
    api_key: SecretStr | None = None
    model: str = ""
    temperature: float = Field(default=0.0, ge=0, le=2)
    max_tokens: int = Field(default=1024, ge=1)
    timeout_seconds: float = Field(default=60.0, gt=0)
    max_retries: int = Field(default=2, ge=0, le=5)
    organization: str | None = None
    structured_mode: Literal["json_object", "json_schema"] = "json_object"


class MCPServerSettings(_Model):
    transport: Literal["platform_http", "mcp_streamable_http"] = "platform_http"
    base_url: str = ""
    token: SecretStr | None = None
    allowed_tools: list[str] = Field(default_factory=list)
    timeout_seconds: float = Field(default=30.0, gt=0)
    max_retries: int = Field(default=1, ge=0, le=3)
    protocol_version: str = "2024-11-05"


class MCPSettings(MCPServerSettings):
    # Disabled and unconfigured by default: deployments must opt in explicitly.
    enabled: bool = False
    servers: dict[str, MCPServerSettings] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_servers(self) -> MCPSettings:
        if not self.servers:
            return self
        if self.base_url.strip() or self.allowed_tools or self.token is not None:
            raise ValueError(
                "mcp.servers cannot be combined with legacy "
                "mcp.base_url/mcp.allowed_tools/mcp.token"
            )
        routes: dict[str, str] = {}
        for name, server in self.servers.items():
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
                raise ValueError(
                    "MCP server names must use lowercase letters, digits, dash or underscore"
                )
            if not server.base_url.strip():
                raise ValueError(f"mcp.servers.{name}.base_url is required")
            for tool in server.allowed_tools:
                if tool in routes:
                    raise ValueError(
                        f"tool {tool!r} is routed to multiple MCP servers: "
                        f"{routes[tool]}, {name}"
                    )
                routes[tool] = name
        return self


class ArtifactSettings(_Model):
    enabled: bool = True
    provider: Literal["local", "http"] = "local"
    base_dir: str = "./artifacts"
    uri_scheme: str = "file"
    max_bytes: int = Field(default=20 * 1024 * 1024, ge=1)
    allowed_uri_prefixes: list[str] = Field(default_factory=list)
    http_base_url: str | None = None
    http_token: SecretStr | None = None
    http_timeout_seconds: float = Field(default=30.0, gt=0)


class EventIngressSettings(_Model):
    secret: SecretStr | None = None
    previous_secrets: list[SecretStr] = Field(default_factory=list)
    signature_header: str = "x-dw-signature"
    insecure_dev_mode: bool = False
    max_skew_seconds: int = Field(default=300, ge=0)
    max_payload_bytes: int = Field(default=1024 * 1024, ge=1)
    retention_days: int = Field(default=30, ge=1)
    payload_encryption_key: SecretStr | None = None


class TelemetrySettings(_Model):
    enabled: bool = False
    service_name: str = "ai-node-service"
    otlp_endpoint: str | None = None
    sample_ratio: float = Field(default=1.0, ge=0, le=1)
    capture_content: bool = False


class EvaluationSettings(_Model):
    enabled: bool = False
    sampling_ratio: float = Field(default=0.1, ge=0, le=1)
    transport: Literal["log", "http", "custom"] = "log"
    endpoint: str | None = None
    timeout_seconds: float = Field(default=10.0, gt=0)
    retention_days: int = Field(default=30, ge=1)


class FlowableSettings(_Model):
    enabled: bool = False
    base_url: str = "http://localhost:8080/flowable-rest/service"
    protocol: Literal["external_job", "external_task"] = "external_job"
    username: str = "rest-admin"
    password: SecretStr = SecretStr("")
    worker_id: str = "dw-ai-worker"
    topic: str = "dw-ai"
    lock_seconds: int = Field(default=120, ge=10)
    max_tasks: int = Field(default=5, ge=1, le=100)
    poll_interval_seconds: float = Field(default=1.0, gt=0)
    retry_count: int = Field(default=3, ge=0)
    retry_timeout_ms: int = Field(default=5000, ge=0)
    request_timeout_seconds: float = Field(default=30.0, gt=0)


class CheckpointSettings(_Model):
    backend: Literal["memory", "postgres"] = "memory"
    dsn: SecretStr = SecretStr("")
    setup: bool = True
    pool_min_size: int = Field(default=1, ge=0, le=100)
    pool_max_size: int = Field(default=10, ge=1, le=200)

    @field_validator("pool_max_size")
    @classmethod
    def _checkpoint_pool_max_at_least_min(cls, value: int, info) -> int:
        minimum = info.data.get("pool_min_size", 0)
        if value < minimum:
            raise ValueError("checkpoint.pool_max_size must be >= pool_min_size")
        return value


class DatabaseSettings(_Model):
    dsn: SecretStr = SecretStr("")
    schema_name: str = "public"
    pool_min_size: int = Field(default=1, ge=0, le=100)
    pool_max_size: int = Field(default=10, ge=1, le=200)
    command_timeout_seconds: float = Field(default=30.0, gt=0)

    @field_validator("schema_name")
    @classmethod
    def _simple_identifier(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
            raise ValueError("schema_name must be a simple PostgreSQL identifier")
        return value

    @field_validator("pool_max_size")
    @classmethod
    def _pool_max_at_least_min(cls, value: int, info) -> int:
        minimum = info.data.get("pool_min_size", 0)
        if value < minimum:
            raise ValueError("pool_max_size must be >= pool_min_size")
        return value

    @property
    def dsn_value(self) -> str:
        return self.dsn.get_secret_value()


class MemorySettings(_Model):
    # Disabled by default; enable explicitly for process-shared AI memory.
    enabled: bool = False
    backend: Literal["memory", "postgres"] = "memory"
    dsn: SecretStr = SecretStr("")
    max_entries: int = Field(default=100, ge=1, le=1000)
    max_context_chars: int = Field(default=20_000, ge=1)
    max_entry_chars: int = Field(default=4_000, ge=1)
    retention_days: int = Field(default=30, ge=1)

    @property
    def dsn_value(self) -> str:
        return self.dsn.get_secret_value()


class CoreSettings(_Model):
    environment: str = "local"
    log_level: str = "INFO"
    package: PackageIdentity = Field(default_factory=PackageIdentity)
    runtime: RuntimeSettings = Field(default_factory=RuntimeSettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    mcp: MCPSettings = Field(default_factory=MCPSettings)
    artifacts: ArtifactSettings = Field(default_factory=ArtifactSettings)
    events: EventIngressSettings = Field(default_factory=EventIngressSettings)
    telemetry: TelemetrySettings = Field(default_factory=TelemetrySettings)
    evaluation: EvaluationSettings = Field(default_factory=EvaluationSettings)
    flowable: FlowableSettings = Field(default_factory=FlowableSettings)
    checkpoint: CheckpointSettings = Field(default_factory=CheckpointSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    memory: MemorySettings = Field(default_factory=MemorySettings)

    @model_validator(mode="after")
    def _cross_field_constraints(self) -> CoreSettings:
        runtime = self.runtime
        if (
            runtime.event_retry_backoff_max_seconds
            < runtime.event_retry_backoff_seconds
        ):
            raise ValueError(
                "runtime.event_retry_backoff_max_seconds must be >= "
                "runtime.event_retry_backoff_seconds"
            )
        if (
            runtime.async_invocation_retry_backoff_max_seconds
            < runtime.async_invocation_retry_backoff_seconds
        ):
            raise ValueError(
                "runtime.async_invocation_retry_backoff_max_seconds must be >= "
                "runtime.async_invocation_retry_backoff_seconds"
            )
        if runtime.async_webhook_enabled and not runtime.async_webhook_allowlist:
            raise ValueError(
                "runtime.async_webhook_allowlist must not be empty when "
                "async_webhook_enabled=true"
            )
        for prefix in runtime.async_webhook_allowlist:
            if not prefix.startswith(("http://", "https://")):
                raise ValueError(
                    "runtime.async_webhook_allowlist entries must be http(s) URL prefixes"
                )
        if self.checkpoint.backend == "postgres" and not (
            self.checkpoint.dsn.get_secret_value() or self.database.dsn_value
        ):
            raise ValueError(
                "checkpoint.backend=postgres requires checkpoint.dsn or database.dsn"
            )
        if self.memory.enabled and self.memory.backend == "postgres" and not (
            self.memory.dsn_value or self.database.dsn_value
        ):
            raise ValueError(
                "memory.backend=postgres requires memory.dsn or database.dsn"
            )
        if self.artifacts.allowed_uri_prefixes:
            allowed_schemes: tuple[str, ...]
            if self.artifacts.provider == "http":
                allowed_schemes = ("http://", "https://")
            else:
                allowed_schemes = (f"{self.artifacts.uri_scheme}://",)
            invalid = [
                prefix
                for prefix in self.artifacts.allowed_uri_prefixes
                if not prefix.startswith(allowed_schemes)
            ]
            if invalid:
                raise ValueError(
                    "artifacts.allowed_uri_prefixes must start with an allowed "
                    f"scheme {allowed_schemes!r}; invalid={invalid!r}"
                )
        if self.artifacts.http_base_url and not self.artifacts.http_base_url.startswith(
            ("http://", "https://")
        ):
            raise ValueError("artifacts.http_base_url must be an http(s) URL")
        return self


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively merge mappings; override wins, lists and scalars are replaced."""

    result: dict[str, Any] = dict(base)
    for key, value in override.items():
        current = result.get(key)
        if isinstance(current, Mapping) and isinstance(value, Mapping):
            result[key] = deep_merge(current, value)
        else:
            result[key] = value
    return result


def _env_reference_names(value: Any) -> set[str]:
    if isinstance(value, dict):
        names: set[str] = set()
        for item in value.values():
            names.update(_env_reference_names(item))
        return names
    if isinstance(value, list):
        names = set()
        for item in value:
            names.update(_env_reference_names(item))
        return names
    if isinstance(value, str):
        return set(_ENV_REF.findall(value))
    return set()


def resolve_env_refs(value: Any, *, env: Mapping[str, str], path: str = "config") -> Any:
    """Resolve ``${VAR}`` references; unresolved references fail explicitly."""

    if isinstance(value, dict):
        return {
            key: resolve_env_refs(item, env=env, path=f"{path}.{key}")
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            resolve_env_refs(item, env=env, path=f"{path}[{index}]")
            for index, item in enumerate(value)
        ]
    if isinstance(value, str):
        def replace(match: re.Match[str]) -> str:
            variable = match.group(1)
            if variable not in env:
                raise ConfigError(f"Unresolved environment reference {variable!r} at {path}")
            return env[variable]

        return _ENV_REF.sub(replace, value)
    return value


def _parse_env_value(value: str) -> Any:
    try:
        return yaml.safe_load(value)
    except yaml.YAMLError:
        return value


class ConfigLoader:
    """Loads a settings model from files, environment and runtime overrides."""

    def __init__(
        self,
        files: Sequence[str | Path] | None = None,
        *,
        overrides: Mapping[str, Any] | None = None,
        env: Mapping[str, str] | None = None,
        env_prefix: str = "DW_",
    ) -> None:
        self.files = [Path(path) for path in (files or [])]
        self.overrides = dict(overrides or {})
        self.env = dict(os.environ if env is None else env)
        self.env_prefix = env_prefix

    def _read_file_raw(self, path: Path) -> dict[str, Any]:
        if not path.exists():
            raise ConfigError(f"Configuration file does not exist: {path}")
        text = path.read_text(encoding="utf-8")
        loaded = yaml.safe_load(text) or {}
        if not isinstance(loaded, dict):
            raise ConfigError(f"Configuration file must contain a mapping: {path}")
        return loaded

    def _env_tree(self, *, referenced: set[str] | None = None) -> dict[str, Any]:
        tree: dict[str, Any] = {}
        referenced = referenced or set()
        for key, raw in self.env.items():
            if not key.startswith(self.env_prefix):
                continue
            if key in referenced:
                # A ``${VAR}`` reference is data, not a top-level config override.
                continue
            remainder = key[len(self.env_prefix) :]
            if not remainder:
                continue
            if remainder.upper() in {"CONFIG_FILE", "CONFIG_FILES", "TEST_POSTGRES_DSN"}:
                continue
            parts = [part.lower() for part in remainder.split("__")]
            node = tree
            for part in parts[:-1]:
                child = node.setdefault(part, {})
                if not isinstance(child, dict):
                    raise ConfigError(f"Conflicting environment configuration at {key}")
                node = child
            node[parts[-1]] = _parse_env_value(raw)
        return tree

    def raw(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        referenced: set[str] = set()
        for path in self.files:
            loaded = self._read_file_raw(path)
            referenced.update(_env_reference_names(loaded))
            data = deep_merge(
                data, resolve_env_refs(loaded, env=self.env, path=str(path))
            )
        referenced.update(_env_reference_names(self.overrides))
        data = deep_merge(data, self._env_tree(referenced=referenced))
        data = deep_merge(
            data, resolve_env_refs(self.overrides, env=self.env, path="overrides")
        )
        return data

    def load(self, model: type[T]) -> T:
        try:
            return model.model_validate(self.raw())
        except Exception as exc:
            raise ConfigError(f"Invalid configuration: {exc}") from exc


def load_settings(
    model: type[T],
    *,
    files: Sequence[str | Path] | None = None,
    overrides: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> T:
    return ConfigLoader(files, overrides=overrides, env=env).load(model)
