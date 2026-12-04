# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""AI Node Service configuration composed from SDK-owned section schemas."""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from dw_sdk.config.schemas import ConfigError, CoreSettings
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ServiceSettings(_Model):
    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)
    package: str = "sample_dw.main:create_package"
    json_logs: bool = True
    config_files: list[str] = Field(default_factory=list)
    start_recovery_worker: bool = True
    expose_docs: bool = False

    @field_validator("config_files")
    @classmethod
    def _existing_files_only(cls, value: list[str]) -> list[str]:
        return value


class APISettings(_Model):
    auth_mode: Literal["none", "token"] = "none"
    token: SecretStr | None = None
    token_header: str = "x-api-token"
    scopes: list[str] = Field(default_factory=lambda: ["invoke", "resume", "cancel", "read"])
    max_body_bytes: int = Field(default=1024 * 1024, ge=1)
    rate_limit_per_minute: int = Field(default=0, ge=0)
    rate_limit_window_seconds: float = Field(default=60.0, gt=0)

    @field_validator("token")
    @classmethod
    def _token_required_for_token_mode(cls, value, info):
        if info.data.get("auth_mode") == "token" and value is None:
            raise ValueError("api.token is required when api.auth_mode=token")
        return value


class DebugSettings(_Model):
    enabled: bool = False
    capture_io: bool = False
    api_token: SecretStr | None = None
    max_events: int = Field(default=2000, ge=1, le=10_000)
    max_payload_chars: int = Field(default=20_000, ge=100)
    retention_days: int = Field(default=30, ge=1)


class AppSettings(CoreSettings):
    service: ServiceSettings = Field(default_factory=ServiceSettings)
    api: APISettings = Field(default_factory=APISettings)
    debug: DebugSettings = Field(default_factory=DebugSettings)


def default_config_files() -> list[str]:
    """Resolve config files from env or conventional local paths."""

    configured = os.environ.get("DW_CONFIG_FILE") or os.environ.get("DW_CONFIG_FILES")
    if configured:
        return [item.strip() for item in configured.split(",") if item.strip()]
    candidates = [Path("dw.yaml"), Path("config/runtime.yaml")]
    return [str(path) for path in candidates if path.is_file()]


def load_app_settings(
    files: Sequence[str | Path] | None = None,
    *,
    overrides: dict | None = None,
) -> AppSettings:
    from dw_sdk.config.schemas import load_settings

    selected = [str(path) for path in files] if files else default_config_files()
    try:
        return load_settings(AppSettings, files=selected, overrides=overrides)
    except ConfigError:
        raise
