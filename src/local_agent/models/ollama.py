"""Ollama provider over the HTTP API.

The provider never assumes tool calling works. If the model ignores tools or
returns prose, the agent falls back to a deterministic JSON action parser.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any
from urllib.parse import urljoin

import httpx

from local_agent.__init__ import MAX_MODEL_TOKENS, MAX_RESPONSE_CHARS
from local_agent.models.base import (
    ChatMessage,
    CompletionResult,
    StreamChunk,
    ToolDefinition,
)
from local_agent.utils.text import truncate

OLLAMA_TIMEOUT = 10.0
DEFAULT_TIMEOUT_SECONDS = 120.0


class OllamaError(RuntimeError):
    """Base error for Ollama problems."""


class OllamaUnavailable(OllamaError):
    """Ollama is not running or not reachable."""


class OllamaModelNotFound(OllamaError):
    """The requested model is not installed."""


class OllamaResponseError(OllamaError):
    """Ollama returned a malformed or unusable response."""


def _join(base: str, path: str) -> str:
    return urljoin(base.rstrip("/") + "/", path.lstrip("/"))


def parse_tool_calls(raw_tool_calls: Any) -> list[dict[str, Any]] | None:
    """Normalize Ollama ``tool_calls`` entries into plain dicts.

    Arguments may arrive as a JSON string or as a mapping. Anything that is
    not a mapping is dropped so the caller can refuse it later.
    """
    if not raw_tool_calls or not isinstance(raw_tool_calls, list):
        return None
    calls: list[dict[str, Any]] = []
    for call in raw_tool_calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function") or {}
        raw_args = function.get("arguments") or {}
        if isinstance(raw_args, str):
            try:
                parsed = json.loads(raw_args)
            except json.JSONDecodeError:
                parsed = {}
            if not isinstance(parsed, dict):
                parsed = {}
        elif isinstance(raw_args, dict):
            parsed = raw_args
        else:
            parsed = {}
        calls.append(
            {
                "name": function.get("name", ""),
                "arguments": parsed,
                "id": call.get("id"),
            }
        )
    return calls or None


class OllamaProvider:
    """Talk to a local Ollama server."""

    name = "ollama"

    def __init__(
        self,
        host: str = "http://127.0.0.1:11434",
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_response_chars: int = MAX_RESPONSE_CHARS,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.host = host.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_response_chars = max_response_chars
        self._client = client
        self._owns_client = client is None

    async def _client_async(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.timeout_seconds)
            self._owns_client = True
        return self._client

    async def close(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    # ---------------------------------------------------------------- health

    async def check_health(self) -> tuple[bool, str]:
        try:
            client = await self._client_async()
            response = await client.get(_join(self.host, "api/version"), timeout=5.0)
            if response.status_code != 200:
                return False, f"Ollama returned HTTP {response.status_code}"
            data = response.json()
            version = data.get("version", "unknown")
            return True, f"Ollama {version} is running at {self.host}"
        except httpx.ConnectError:
            return (
                False,
                f"Cannot reach Ollama at {self.host}. Start it with: ollama serve",
            )
        except httpx.TimeoutException:
            return False, f"Timed out reaching Ollama at {self.host}"
        except Exception as exc:  # pragma: no cover - defensive
            return False, f"Ollama check failed: {exc}"

    async def list_models(self) -> list[dict[str, Any]]:
        try:
            client = await self._client_async()
            response = await client.get(_join(self.host, "api/tags"), timeout=10.0)
            if response.status_code == 404:
                raise OllamaModelNotFound("Ollama API is not available")
            response.raise_for_status()
            data = response.json()
        except httpx.ConnectError as exc:
            raise OllamaUnavailable(f"Cannot reach Ollama at {self.host}: {exc}") from exc
        except httpx.HTTPStatusError as exc:
            raise OllamaError(f"Ollama list_models failed: {exc.response.status_code}") from exc
        except (json.JSONDecodeError, httpx.HTTPError) as exc:
            raise OllamaError(f"Unexpected response from Ollama: {exc}") from exc

        models: list[dict[str, Any]] = []
        for item in data.get("models", []):
            details = item.get("details") or {}
            models.append(
                {
                    "name": item.get("name") or item.get("model") or "",
                    "model": item.get("model") or item.get("name") or "",
                    "size_bytes": item.get("size", 0),
                    "modified_at": item.get("modified_at", ""),
                    "family": details.get("family", ""),
                    "parameter_size": details.get("parameter_size", ""),
                    "capabilities": item.get("capabilities", []),
                }
            )
        return models

    # ---------------------------------------------------------------- requests

    def _build_payload(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolDefinition],
        temperature: float,
        max_tokens: int | None,
        stream: bool,
    ) -> dict[str, Any]:
        serialized: list[dict[str, Any]] = []
        for m in messages:
            item: dict[str, Any] = {"role": m.role, "content": m.content or ""}
            if m.tool_calls:
                item["tool_calls"] = m.tool_calls
            if m.tool_name:
                item["tool_name"] = m.tool_name
            serialized.append(item)
        payload: dict[str, Any] = {
            "messages": serialized,
            "stream": stream,
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens or MAX_MODEL_TOKENS,
                "top_p": 0.9,
            },
        }
        # ``model`` is filled in by the caller so this builder stays generic.
        payload.pop("model", None)
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters,
                    },
                }
                for tool in tools
            ]
        return payload

    def _messages(self, messages: Sequence[ChatMessage], model: str) -> list[dict[str, Any]]:
        return [{"role": m.role, "content": m.content} for m in messages]

    async def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str,
        tools: Sequence[ToolDefinition] = (),
        temperature: float = 0.2,
        max_tokens: int | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> CompletionResult:
        payload = self._build_payload(messages, tools, temperature, max_tokens, stream=False)
        payload["model"] = model
        started = time.monotonic()
        try:
            client = await self._client_async()
            response = await client.post(
                _join(self.host, "api/chat"),
                json=payload,
                timeout=timeout_seconds,
            )
        except httpx.ConnectError as exc:
            raise OllamaUnavailable(f"Cannot reach Ollama at {self.host}: {exc}") from exc
        except httpx.TimeoutException as exc:
            raise OllamaError(
                f"Model {model} did not answer within {timeout_seconds:.0f}s"
            ) from exc

        if response.status_code == 404:
            raise OllamaModelNotFound(f"Model {model!r} is not installed. Run: ollama pull {model}")
        if response.status_code == 400:
            body = response.text[:500]
            raise OllamaResponseError(f"Ollama rejected the request: {body}")
        if response.status_code != 200:
            raise OllamaError(f"Ollama returned HTTP {response.status_code}: {response.text[:300]}")

        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            raise OllamaResponseError("Ollama returned a non-JSON response") from exc

        message = data.get("message") or {}
        content = message.get("content") or ""
        if not isinstance(content, str):
            content = str(content)
        content, truncated = truncate(content, self.max_response_chars)
        tool_calls = parse_tool_calls(message.get("tool_calls"))
        return CompletionResult(
            content=content,
            model=model,
            tool_calls=tool_calls or None,
            raw=data,
            prompt_tokens=data.get("prompt_eval_count"),
            completion_tokens=data.get("eval_count"),
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    async def stream_chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str,
        tools: Sequence[ToolDefinition] = (),
        temperature: float = 0.2,
        max_tokens: int | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        on_chunk: Any | None = None,
    ) -> AsyncIterator[StreamChunk]:
        payload = self._build_payload(messages, tools, temperature, max_tokens, stream=True)
        payload["model"] = model
        try:
            client = await self._client_async()
            async with client.stream(
                "POST",
                _join(self.host, "api/chat"),
                json=payload,
                timeout=timeout_seconds,
            ) as response:
                if response.status_code != 200:
                    body = await response.aread()
                    text = body.decode("utf-8", errors="replace")[:500]
                    if response.status_code == 404:
                        raise OllamaModelNotFound(
                            f"Model {model!r} is not installed. Run: ollama pull {model}"
                        )
                    raise OllamaError(f"Ollama returned HTTP {response.status_code}: {text}")
                emitted_chars = 0
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if data.get("error"):
                        raise OllamaError(str(data["error"]))
                    message = data.get("message") or {}
                    piece = message.get("content") or ""
                    calls = parse_tool_calls(message.get("tool_calls"))
                    if calls:
                        yield StreamChunk(tool_calls=calls)
                    if piece:
                        remaining = self.max_response_chars - emitted_chars
                        if remaining > 0:
                            piece = piece[:remaining]
                            emitted_chars += len(piece)
                            if on_chunk is not None:
                                on_chunk(piece)
                            yield StreamChunk(content=piece)
                    if data.get("done"):
                        yield StreamChunk(done=True)
                        return
        except httpx.ConnectError as exc:
            raise OllamaUnavailable(f"Cannot reach Ollama at {self.host}: {exc}") from exc
        except httpx.TimeoutException:
            yield StreamChunk(error=f"Timed out waiting for {model} after {timeout_seconds:.0f}s")
            return
        except OllamaError as exc:
            yield StreamChunk(error=str(exc))
            return
        yield StreamChunk(done=True)

    # ---------------------------------------------------------------- helper

    @staticmethod
    def pick_model(models: Sequence[dict[str, Any]], wanted: str | None = None) -> str | None:
        """Pick a model by name, a unique substring, or the first available."""
        if not models:
            return None
        names = [m.get("model") or m.get("name") or "" for m in models]
        names = [n for n in names if n]
        if not names:
            return None
        if wanted:
            exact = [n for n in names if n == wanted]
            if exact:
                return exact[0]
            fuzzy = [n for n in names if wanted.lower() in n.lower()]
            if len(fuzzy) == 1:
                return fuzzy[0]
        return names[0]
