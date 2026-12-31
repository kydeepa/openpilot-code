"""Tool contract shared by every tool."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from local_agent.security.policy import PolicyDecision, PolicyEngine
from local_agent.types import ToolCallStatus, ToolResult
from local_agent.utils.text import truncate


@dataclass
class ToolContext:
    """Everything a tool needs: workspace, policy, limits and audit hooks."""

    workspace: Any
    policy: PolicyEngine
    store: Any | None = None
    max_file_bytes: int = 200_000
    max_command_seconds: float = 180.0
    max_command_output_chars: int = 20_000
    max_read_chars: int = 20_000
    max_search_results: int = 50
    max_search_chars: int = 12_000
    max_list_entries: int = 300
    testing_framework: str | None = None
    testing_args: list[str] | None = None
    testing_timeout: float = 300.0
    approval_callback: Callable[[str, str], bool] | None = None
    confirmation_callback: Callable[[str, str], bool] | None = None

    def __post_init__(self) -> None:
        from pathlib import Path

        self.workspace = Path(self.workspace).resolve()
        self.policy.workspace = self.workspace
        if self.approval_callback is not None:
            self.policy.approval_callback = self.approval_callback
        if self.confirmation_callback is not None:
            self.policy.confirmation_callback = self.confirmation_callback

    def audit(
        self, tool: str, action: str, decision: PolicyDecision, path: str | None = None
    ) -> None:
        self.policy.record(
            tool,
            action,
            allowed=decision.allowed,
            reason=decision.reason,
            path=path,
            level=decision.level,
        )
        if self.store is not None:
            try:
                self.store.add_audit(
                    str(self.workspace),
                    tool,
                    action,
                    decision.allowed,
                    decision.reason,
                    path,
                    decision.level.value if decision.level else None,
                )
            except Exception:
                # Auditing must not break the tool run; the in-memory log still works.
                pass


class Tool:
    """Base class for a registry tool."""

    name: str = ""
    description: str = ""
    permission: str = "read"
    input_schema: dict[str, Any] = {}

    def __init__(self, context: ToolContext) -> None:
        self.context = context

    # ------------------------------------------------------------- validation

    @staticmethod
    def require_string(
        args: dict[str, Any],
        key: str,
        *,
        allow_empty: bool = False,
        max_length: int | None = None,
    ) -> str:
        value = args.get(key)
        if not isinstance(value, str):
            raise ValueError(f"{key} must be a string")
        if not allow_empty and not value.strip():
            raise ValueError(f"{key} must not be empty")
        if max_length is not None and len(value) > max_length:
            raise ValueError(f"{key} is too long (max {max_length} characters)")
        return value

    @staticmethod
    def require_int(args: dict[str, Any], key: str, *, minimum: int, maximum: int) -> int:
        value = args.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{key} must be an integer")
        if value < minimum or value > maximum:
            raise ValueError(f"{key} must be between {minimum} and {maximum}")
        return value

    @staticmethod
    def optional_string(args: dict[str, Any], key: str, *, max_length: int = 5000) -> str | None:
        value = args.get(key)
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError(f"{key} must be a string")
        if len(value) > max_length:
            raise ValueError(f"{key} is too long (max {max_length} characters)")
        return value

    def validate_args(self, args: dict[str, Any]) -> dict[str, Any]:
        """Check arguments against the declared schema. Subclasses override."""
        return args

    # ------------------------------------------------------------------ run

    async def run(self, args: dict[str, Any]) -> ToolResult:
        started = time.monotonic()
        try:
            cleaned = self.validate_args(dict(args))
        except ValueError as exc:
            return ToolResult(
                status=ToolCallStatus.SCHEMA_ERROR,
                error=str(exc),
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        decision = self.check(cleaned)
        if not decision.allowed:
            self.context.audit(self.name, f"{self.name}:{decision.reason[:60]}", decision)
            return ToolResult(
                status=ToolCallStatus.DENIED,
                output=f"Denied: {decision.reason}",
                error=decision.reason,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        try:
            result = await self.execute(cleaned)
        except Exception as exc:  # tools must never leak tracebacks to the model
            result = ToolResult(
                status=ToolCallStatus.FAILED,
                error=f"{type(exc).__name__}: {exc}",
            )
        result.duration_ms = int((time.monotonic() - started) * 1000)
        return result

    def check(self, args: dict[str, Any]) -> PolicyDecision:
        return PolicyDecision(True)

    async def execute(self, args: dict[str, Any]) -> ToolResult:
        raise NotImplementedError

    # -------------------------------------------------------------- helpers

    def denied(self, reason: str) -> ToolResult:
        return ToolResult(status=ToolCallStatus.DENIED, output=f"Denied: {reason}", error=reason)

    def ok(self, output: str, data: dict[str, Any] | None = None) -> ToolResult:
        return ToolResult(status=ToolCallStatus.SUCCEEDED, output=output, data=data or {})

    def read_text(self, relative: str) -> tuple[Any, str]:
        """Resolve a path and return (absolute path, text) with limits."""
        from local_agent.security.exceptions import SensitiveFileError, WorkspaceError

        try:
            path = self.context.policy.resolve(self.context.workspace, relative)
        except WorkspaceError as exc:
            raise ValueError(str(exc)) from exc
        if not path.is_file():
            raise ValueError(f"File not found: {relative}")
        if not self.context.policy.check_read("read_file", relative).allowed:
            raise SensitiveFileError(f"{relative} is sensitive and cannot be read")
        size = path.stat().st_size
        if size > self.context.max_file_bytes:
            raise ValueError(
                f"File is {size} bytes, over the {self.context.max_file_bytes} byte limit. "
                "Search for a smaller file or read a range."
            )
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise ValueError(f"Cannot read {relative}: {exc}") from exc
        if len(text) > self.context.max_read_chars:
            text, _ = truncate(text, self.context.max_read_chars)
        return path, text

    def search_root(self) -> Any:
        return self.context.workspace
