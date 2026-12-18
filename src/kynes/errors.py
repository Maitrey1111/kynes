"""Typed exceptions mapped to deterministic CLI exit codes."""

from __future__ import annotations

from enum import IntEnum
from typing import Any


class ExitCode(IntEnum):
    """Deterministic exit codes for humans and AI agent callers."""

    OK = 0
    ERROR = 1
    GATE_BLOCKED = 2
    PIPELINE_CHANGED = 3
    NOT_FOUND = 4


class KynesError(Exception):
    """Base exception for all kynes CLI and engine errors."""

    code: str = "KYNES_ERROR"
    exit_code: int = ExitCode.ERROR

    # INFO: Initialize error with message, optional structured details, and exit code.
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details: dict[str, Any] = details or {}

    # INFO: Serialize error into a JSON-compatible dictionary.
    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "exit_code": int(self.exit_code),
        }
        if self.details:
            payload["details"] = self.details
        return payload


class NotInitializedError(KynesError):
    """Raised when no .kynes root or active workflow exists."""

    code = "NOT_INITIALIZED"
    exit_code = ExitCode.NOT_FOUND


class WorkflowExistsError(KynesError):
    """Raised when creating a workflow folder that already exists."""

    code = "WORKFLOW_EXISTS"
    exit_code = ExitCode.NOT_FOUND


class WorkflowNotFoundError(KynesError):
    """Raised when a workflow or checkpoint reference cannot be found."""

    code = "NOT_FOUND"
    exit_code = ExitCode.NOT_FOUND


class ValidationError(KynesError):
    """Raised on invalid input, schema, config, or workflow state."""

    code = "VALIDATION_ERROR"
    exit_code = ExitCode.ERROR


class GateBlockedError(KynesError):
    """Raised when an entry gate, exit gate, or TTY guard blocks transition."""

    code = "GATE_BLOCKED"
    exit_code = ExitCode.GATE_BLOCKED


class PipelineChangedError(KynesError):
    """Raised when pipeline.yml was modified on disk without applying changes."""

    code = "PIPELINE_CHANGED"
    exit_code = ExitCode.PIPELINE_CHANGED
