"""Model action parsing and validation."""

from __future__ import annotations

import json

from local_agent.agents.actions import (
    ALLOWED_TOOLS,
    BLOCKED_TOOL_NAMES,
    describe_plan,
    parse_actions,
    validate_action_calls,
)
from local_agent.types import ToolCall


def test_allowed_tools_has_nine_entries():
    assert len(ALLOWED_TOOLS) == 9
    assert "run_command" in ALLOWED_TOOLS
    assert not (ALLOWED_TOOLS & BLOCKED_TOOL_NAMES)


def test_parse_actions_from_json_object():
    text = json.dumps(
        {
            "summary": "read the file",
            "actions": [
                {
                    "name": "read_file",
                    "arguments": {"path": "app.py"},
                    "rationale": "need context",
                }
            ],
        }
    )
    plan, errors = parse_actions(text)
    assert errors == []
    assert plan.summary == "read the file"
    assert len(plan.actions) == 1
    action = plan.actions[0]
    assert action.tool == "read_file"
    assert action.args == {"path": "app.py"}
    assert action.rationale == "need context"


def test_parse_actions_from_fence():
    text = 'Here is my plan:\n```json\n{"actions": [{"name": "list_files", "args": {"path": "."}}]}\n```\n'
    plan, errors = parse_actions(text)
    assert errors == []
    assert plan.actions[0].tool == "list_files"


def test_parse_actions_refuses_unknown_and_blocked_tools():
    text = json.dumps(
        {
            "actions": [
                {"name": "run_shell", "arguments": {"cmd": "ls"}},
                {"name": "delete_file", "arguments": {"path": "x"}},
                {"name": "made_up_tool", "arguments": {}},
                {"name": "read_file", "arguments": {"path": "app.py"}},
            ]
        }
    )
    plan, _errors = parse_actions(text)
    assert [action.tool for action in plan.actions] == ["read_file"]


def test_parse_actions_handles_non_json():
    plan, errors = parse_actions("I will just answer in prose.")
    assert plan.empty
    assert errors and "No JSON" in errors[0]


def test_parse_actions_rejects_bad_arguments():
    text = json.dumps({"actions": [{"name": "read_file", "arguments": "not-an-object"}]})
    plan, errors = parse_actions(text)
    assert plan.empty
    assert any("not a valid tool call" in error for error in errors)


def test_validate_action_calls():
    calls = [
        ToolCall(name="read_file", args={"path": "app.py"}),
        ToolCall(name="run_shell", args={"cmd": "ls"}),
        ToolCall(name="unknown_tool", args={}),
    ]
    safe, notes = validate_action_calls(calls)
    assert [call.name for call in safe] == ["read_file"]
    assert len(notes) == 2


def test_describe_plan():
    text = json.dumps(
        {"actions": [{"name": "read_file", "arguments": {"path": "a.py"}, "rationale": "why"}]}
    )
    plan, _ = parse_actions(text)
    rendered = describe_plan(plan)
    assert "read_file" in rendered
    assert "why" in rendered
