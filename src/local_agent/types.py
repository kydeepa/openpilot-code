"""Shared types used by tools, permissions and the agent loop."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class PermissionLevel(StrEnum):
    """What a tool is allowed to do without extra approval."""

    READ = "read"
    EDIT = "edit"
    EXECUTE = "execute"
    DESTRUCTIVE = "destructive"

    @classmethod
    def parse(cls, value: str) -> PermissionLevel:
        """Map a user supplied string to a level.

        Unknown values raise ``ValueError`` so a bad setting fails loudly
        instead of silently granting more access.
        """
        try:
            return cls(value.lower())
        except (AttributeError, ValueError) as exc:
            raise ValueError(
                f"Unknown permission level {value!r}. Expected one of: "
                + ", ".join(level.value for level in cls)
            ) from exc


class ToolCallStatus(StrEnum):
    SUCCEEDED = "succeeded"
    DENIED = "denied"
    FAILED = "failed"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    SCHEMA_ERROR = "schema_error"


@dataclass(frozen=True)
class ToolCall:
    """A model requested action, validated before execution."""

    name: str
    args: dict[str, Any]
    id: str | None = None
    #: Human readable explanation the model gave for this action.
    rationale: str | None = None


@dataclass
class ToolResult:
    """Outcome of one tool call."""

    status: ToolCallStatus
    output: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    duration_ms: int = 0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status is ToolCallStatus.SUCCEEDED

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "output": self.output,
            "data": self.data,
            "duration_ms": self.duration_ms,
            "error": self.error,
        }


@dataclass
class AgentEvent:
    """Progress update shown in the terminal."""

    stage: str
    message: str


@dataclass
class RunReport:
    """Summary of one agent run, built from real observations."""

    task: str
    iterations: int = 0
    tool_calls: int = 0
    changes: list[str] = field(default_factory=list)
    test_summary: str | None = None
    status: str = "completed"
    notes: list[str] = field(default_factory=list)
