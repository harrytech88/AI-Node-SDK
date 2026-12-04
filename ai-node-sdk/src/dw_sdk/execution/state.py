# Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
# SPDX-License-Identifier: MIT

"""Legal service-level execution transitions."""

from __future__ import annotations

from dw_sdk.errors.base import concurrency_error
from dw_sdk.execution.models import ExecutionStatus

LEGAL_TRANSITIONS: dict[ExecutionStatus, set[ExecutionStatus]] = {
    ExecutionStatus.PENDING: {
        ExecutionStatus.RUNNING,
        ExecutionStatus.FAILED,
        ExecutionStatus.CANCELLED,
    },
    ExecutionStatus.RUNNING: {
        ExecutionStatus.COMPLETED,
        ExecutionStatus.FAILED,
        ExecutionStatus.BUSINESS_ERROR,
        ExecutionStatus.CANCELLED,
        ExecutionStatus.WAITING_EXTERNAL,
        ExecutionStatus.WAITING_HUMAN,
    },
    ExecutionStatus.WAITING_EXTERNAL: {
        ExecutionStatus.RUNNING,
        ExecutionStatus.RESUME_PENDING,
        ExecutionStatus.EXPIRED,
        ExecutionStatus.CANCELLED,
        ExecutionStatus.FAILED,
    },
    ExecutionStatus.WAITING_HUMAN: {
        ExecutionStatus.RUNNING,
        ExecutionStatus.RESUME_PENDING,
        ExecutionStatus.EXPIRED,
        ExecutionStatus.CANCELLED,
        ExecutionStatus.FAILED,
    },
    ExecutionStatus.RESUME_PENDING: {
        ExecutionStatus.RUNNING,
        ExecutionStatus.FAILED,
        ExecutionStatus.CANCELLED,
        ExecutionStatus.WAITING_EXTERNAL,
        ExecutionStatus.WAITING_HUMAN,
    },
    ExecutionStatus.COMPLETED: set(),
    # A failed attempt may be retried only through an explicit retry policy
    # (runtime.retry_mode), never by an arbitrary state mutation.
    ExecutionStatus.FAILED: {ExecutionStatus.RUNNING},
    ExecutionStatus.BUSINESS_ERROR: set(),
    ExecutionStatus.CANCELLED: set(),
    ExecutionStatus.EXPIRED: set(),
}


def assert_transition(current: ExecutionStatus, target: ExecutionStatus) -> None:
    if target not in LEGAL_TRANSITIONS[current]:
        raise concurrency_error(
            "Illegal execution state transition",
            current=current.value,
            target=target.value,
        )


def can_transition(current: ExecutionStatus, target: ExecutionStatus) -> bool:
    return target in LEGAL_TRANSITIONS[current]
