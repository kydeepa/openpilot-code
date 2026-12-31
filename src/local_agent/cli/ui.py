"""Rich terminal helpers: headers, progress, prompts and tables."""

from __future__ import annotations

import shutil
from collections.abc import Iterable, Sequence
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

console = Console()

BANNER = """
╭──────────────────────────────────────────────╮
│             LOCAL AI CODING AGENT            │
│          FREE • OPEN SOURCE • LOCAL          │
╰──────────────────────────────────────────────╯
"""


def banner(model: str = "", workspace: str = "") -> None:
    """Print the banner and the current model/workspace, or a compact line."""
    if console.is_terminal and shutil.get_terminal_size((80, 24)).columns >= 60:
        console.print(Panel(Text(BANNER.strip()), border_style="cyan", padding=(0, 1)))
    else:
        console.print("[bold cyan]local-agent[/] [dim]free • open source • local[/]")
    if model or workspace:
        table = Table(show_header=False, box=None, pad_edge=False)
        table.add_column(style="cyan")
        table.add_column(style="green")
        if model:
            table.add_row("Model", model)
        if workspace:
            table.add_row("Workspace", workspace)
        console.print(table)


def step(number: int, total: int, message: str) -> None:
    """Print one real progress step. Never invented."""
    console.print(f"[cyan][[dim]{number}/{total}[/dim]][/cyan] {message}")


def info(message: str) -> None:
    console.print(f"[dim]{message}[/dim]", markup=True)


def success(message: str) -> None:
    console.print(f"[green]✓[/] {message}")


def warning(message: str) -> None:
    console.print(f"[yellow]![/] {message}")


def error(message: str) -> None:
    console.print(f"[red]✗[/] {message}", style="red")


def kv_table(pairs: Iterable[tuple[str, str]], title: str | None = None) -> None:
    table = Table(show_header=False, box=None, pad_edge=False, title=title)
    table.add_column(style="cyan", no_wrap=True)
    table.add_column()
    for key, value in pairs:
        table.add_row(key, str(value))
    console.print(table)


def confirm(prompt: str, default: bool = False) -> bool:
    """Ask a yes/no question. Empty answer or closed stdin means ``default``."""
    suffix = "[Y/n]" if default else "[y/N]"
    try:
        answer = console.input(f"{prompt} {suffix} ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        console.print()
        return False
    if not answer:
        return default
    return answer in ("y", "yes")


def confirm_force(prompt: str) -> bool:
    """Ask for an explicit typed confirmation for destructive actions."""
    try:
        answer = console.input(f"{prompt}\nType 'yes' to continue: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        console.print()
        return False
    return answer == "yes"


def diff_panel(diff: str, title: str = "Diff") -> None:
    """Show a unified diff with simple colors. File text is never parsed as markup."""
    body = diff[:40_000]
    text = Text()
    for line in body.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            style = "bold"
        elif line.startswith("+"):
            style = "green"
        elif line.startswith("-"):
            style = "red"
        elif line.startswith("@@"):
            style = "cyan"
        else:
            style = ""
        text.append(line + "\n", style=style)
    console.print(Panel(text, title=title, border_style="yellow", expand=False))


def stream_print(chunk: str) -> None:
    """Print a streamed model chunk without a newline or markup parsing."""
    console.print(chunk, end="", soft_wrap=True, markup=False, highlight=False)


def table(title: str, headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
    table = Table(title=title, header_style="bold cyan")
    for header in headers:
        table.add_column(header)
    for row in rows:
        table.add_row(*[str(cell) for cell in row])
    console.print(table)
