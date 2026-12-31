"""Agent loop tests with a scripted provider. No Ollama needed."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from conftest import run_async

from local_agent.agents.loop import AgentLoop
from local_agent.models.base import StreamChunk
from local_agent.security.policy import PolicyEngine
from local_agent.tools.registry import ToolRegistry
from local_agent.types import ToolCallStatus

ACTION_LIST = json.dumps(
    {"summary": "look around", "actions": [{"name": "list_files", "arguments": {"path": "."}}]}
)


def make_loop(provider, config, registry, workspace: Path, *, tests_disabled: bool = True):
    loop = AgentLoop(provider, registry, config, None, workspace)
    loop._tests_disabled = tests_disabled
    return loop


def test_loop_completes_on_prose_answer(scripted_provider, config, registry, workspace):
    provider = scripted_provider(["All done, nothing to change."])
    loop = make_loop(provider, config, registry, workspace)
    result = run_async(loop.run("say hello"))
    assert result.report.status == "completed"
    assert result.report.iterations == 1
    assert result.report.tool_calls == 0
    assert result.report.changes == []
    assert result.cancelled is False
    assert provider.closed is False  # loop does not own the provider


def test_loop_reaches_iteration_limit(scripted_provider, config, registry, workspace):
    provider = scripted_provider([ACTION_LIST, ACTION_LIST, ACTION_LIST])
    limited = config.model_copy(update={"max_iterations": 2})
    loop = make_loop(provider, limited, registry, workspace)
    result = run_async(loop.run("keep listing"))
    assert result.report.status == "limit"
    assert result.report.iterations == 2
    assert result.report.tool_calls == 2
    assert any("iteration limit" in note for note in result.report.notes)


def test_loop_executes_tool_and_records_transcript(scripted_provider, config, registry, workspace):
    provider = scripted_provider([ACTION_LIST, "Done."])
    loop = make_loop(provider, config, registry, workspace)
    result = run_async(loop.run("list files"))
    assert result.report.status == "completed"
    assert result.report.tool_calls == 1
    tool_steps = [step for step in result.transcript if step.get("step") == "tool"]
    assert len(tool_steps) == 1
    assert tool_steps[0]["tool"] == "list_files"
    assert tool_steps[0]["status"] == ToolCallStatus.SUCCEEDED.value


def test_loop_denial_does_not_change_files(
    scripted_provider, config, make_context, workspace: Path
):
    (workspace / "new.py").write_text("old = 1\n", encoding="utf-8")
    policy = PolicyEngine(
        workspace=workspace,
        write_requires_approval=True,
        execute_requires_approval=True,
        approval_callback=lambda tool, detail: False,
    )
    context = make_context(policy=policy)
    registry = ToolRegistry(context)
    provider = scripted_provider(
        [
            json.dumps(
                {
                    "actions": [
                        {
                            "name": "write_file",
                            "arguments": {
                                "path": "new.py",
                                "content": "new = 2\n",
                                "overwrite": True,
                            },
                        }
                    ]
                }
            ),
            "I could not edit the file.",
        ]
    )
    loop = make_loop(provider, config, registry, workspace)
    result = run_async(loop.run("edit new.py"))
    assert result.report.status == "completed"
    assert result.report.changes == []
    assert (workspace / "new.py").read_text(encoding="utf-8") == "old = 1\n"
    assert any("denied" in note for note in result.report.notes)


def test_loop_accepts_provider_tool_calls(scripted_provider, config, registry, workspace):
    provider = scripted_provider(
        [
            {
                "content": "",
                "tool_calls": [{"name": "list_files", "arguments": {"path": "."}}],
            },
            "Finished.",
        ]
    )
    loop = make_loop(provider, config, registry, workspace)
    loop.loop_config.stream = False
    result = run_async(loop.run("list"))
    assert result.report.status == "completed"
    assert result.report.tool_calls == 1
    assert any(step.get("tool") == "list_files" for step in result.transcript)


def test_loop_refuses_unknown_provider_tool(scripted_provider, config, registry, workspace):
    provider = scripted_provider(
        [
            {
                "content": "",
                "tool_calls": [{"name": "run_shell", "arguments": {"cmd": "ls"}}],
            },
            "Done.",
        ]
    )
    loop = make_loop(provider, config, registry, workspace)
    loop.loop_config.stream = False
    result = run_async(loop.run("list"))
    assert result.report.tool_calls == 0
    assert any("Refused tool" in note for note in result.report.notes)


def test_loop_cancel_stops_before_tool(scripted_provider, config, registry, workspace):
    provider = scripted_provider([ACTION_LIST, ACTION_LIST])
    loop = make_loop(provider, config, registry, workspace)

    def on_progress(event):
        if event.stage == "model" and event.message.startswith("Model turn"):
            loop.cancel()

    loop.on_progress(on_progress)
    result = run_async(loop.run("list"))
    assert result.report.status == "cancelled"
    assert result.cancelled is True
    assert result.report.tool_calls == 0


def test_loop_runs_tests_after_edit(scripted_provider, config, registry, workspace: Path):
    provider = scripted_provider(
        [
            json.dumps(
                {
                    "actions": [
                        {
                            "name": "write_file",
                            "arguments": {"path": "hello.py", "content": "x = 1\n"},
                        }
                    ]
                }
            )
        ]
    )
    loop = make_loop(provider, config, registry, workspace, tests_disabled=False)
    result = run_async(loop.run("create hello.py"))
    assert result.report.status == "completed"
    assert result.report.changes == ["hello.py"]
    assert result.report.test_summary is not None
    assert "passed" in result.report.test_summary
    assert (workspace / "hello.py").exists()


def test_loop_times_out(config, registry, workspace):
    class SlowProvider:
        name = "slow"

        async def stream_chat(self, messages, *, model, **kwargs):
            await asyncio.sleep(0.5)
            yield StreamChunk(done=True)

        async def chat(self, messages, *, model, **kwargs):
            raise AssertionError("chat should not be called")

    loop = make_loop(SlowProvider(), config, registry, workspace)
    loop.loop_config.timeout_seconds = 0.05
    result = run_async(loop.run("wait"))
    assert result.report.status == "timeout"
    assert any("time limit" in note for note in result.report.notes)
