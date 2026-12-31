"""Structured model output schema and a deterministic parser/fallback.

Models differ. Some emit tool calls, some emit JSON in a code fence, some emit
prose. The agent accepts tool calls from the provider, then falls back to this
parser. Anything it cannot understand is refused and reported, never run.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from local_agent.tools.registry import BLOCKED_TOOL_NAMES, TOOL_CLASSES
from local_agent.types import ToolCall

#: Actions the agent may take. Unknown tool names are rejected.
ALLOWED_TOOLS = frozenset(TOOL_CLASSES)

#: Tools that change files and therefore need approval.
EDITING_TOOLS = frozenset({"write_file", "apply_patch"})

#: Tools that execute code or run processes.
EXECUTING_TOOLS = frozenset({"run_command", "run_tests"})


class ActionParseError(ValueError):
    """The model output could not be turned into tool calls."""


@dataclass
class ParsedAction:
    tool: str
    args: dict[str, Any]
    rationale: str | None = None


@dataclass
class ParsedPlan:
    """A model response interpreted as a list of actions."""

    summary: str = ""
    actions: list[ParsedAction] = field(default_factory=list)
    raw_text: str = ""
    parse_errors: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.actions


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)
_JSON_OBJECT_START = re.compile(r"\{")


def _loads_json(text: str) -> Any | None:
    """Parse the first JSON value in ``text``, tolerating fences and prose."""
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    for match in _JSON_FENCE_RE.finditer(text):
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                candidate = text[start : index + 1]
                try:
                    return json.loads(candidate)
                except json.JSONDecodeError:
                    return None
    return None


def parse_actions(text: str) -> tuple[ParsedPlan, list[str]]:
    """Turn model text into a plan. Never raises; returns parse errors instead."""
    plan = ParsedPlan(raw_text=text)
    data = _loads_json(text)
    if data is None:
        plan.parse_errors.append("No JSON object or array found in the model output.")
        return plan, plan.parse_errors

    raw_actions: list[Any] = []
    if isinstance(data, list):
        raw_actions = data
        plan.summary = _summary_from_list(data)
    elif isinstance(data, dict):
        if isinstance(data.get("tool_calls"), list):
            raw_actions = data["tool_calls"]
            plan.summary = str(data.get("summary") or data.get("plan") or "")
        elif isinstance(data.get("actions"), list):
            raw_actions = data["actions"]
            plan.summary = str(data.get("summary") or "")
        elif "name" in data and ("arguments" in data or "args" in data or "parameters" in data):
            raw_actions = [data]
        elif "content" in data and isinstance(data["content"], str):
            # A single tool call wrapped as {"content": ...}
            nested = _loads_json(str(data["content"]))
            if isinstance(nested, dict) and ("name" in nested or "tool_calls" in nested):
                if isinstance(nested.get("tool_calls"), list):
                    raw_actions = nested["tool_calls"]
                else:
                    raw_actions = [nested]
        else:
            plan.parse_errors.append(
                "JSON object has no 'tool_calls', 'actions' or tool name/arguments."
            )
    else:
        plan.parse_errors.append("Model output is not a JSON object or array.")

    for index, item in enumerate(raw_actions):
        parsed = _parse_one_action(item, index)
        if parsed is None:
            plan.parse_errors.append(f"Action {index} is not a valid tool call.")
            continue
        plan.actions.append(parsed)
    return plan, plan.parse_errors


def _summary_from_list(data: list[Any]) -> str:
    if data and isinstance(data[0], dict):
        return str(data[0].get("rationale") or data[0].get("reason") or "")
    return ""


def _parse_one_action(item: Any, index: int) -> ParsedAction | None:
    if not isinstance(item, dict):
        return None
    name = item.get("name") or item.get("tool") or item.get("function", {}).get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    name = name.strip()
    if name in BLOCKED_TOOL_NAMES:
        return None
    if name not in ALLOWED_TOOLS:
        return None
    arguments = item.get("arguments")
    if arguments is None:
        arguments = item.get("args") or item.get("parameters") or {}
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return None
    if not isinstance(arguments, dict):
        return None
    rationale = item.get("rationale") or item.get("reason") or item.get("description")
    return ParsedAction(
        tool=name,
        args=arguments,
        rationale=str(rationale) if rationale else None,
    )


def validate_action_calls(
    calls: list[ToolCall],
    allowed_tools: frozenset[str] = ALLOWED_TOOLS,
) -> tuple[list[ToolCall], list[str]]:
    """Drop unsafe calls and return the safe ones plus human readable notes.

    This is a second gate on top of per-tool schemas: unknown tools, blocked
    tool names and non-object arguments never reach execution.
    """
    safe: list[ToolCall] = []
    notes: list[str] = []
    for call in calls:
        if call.name not in allowed_tools or call.name in BLOCKED_TOOL_NAMES:
            notes.append(f"Refused tool {call.name!r}: not an allowed action.")
            continue
        if not isinstance(call.args, dict):
            notes.append(f"Refused tool {call.name!r}: arguments must be an object.")
            continue
        safe.append(call)
    return safe, notes


def describe_plan(plan: ParsedPlan) -> str:
    """Render a plan as a short list for the user."""
    lines = []
    for index, action in enumerate(plan.actions, start=1):
        detail = json.dumps(action.args, ensure_ascii=False)[:400]
        lines.append(f"{index}. {action.tool}({detail})")
        if action.rationale:
            lines.append(f"   why: {action.rationale}")
    return "\n".join(lines)


def tool_definitions_for_registry() -> dict[str, dict[str, Any]]:
    """Schemas per tool, used when building the Ollama tools list."""
    from local_agent.tools.registry import TOOL_CLASSES

    return {
        name: {
            "name": name,
            "description": tool_class.description,
            "parameters": tool_class.input_schema,
        }
        for name, tool_class in TOOL_CLASSES.items()
    }
