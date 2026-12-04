# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""SDK error model: business outcomes are distinct from technical failures."""

from __future__ import annotations

import asyncio
import json
import re
from enum import Enum
from typing import Any

from pydantic import ValidationError as PydanticValidationError

from dw_sdk.contracts.envelopes import ErrorInfo

_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "credential",
    "private_key",
    "access_key",
    "prompt",
    "raw_prompt",
    "raw_response",
    "content",
)

_SECRET_PATTERNS = (
    re.compile(r"(?i)bearer\s+[a-z0-9._\-+/=]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"(?i)(password|token|secret|api[_-]?key)\s*[=:]\s*\S+"),
)


def redact_text(value: str, *, limit: int = 500) -> str:
    """Redact common credential shapes and bound message length."""

    text = value
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("<redacted>", text)
    if len(text) > limit:
        text = text[:limit] + "...<truncated>"
    return text


def is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def redact_mapping(value: Any, *, depth: int = 0, max_string_length: int = 500) -> Any:
    """Recursively redact sensitive keys without mutating the input."""

    if depth > 6:
        return "<max-depth>"
    if isinstance(value, dict):
        return {
            key: "<redacted>"
            if is_sensitive_key(str(key))
            else redact_mapping(
                item, depth=depth + 1, max_string_length=max_string_length
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [
            redact_mapping(item, depth=depth + 1, max_string_length=max_string_length)
            for item in value[:50]
        ]
    if isinstance(value, str):
        return redact_text(value, limit=max_string_length)
    return value


class BusinessError(Exception):
    """A valid business outcome that the BPMN caller should handle.

    Business errors are never retried as technical failures by default.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        bpmn_error_code: str | None = None,
    ) -> None:
        if not code:
            raise ValueError("business error code is required")
        self.code = code
        self.message = redact_text(message)
        self.details = details or {}
        self.bpmn_error_code = bpmn_error_code
        super().__init__(self.message)

    def to_error_info(self) -> ErrorInfo:
        return ErrorInfo(
            code=self.code,
            message=self.message,
            retryable=False,
            category="business",
            details=redact_mapping(self.details),
            bpmn_error_code=self.bpmn_error_code,
        )

    def to_dict(self) -> dict[str, Any]:
        return self.to_error_info().model_dump(mode="json")


class ErrorCategory(str, Enum):
    VALIDATION = "validation"
    RESOURCE = "resource"
    LLM = "llm"
    TOOL = "tool"
    TIMEOUT = "timeout"
    EXECUTION = "execution"
    CHECKPOINT = "checkpoint"
    CORRELATION = "correlation"
    CONCURRENCY = "concurrency"
    CANCELLATION = "cancellation"
    INTERNAL = "internal"

    @property
    def code(self) -> str:
        return {
            ErrorCategory.VALIDATION: "VALIDATION_ERROR",
            ErrorCategory.RESOURCE: "RESOURCE_ERROR",
            ErrorCategory.LLM: "LLM_ERROR",
            ErrorCategory.TOOL: "TOOL_ERROR",
            ErrorCategory.TIMEOUT: "TIMEOUT_ERROR",
            ErrorCategory.EXECUTION: "EXECUTION_ERROR",
            ErrorCategory.CHECKPOINT: "CHECKPOINT_ERROR",
            ErrorCategory.CORRELATION: "CORRELATION_ERROR",
            ErrorCategory.CONCURRENCY: "CONCURRENCY_ERROR",
            ErrorCategory.CANCELLATION: "CANCELLED",
            ErrorCategory.INTERNAL: "INTERNAL_ERROR",
        }[self]

    @property
    def default_retryable(self) -> bool:
        return self in {
            ErrorCategory.LLM,
            ErrorCategory.TOOL,
            ErrorCategory.TIMEOUT,
            ErrorCategory.CHECKPOINT,
            ErrorCategory.INTERNAL,
        }


class TechnicalError(Exception):
    """Normalized technical failure with safe public metadata."""

    def __init__(
        self,
        category: ErrorCategory | str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        retryable: bool | None = None,
        code: str | None = None,
    ) -> None:
        category = ErrorCategory(category) if isinstance(category, str) else category
        self.category = category
        self.code = code or category.code
        self.message = redact_text(message or category.value)
        self.details = details or {}
        self.retryable = category.default_retryable if retryable is None else retryable
        super().__init__(self.message)

    def to_error_info(self) -> ErrorInfo:
        return ErrorInfo(
            code=self.code,
            message=self.message,
            retryable=self.retryable,
            category=self.category.value,
            details=redact_mapping(self.details),
        )

    def to_dict(self) -> dict[str, Any]:
        return self.to_error_info().model_dump(mode="json")


# ---- factories -------------------------------------------------------------


def validation_error(message: str, **details: Any) -> TechnicalError:
    return TechnicalError(
        ErrorCategory.VALIDATION, message, details=details, retryable=False
    )


def resource_error(message: str, **details: Any) -> TechnicalError:
    return TechnicalError(ErrorCategory.RESOURCE, message, details=details, retryable=False)


def llm_error(message: str, *, retryable: bool = True, **details: Any) -> TechnicalError:
    return TechnicalError(ErrorCategory.LLM, message, details=details, retryable=retryable)


def tool_error(message: str, *, retryable: bool = False, **details: Any) -> TechnicalError:
    return TechnicalError(ErrorCategory.TOOL, message, details=details, retryable=retryable)


def timeout_error(message: str = "Operation deadline exceeded", **details: Any) -> TechnicalError:
    return TechnicalError(ErrorCategory.TIMEOUT, message, details=details, retryable=True)


def execution_error(message: str, *, retryable: bool = False, **details: Any) -> TechnicalError:
    return TechnicalError(ErrorCategory.EXECUTION, message, details=details, retryable=retryable)


def checkpoint_error(message: str, *, retryable: bool = True, **details: Any) -> TechnicalError:
    return TechnicalError(ErrorCategory.CHECKPOINT, message, details=details, retryable=retryable)


def correlation_error(message: str, **details: Any) -> TechnicalError:
    return TechnicalError(
        ErrorCategory.CORRELATION, message, details=details, retryable=False
    )


def concurrency_error(message: str, **details: Any) -> TechnicalError:
    return TechnicalError(
        ErrorCategory.CONCURRENCY, message, details=details, retryable=False
    )


def cancellation_error(message: str = "Execution was cancelled", **details: Any) -> TechnicalError:
    return TechnicalError(
        ErrorCategory.CANCELLATION, message, details=details, retryable=False
    )


def internal_error(message: str, *, retryable: bool = False, **details: Any) -> TechnicalError:
    return TechnicalError(ErrorCategory.INTERNAL, message, details=details, retryable=retryable)


# ---- normalization ---------------------------------------------------------


def _status_code_of(exc: BaseException) -> int | None:
    for attr in ("status_code", "code"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    return code if isinstance(code, int) else None


def normalize_exception(exc: BaseException, *, operation: str | None = None) -> TechnicalError:
    """Map arbitrary failures to the SDK technical error taxonomy.

    The original exception remains available through ``__cause__`` when callers
    re-raise the normalized error. Public messages never include raw payloads.
    """

    if isinstance(exc, TechnicalError):
        return exc
    if isinstance(exc, BusinessError):
        # Business outcomes must be handled by the caller; represent the
        # category conservatively if one reaches normalization.
        return TechnicalError(
            ErrorCategory.EXECUTION,
            exc.message,
            details=exc.details,
            retryable=False,
            code=exc.code,
        )

    details: dict[str, Any] = {}
    if operation:
        details["operation"] = operation
    details["exception_type"] = type(exc).__name__

    if isinstance(exc, PydanticValidationError):
        safe_errors = [
            {
                "loc": ".".join(str(part) for part in error.get("loc", ())),
                "type": error.get("type"),
                "msg": error.get("msg"),
            }
            for error in exc.errors()
        ]
        return validation_error("Request or schema validation failed", errors=safe_errors)

    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return timeout_error("Operation deadline exceeded", **details)

    name = type(exc).__name__
    module = type(exc).__module__

    if module.startswith("openai") or name in {
        "APIConnectionError",
        "APITimeoutError",
        "RateLimitError",
        "AuthenticationError",
        "BadRequestError",
        "InternalServerError",
        "PermissionDeniedError",
    }:
        status = _status_code_of(exc)
        retryable = status in {408, 409, 429, 500, 502, 503, 504} or name in {
            "APIConnectionError",
            "APITimeoutError",
            "RateLimitError",
            "InternalServerError",
        }
        details["status_code"] = status
        return llm_error(
            "The model provider did not complete the request.",
            retryable=retryable,
            **details,
        )

    if module.startswith("httpx") or module.startswith("httpcore"):
        status = _status_code_of(exc)
        retryable = name in {"ConnectError", "ConnectTimeout", "ReadTimeout", "WriteTimeout", "PoolTimeout"} or (
            status is not None and (status == 429 or status >= 500)
        )
        details["status_code"] = status
        return tool_error(
            "An external service call failed.", retryable=retryable, **details
        )

    if isinstance(exc, json.JSONDecodeError):
        return validation_error("Request or data contains invalid JSON", **details)

    if isinstance(exc, (ValueError, TypeError, KeyError)):
        # Programming/data-shape bugs are execution failures, not contract
        # validation. Only Pydantic/JSON contract errors are validation.
        return execution_error(
            "Execution failed while handling its data.", retryable=False, **details
        )

    if isinstance(exc, asyncio.CancelledError):  # pragma: no cover - BaseException path
        return cancellation_error(**details)

    return execution_error("Execution failed unexpectedly.", retryable=False, **details)


def safe_error_info(exc: BaseException) -> ErrorInfo:
    if isinstance(exc, BusinessError):
        return exc.to_error_info()
    normalized = normalize_exception(exc)
    if isinstance(normalized, BusinessError):  # pragma: no cover - defensive
        return normalized.to_error_info()
    return normalized.to_error_info()
