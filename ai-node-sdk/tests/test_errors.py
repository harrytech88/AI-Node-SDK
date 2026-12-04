# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

from __future__ import annotations

from dw_sdk.errors.base import (
    BusinessError,
    ErrorCategory,
    TechnicalError,
    normalize_exception,
    redact_mapping,
    safe_error_info,
)
from pydantic import BaseModel, Field


class Payload(BaseModel):
    count: int = Field(ge=1)


def test_business_error_is_distinct_and_mappable():
    error = BusinessError(
        "POLICY_REJECTED",
        "Rejected by policy",
        details={"password": "hunter2", "reason": "limit"},
        bpmn_error_code="BPMN_REJECT",
    )
    info = error.to_error_info()
    assert info.retryable is False
    assert info.bpmn_error_code == "BPMN_REJECT"
    assert info.details["password"] == "<redacted>"
    assert info.details["reason"] == "limit"


def test_validation_normalization_strips_inputs():
    try:
        Payload.model_validate({"count": 0, "secret": "sk-abcdefghijk"})
    except Exception as exc:
        normalized = normalize_exception(exc)
    assert normalized.category == ErrorCategory.VALIDATION
    assert normalized.retryable is False
    assert "sk-abcdefghijk" not in normalized.message
    assert "input" not in str(normalized.details)


def test_timeout_and_http_normalization():
    timeout = normalize_exception(TimeoutError())
    assert timeout.category == ErrorCategory.TIMEOUT
    assert timeout.retryable is True
    internal = normalize_exception(RuntimeError("boom"))
    assert internal.category == ErrorCategory.EXECUTION
    assert internal.retryable is False


def test_safe_info_redacts_nested_secrets():
    redacted = redact_mapping(
        {"api_key": "x", "nested": {"authorization": "Bearer abcdefghijklmnop"}, "ok": 1}
    )
    assert redacted["api_key"] == "<redacted>"
    assert redacted["nested"]["authorization"] == "<redacted>"
    assert redacted["ok"] == 1


def test_custom_technical_error_retryability():
    error = TechnicalError(ErrorCategory.LLM, "temporary", retryable=True)
    assert error.code == "LLM_ERROR"
    assert safe_error_info(error).retryable is True


def test_value_errors_are_execution_failures_not_validation():
    normalized = normalize_exception(ValueError("bug"))
    assert normalized.category == ErrorCategory.EXECUTION
    assert normalized.retryable is False

    import json

    try:
        json.loads("{bad")
    except json.JSONDecodeError as exc:
        invalid_json = normalize_exception(exc)
    assert invalid_json.category == ErrorCategory.VALIDATION
