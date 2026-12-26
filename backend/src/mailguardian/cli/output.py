"""Console output helpers: Rich tables by default, raw JSON with ``--json``."""

import json
from collections.abc import Iterable, Sequence
from typing import Any

import typer
from rich.console import Console
from rich.table import Table

_json_mode = False


def _console() -> Console:
    # Build per print so the console honours the current stdout stream
    # (the module can be imported before a test runner captures output).
    return Console()


def configure(json_mode: bool) -> None:
    """Set the output mode for this invocation."""
    global _json_mode
    _json_mode = json_mode


def is_json() -> bool:
    """Whether the current invocation asked for machine-readable output."""
    return _json_mode


def emit_json(data: Any) -> None:
    """Print one JSON document to stdout."""
    typer.echo(json.dumps(data, indent=2, default=str))


def print_table(
    title: str,
    columns: Sequence[str],
    rows: Iterable[Sequence[Any]],
    *,
    json_data: Any = None,
    empty: str | None = None,
) -> None:
    """Print a table, or the underlying JSON payload in ``--json`` mode."""
    materialized = [list(row) for row in rows]
    if _json_mode:
        emit_json(materialized if json_data is None else json_data)
        return
    if not materialized:
        _console().print(f"[dim]{empty or 'No results.'}[/dim]")
        return
    table = Table(title=title)
    for column in columns:
        table.add_column(column)
    for row in materialized:
        table.add_row(*["" if cell is None else str(cell) for cell in row])
    _console().print(table)


def print_key_values(title: str, values: Iterable[tuple[str, Any]], *, json_data: Any = None) -> None:
    """Print a two-column key/value table (or JSON in ``--json`` mode)."""
    print_table(title, ["Field", "Value"], [(key, value) for key, value in values], json_data=json_data)


def message(text: str) -> None:
    """Print a human line; suppressed in ``--json`` mode."""
    if not _json_mode:
        _console().print(text)


def emit_result(data: Any, text: str | None = None) -> None:
    """Print the API payload as JSON, or a human summary."""
    if _json_mode:
        emit_json(data)
    elif text is not None:
        _console().print(text)


def confirm(text: str, yes: bool) -> None:
    """Ask before a destructive action unless ``--yes`` was passed."""
    if yes:
        return
    typer.confirm(text, abort=True)


def short_json(value: Any, limit: int = 120) -> str:
    """Compact a nested value for a table cell."""
    rendered = json.dumps(value, default=str, separators=(",", ":"))
    if len(rendered) > limit:
        return rendered[: limit - 1] + "…"
    return rendered
