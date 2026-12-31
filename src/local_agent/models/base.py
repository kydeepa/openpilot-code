"""Provider abstraction so local models can be swapped later."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class ChatMessage:
    role: str  # system | user | assistant | tool
    content: str
    name: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_name: str | None = None


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class StreamChunk:
    """One streamed piece of a model response."""

    content: str = ""
    done: bool = False
    error: str | None = None
    tool_calls: list[dict[str, Any]] | None = None


@dataclass
class CompletionResult:
    """A full (non streamed) model answer."""

    content: str
    model: str
    tool_calls: list[dict[str, Any]] | None = None
    raw: dict[str, Any] | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    duration_ms: int | None = None

    @property
    def text(self) -> str:
        return self.content or ""


class ModelProvider(Protocol):
    """Anything that can answer chat completions and stream them."""

    name: str

    async def list_models(self) -> list[dict[str, Any]]:
        """Return model names and metadata."""
        ...

    async def check_health(self) -> tuple[bool, str]:
        """Return (reachable, human readable status)."""
        ...

    async def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str,
        tools: Sequence[ToolDefinition] = (),
        temperature: float = 0.2,
        max_tokens: int | None = None,
        timeout_seconds: float = 120.0,
    ) -> CompletionResult:
        """Send one full request and return the answer."""
        ...

    async def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str,
        tools: Sequence[ToolDefinition] = (),
        temperature: float = 0.2,
        max_tokens: int | None = None,
        timeout_seconds: float = 120.0,
        on_chunk: Any | None = None,
    ) -> AsyncIterator[StreamChunk]:
        """Stream text chunks, ending with a chunk with ``done=True``."""
        ...

    async def close(self) -> None:
        """Release resources."""
