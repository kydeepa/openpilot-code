"""Registry that builds tools from a configuration and context."""

from __future__ import annotations

from typing import Any

from local_agent.tools.base import Tool, ToolContext
from local_agent.tools.files import (
    ApplyPatchTool,
    ListFilesTool,
    ReadFileTool,
    SearchCodeTool,
    WriteFileTool,
)
from local_agent.tools.git_tool import GitDiffTool, GitStatusTool
from local_agent.tools.shell import RunCommandTool
from local_agent.tools.tests_tool import RunTestsTool

TOOL_CLASSES: dict[str, type[Tool]] = {
    "list_files": ListFilesTool,
    "read_file": ReadFileTool,
    "search_code": SearchCodeTool,
    "write_file": WriteFileTool,
    "apply_patch": ApplyPatchTool,
    "run_command": RunCommandTool,
    "run_tests": RunTestsTool,
    "git_status": GitStatusTool,
    "git_diff": GitDiffTool,
}

#: Tools that are not part of the MVP and must not be exposed by name.
BLOCKED_TOOL_NAMES = {
    "run_shell",
    "delete_file",
    "move_file",
    "clone_repo",
    "fetch_url",
}


class ToolRegistry:
    """Holds built tools and exposes their JSON schemas."""

    def __init__(self, context: ToolContext) -> None:
        self.context = context
        self._tools: dict[str, Tool] = {
            name: tool_class(context) for name, tool_class in TOOL_CLASSES.items()
        }

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        """Tool descriptions in the shape an Ollama tool call expects."""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.input_schema,
                },
            }
            for tool in self._tools.values()
        ]

    def parse_tool_calls(self, content: str) -> list[dict[str, Any]]:
        """Deterministic fallback: parse a JSON array of tool calls from text.

        The model may answer in plain prose without tool support. This parser
        accepts ``{"tool_calls": [...]}`` or a bare list and rejects anything
        else. It never executes anything; the agent validates each call.
        """
        import json

        text = content.strip()
        if not text:
            return []
        # Strip a common markdown code fence.
        if text.startswith("```"):
            lines = text.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        candidates = [text]
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            candidates.append(text[start : end + 1])
        for candidate in candidates:
            try:
                data = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            items: list[Any] = []
            if isinstance(data, dict):
                if isinstance(data.get("tool_calls"), list):
                    items = data["tool_calls"]
                elif "name" in data and "arguments" in data:
                    items = [data]
            elif isinstance(data, list):
                items = data
            calls: list[dict[str, Any]] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                name = item.get("name") or item.get("tool") or item.get("function", {}).get("name")
                arguments = (
                    item.get("arguments") or item.get("args") or item.get("parameters") or {}
                )
                if isinstance(name, str) and isinstance(arguments, dict):
                    calls.append({"name": name, "arguments": arguments})
            if calls:
                return calls
        return []
