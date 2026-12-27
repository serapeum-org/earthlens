"""Tests that the plugin only names commands, sources and datasets that earthlens has."""

from __future__ import annotations

import json
import re
import shlex
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import typer
from typer.testing import CliRunner

from earthlens.cli.app import app

_PLUGIN = Path(__file__).resolve().parents[1]
_GUIDES = _PLUGIN / "skills" / "download-data" / "references"
_PAGES = [
    _PLUGIN.parent / "docs" / "claude-code-plugin.md",
    _PLUGIN / "README.md",
    _PLUGIN / "evals" / "README.md",
    _PLUGIN / "skills" / "download-data" / "SKILL.md",
    *sorted(_GUIDES.glob("*.md")),
]

#: A dataset row of the guide: source, dataset, and the variable when the next cell has one.
_DATASET_ROW = re.compile(r"^\| `(\w+)` `([^`]+)`[^|]*\| (?:`([^`]+)`)?", re.MULTILINE)


def _commands(page: Path) -> list[str]:
    """Return every `earthlens ...` command on a page, each on one line."""
    text = page.read_text(encoding="utf-8").replace("\\\n", " ")
    inline = re.findall(r"(?<!`)`(earthlens [^`]+)`(?!`)", text)
    blocks = "\n".join(re.findall(r"```bash\n(.*?)```", text, re.DOTALL))
    fenced = re.findall(r"^\s*(earthlens .+)$", blocks, re.MULTILINE)
    return [" ".join(command.split()) for command in inline + fenced]


_COMMANDS = sorted({command for page in _PAGES for command in _commands(page)})


def _named_datasets() -> list[tuple[str, str, str | None]]:
    """Return each source, dataset and variable from the guide's tables and the commands."""
    guide = (_GUIDES / "choosing-a-dataset.md").read_text(encoding="utf-8")
    named = {
        (source, dataset, variable or None)
        for source, dataset, variable in _DATASET_ROW.findall(guide)
    }
    pattern = re.compile(r"earthlens download (\w+) -d (\S+)(?: -v (\S+))?")
    for command in _COMMANDS:
        named.update((s, d, v or None) for s, d, v in pattern.findall(command))
    return sorted(named, key=str)


@cache
def _sources() -> set[str]:
    """Return every source id and alias that earthlens knows."""
    output = CliRunner().invoke(app, ["providers", "list", "--json"]).stdout
    rows: list[dict[str, Any]] = json.loads(output)
    return {name for row in rows for name in (row["provider"], *row["aliases"])}


def _unknown_parts(command: str) -> list[str]:
    """Return the subcommands and options of a command that the CLI does not have."""
    current: Any = typer.main.get_command(app)
    words = shlex.split(command)[1:]
    while words and hasattr(current, "commands") and words[0] in current.commands:
        current = current.commands[words.pop(0)]
    if hasattr(current, "commands"):
        unknown = words
    else:
        options = {"--help"}
        for parameter in current.params:
            options.update(parameter.opts, parameter.secondary_opts)
        flags = (word.partition("=")[0] for word in words if word.startswith("-"))
        unknown = [flag for flag in flags if flag not in options]
    return unknown


def test_the_pages_were_read():
    """The checks below would pass on empty lists, so make sure they are not empty."""
    assert len(_COMMANDS) >= 8
    assert len(_named_datasets()) >= 16


@pytest.mark.parametrize("command", _COMMANDS)
def test_command_exists(command):
    """Every command on the plugin's pages is a real one, with real options."""
    assert _unknown_parts(command) == []


@pytest.mark.parametrize(("source", "dataset", "variable"), _named_datasets())
def test_dataset_exists(source, dataset, variable):
    """Every dataset is in the catalog, and has the variable that is named with it."""
    result = CliRunner().invoke(app, ["datasets", "show", source, dataset, "--json"])
    assert result.exit_code == 0, result.output
    assert variable is None or f'"{variable}"' in result.stdout


def test_credential_sources_exist():
    """Every source in the credentials guide is a real one."""
    guide = (_GUIDES / "credentials.md").read_text(encoding="utf-8")
    open_sources = guide.split("## No login needed")[1].split("Each provider's row")[0]
    rows = re.findall(r"^\| (`[^|]+) \|", guide, re.MULTILINE)
    named = set(re.findall(r"`(\w+)`", open_sources + " ".join(rows)))
    assert len(named) >= 25
    assert named <= _sources()
