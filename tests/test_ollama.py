"""Ollama HTTP provider tests using httpx.MockTransport."""

from __future__ import annotations

import json

import httpx
import pytest
from conftest import run_async

from local_agent.models.base import ChatMessage
from local_agent.models.ollama import (
    OllamaModelNotFound,
    OllamaProvider,
    OllamaUnavailable,
)


def make_provider(handler) -> tuple[OllamaProvider, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OllamaProvider(host="http://test.local", client=client), client


def handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/version":
        return httpx.Response(200, json={"version": "0.40.0"})
    if request.url.path == "/api/tags":
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "qwen2.5:3b",
                        "model": "qwen2.5:3b",
                        "size": 1234,
                        "details": {"family": "qwen2", "parameter_size": "3B"},
                        "capabilities": ["completion", "tools"],
                    }
                ]
            },
        )
    if request.url.path == "/api/chat":
        payload = json.loads(request.content)
        if payload.get("model") == "missing":
            return httpx.Response(404, json={"error": "model not found"})
        if payload.get("stream"):
            body = (
                '{"message":{"content":"Hel"},"done":false}\n'
                '{"message":{"content":"lo"},"done":false}\n'
                '{"done":true}\n'
            )
            return httpx.Response(200, text=body)
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": "Hello",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "read_file",
                                "arguments": {"path": "app.py"},
                            }
                        }
                    ],
                },
                "prompt_eval_count": 5,
                "eval_count": 2,
            },
        )
    return httpx.Response(404, json={"error": "unknown"})


def test_check_health():
    provider, client = make_provider(handler)

    async def body():
        try:
            return await provider.check_health()
        finally:
            await client.aclose()

    ok, message = run_async(body())
    assert ok is True
    assert "0.40.0" in message


def test_check_health_unreachable():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    provider, client = make_provider(refuse)

    async def body():
        try:
            return await provider.check_health()
        finally:
            await client.aclose()

    ok, message = run_async(body())
    assert ok is False
    assert "ollama serve" in message


def test_list_models():
    provider, client = make_provider(handler)

    async def body():
        try:
            return await provider.list_models()
        finally:
            await client.aclose()

    models = run_async(body())
    assert len(models) == 1
    assert models[0]["name"] == "qwen2.5:3b"
    assert models[0]["parameter_size"] == "3B"


def test_chat_parses_content_and_tool_calls():
    provider, client = make_provider(handler)

    async def body():
        try:
            return await provider.chat([ChatMessage(role="user", content="hi")], model="qwen2.5:3b")
        finally:
            await client.aclose()

    result = run_async(body())
    assert result.content == "Hello"
    assert result.tool_calls == [{"name": "read_file", "arguments": {"path": "app.py"}, "id": None}]
    assert result.prompt_tokens == 5
    assert result.completion_tokens == 2


def test_chat_missing_model_raises():
    provider, client = make_provider(handler)

    async def body():
        try:
            await provider.chat([ChatMessage(role="user", content="hi")], model="missing")
        finally:
            await client.aclose()

    with pytest.raises(OllamaModelNotFound):
        run_async(body())


def test_chat_unreachable_raises_unavailable():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    provider, client = make_provider(refuse)

    async def body():
        try:
            await provider.chat([ChatMessage(role="user", content="hi")], model="qwen2.5:3b")
        finally:
            await client.aclose()

    with pytest.raises(OllamaUnavailable):
        run_async(body())


def test_stream_chat_yields_chunks():
    provider, client = make_provider(handler)

    async def body():
        chunks = []
        try:
            async for chunk in provider.stream_chat(
                [ChatMessage(role="user", content="hi")], model="qwen2.5:3b"
            ):
                chunks.append(chunk)
        finally:
            await client.aclose()
        return chunks

    chunks = run_async(body())
    text = "".join(chunk.content for chunk in chunks)
    assert text == "Hello"
    assert chunks[-1].done is True


def test_stream_chat_caps_total_response():
    provider, client = make_provider(handler)
    provider.max_response_chars = 4

    async def body():
        chunks = []
        try:
            async for chunk in provider.stream_chat(
                [ChatMessage(role="user", content="hi")], model="qwen2.5:3b"
            ):
                chunks.append(chunk)
        finally:
            await client.aclose()
        return chunks

    chunks = run_async(body())
    assert "".join(chunk.content for chunk in chunks) == "Hell"
    assert chunks[-1].done is True


def test_stream_chat_surfaces_tool_calls():
    def stream_tools(request: httpx.Request) -> httpx.Response:
        body = (
            '{"message":{"content":"","tool_calls":[{"function":'
            '{"name":"read_file","arguments":{"path":"app.py"}}}]},"done":false}\n'
            '{"message":{"content":""},"done":true}\n'
        )
        return httpx.Response(200, text=body)

    provider, client = make_provider(stream_tools)

    async def body():
        chunks = []
        try:
            async for chunk in provider.stream_chat(
                [ChatMessage(role="user", content="hi")], model="qwen2.5:3b"
            ):
                chunks.append(chunk)
        finally:
            await client.aclose()
        return chunks

    chunks = run_async(body())
    calls = [call for chunk in chunks for call in (chunk.tool_calls or [])]
    assert calls == [{"name": "read_file", "arguments": {"path": "app.py"}, "id": None}]
    assert chunks[-1].done is True


def test_stream_chat_reports_error():
    def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text='{"error":"model crashed"}\n')

    provider, client = make_provider(broken)

    async def body():
        chunks = []
        try:
            async for chunk in provider.stream_chat(
                [ChatMessage(role="user", content="hi")], model="qwen2.5:3b"
            ):
                chunks.append(chunk)
        finally:
            await client.aclose()
        return chunks

    chunks = run_async(body())
    assert any(chunk.error and "model crashed" in chunk.error for chunk in chunks)


def test_pick_model():
    models = [{"name": "qwen2.5:7b"}, {"name": "qwen2.5:3b"}]
    assert OllamaProvider.pick_model(models, "qwen2.5:3b") == "qwen2.5:3b"
    assert OllamaProvider.pick_model(models, "7b") == "qwen2.5:7b"
    assert OllamaProvider.pick_model(models, "unknown") == "qwen2.5:7b"
    assert OllamaProvider.pick_model([], "x") is None
