"""Shared fixtures. Tests never need a running Ollama server."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from local_agent.config.settings import AgentConfig
from local_agent.models.base import CompletionResult, StreamChunk
from local_agent.security.policy import PolicyEngine
from local_agent.tools.base import ToolContext
from local_agent.tools.registry import ToolRegistry
from local_agent.types import PermissionLevel


def run_async(coro: Any) -> Any:
    """Run an async test body without an async pytest plugin."""
    return asyncio.run(coro)


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A small isolated project folder and a clean config/data environment."""
    root = tmp_path / "project"
    root.mkdir()
    (root / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (root / "README.md").write_text("# Demo\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_app.py").write_text(
        "def test_add():\n    assert 1 + 2 == 3\n",
        encoding="utf-8",
    )
    (root / "node_modules").mkdir()
    (root / "node_modules" / "lib.js").write_text("x = 1\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=abc\n", encoding="utf-8")
    (root / "ignored.txt").write_text("ignored\n", encoding="utf-8")
    (root / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    (root / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")

    monkeypatch.setenv("LOCAL_AGENT_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setenv("LOCAL_AGENT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("LOCAL_AGENT_WORKSPACE", raising=False)
    monkeypatch.delenv("LOCAL_AGENT_MODEL", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    return root


@pytest.fixture
def config(workspace: Path) -> AgentConfig:
    return AgentConfig(
        model="test-model",
        workspace=str(workspace),
        permissions={"write_requires_approval": False, "execute_requires_approval": False},
    )


@pytest.fixture
def policy(workspace: Path) -> PolicyEngine:
    return PolicyEngine(
        workspace=workspace,
        write_requires_approval=False,
        execute_requires_approval=False,
        destructive_requires_confirmation=False,
    )


@pytest.fixture
def make_context(workspace: Path, policy: PolicyEngine):
    def _make(**overrides: Any) -> ToolContext:
        options: dict[str, Any] = {
            "workspace": workspace,
            "policy": policy,
            "testing_timeout": 60.0,
        }
        options.update(overrides)
        return ToolContext(**options)

    return _make


@pytest.fixture
def registry(make_context) -> ToolRegistry:
    return ToolRegistry(make_context())


class ScriptedProvider:
    """A fake Ollama provider with a scripted list of answers."""

    name = "scripted"

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[list[Any]] = []
        self.closed = False

    def _next(self, model: str) -> CompletionResult:
        item = self.responses.pop(0) if self.responses else {"content": "done"}
        if isinstance(item, str):
            item = {"content": item}
        return CompletionResult(
            content=item.get("content", ""),
            model=model,
            tool_calls=item.get("tool_calls"),
        )

    async def chat(self, messages, *, model, **kwargs: Any) -> CompletionResult:
        self.calls.append(list(messages))
        return self._next(model)

    async def stream_chat(self, messages, *, model, **kwargs: Any):
        self.calls.append(list(messages))
        result = self._next(model)
        if result.tool_calls:
            yield StreamChunk(tool_calls=result.tool_calls)
        text = result.content
        for index in range(0, len(text), 16):
            yield StreamChunk(content=text[index : index + 16])
        yield StreamChunk(done=True)

    async def close(self) -> None:
        self.closed = True

    async def check_health(self) -> tuple[bool, str]:
        return True, "scripted provider"

    async def list_models(self) -> list[dict[str, Any]]:
        return [{"name": "test-model", "model": "test-model"}]


@pytest.fixture
def scripted_provider():
    def _make(responses: list[Any]) -> ScriptedProvider:
        return ScriptedProvider(responses)

    return _make


@pytest.fixture
def allow_all_policy(workspace: Path) -> PolicyEngine:
    return PolicyEngine(
        workspace=workspace,
        write_requires_approval=True,
        execute_requires_approval=True,
        destructive_requires_confirmation=True,
        approval_callback=lambda tool, detail: True,
        confirmation_callback=lambda tool, detail: True,
    )


@pytest.fixture
def levels() -> list[PermissionLevel]:
    return list(PermissionLevel)
