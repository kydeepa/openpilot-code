"""Lightweight language detection by file extension and shebang."""

from __future__ import annotations

from pathlib import Path

EXTENSION_LANGUAGES: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".pyx": "cython",
    ".rb": "ruby",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "jsx",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "scss",
    ".sass": "sass",
    ".less": "less",
    ".json": "json",
    ".jsonc": "jsonc",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".ini": "ini",
    ".cfg": "ini",
    ".md": "markdown",
    ".markdown": "markdown",
    ".rst": "restructuredtext",
    ".txt": "text",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "zsh",
    ".fish": "fish",
    ".ps1": "powershell",
    ".psm1": "powershell",
    ".bat": "batch",
    ".cmd": "batch",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".go": "go",
    ".rs": "rust",
    ".swift": "swift",
    ".php": "php",
    ".lua": "lua",
    ".r": "r",
    ".sql": "sql",
    ".graphql": "graphql",
    ".gql": "graphql",
    ".xml": "xml",
    ".vue": "vue",
    ".svelte": "svelte",
    ".dart": "dart",
    ".ex": "elixir",
    ".exs": "elixir",
    ".erl": "erlang",
    ".hs": "haskell",
    ".ml": "ocaml",
    ".fs": "fsharp",
    ".proto": "protobuf",
    ".dockerfile": "dockerfile",
    ".tf": "terraform",
    ".hcl": "hcl",
    ".vim": "vimscript",
    ".el": "elisp",
    ".nim": "nim",
    ".zig": "zig",
    ".groovy": "groovy",
    ".sol": "solidity",
}

SHEBANG_LANGUAGES: dict[str, str] = {
    "python": "python",
    "python3": "python",
    "bash": "bash",
    "sh": "bash",
    "zsh": "zsh",
    "node": "javascript",
    "ruby": "ruby",
    "perl": "perl",
    "php": "php",
}


def detect_language(path: str | Path) -> str:
    """Return a language name for ``path``, or ``text`` when unknown."""
    p = Path(path)
    name = p.name.lower()
    if name in {"dockerfile", "dockerfile.dev", "containerfile"}:
        return "dockerfile"
    if name == "makefile" or name.endswith(".mk"):
        return "make"
    if p.suffix.lower() in EXTENSION_LANGUAGES:
        return EXTENSION_LANGUAGES[p.suffix.lower()]
    try:
        with p.open("rb") as handle:
            first = handle.readline(200)
    except OSError:
        return "text"
    if first.startswith(b"#!"):
        interpreter = first.decode("utf-8", errors="ignore").split("python")[0]
        for token in interpreter.replace("/", " ").split():
            if token in SHEBANG_LANGUAGES:
                return SHEBANG_LANGUAGES[token]
    if first.lstrip().startswith(b"<?xml"):
        return "xml"
    if first.lstrip().startswith(b"{"):
        try:
            import json

            json.loads(first)
            return "json"
        except Exception:
            pass
    return "text"


def language_label(language: str) -> str:
    """Human readable name for a language key."""
    return language
