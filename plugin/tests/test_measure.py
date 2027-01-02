"""Tests for the script that measures the test requests and compares them with their budget."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

_EVALS = Path(__file__).resolve().parents[1] / "evals"
_SPEC = importlib.util.spec_from_file_location("measure", _EVALS / "measure.py")
assert _SPEC is not None and _SPEC.loader is not None
measure = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(measure)


def _call(number, name, **details):
    """Return a line of a record in which Claude calls a tool."""
    block = {"type": "tool_use", "id": str(number), "name": name, "input": details}
    return json.dumps({"type": "assistant", "message": {"content": [block]}})


def _result(number, content):
    """Return a line of a record in which a tool answers."""
    block = {"type": "tool_result", "tool_use_id": str(number), "content": content}
    return json.dumps({"type": "user", "message": {"content": [block]}})


_USAGE = {
    "input_tokens": 10,
    "cache_creation_input_tokens": 1500,
    "cache_read_input_tokens": 90000,
    "output_tokens": 490,
}
_TRACE = [
    json.dumps({"type": "system", "subtype": "init"}),
    _call(1, "Skill", skill="earthlens:find-dataset"),
    _result(1, "Launching skill"),
    json.dumps({"type": "user", "message": {"content": "no blocks"}}),
    json.dumps({"type": "system", "message": "only text"}),
    _call(2, "Bash", command="earthlens datasets search rain"),
    _result(2, [{"type": "text", "text": "x" * 7000}]),
    _call(3, "Bash", command="ls"),
    _result(3, None),
    json.dumps({"type": "result", "usage": _USAGE}),
]


@pytest.fixture
def report(tmp_path):
    """Write the result of one request with two equal runs."""
    trace = tmp_path / "trace.jsonl"
    trace.write_text("\n".join(_TRACE), encoding="utf-8")
    run = {"tracePath": str(trace), "turns": 4, "costUsd": 0.10}
    cases = [
        {"name": "rain", "arms": {"with": [run, {**run, "costUsd": 0.20}]}},
        {"name": "did-not-run", "arms": {"with": []}},
    ]
    path = tmp_path / "aggregate-result.json"
    path.write_text(json.dumps({"cases": cases}), encoding="utf-8")
    return path


def test_a_record_is_measured():
    """Commands, output and new tokens are counted, and what came from the cache is not."""
    measured = measure.measure_trace(_TRACE)
    assert measured["commands"] == 2
    assert measured["output_kb"] == pytest.approx(7.015)
    assert measured["tokens_k"] == pytest.approx(2.0)
    assert measured["large"] == [(7000, "earthlens datasets search rain")]


def test_a_request_within_its_budget_passes(report, monkeypatch, tmp_path, capsys):
    """The table has the averages of all runs, and a request that did not run is left out."""
    budgets = tmp_path / "budgets.json"
    budgets.write_text('{"rain": {"commands": 2, "usd": 0.2}}', encoding="utf-8")
    monkeypatch.setattr(measure, "BUDGETS", budgets)
    assert measure.main([str(report)]) == 0
    printed = capsys.readouterr().out
    assert "| `rain` | 4 | 2.0 | 7.0 | 2.0 | 0.15 |" in printed
    assert "did-not-run" not in printed
    assert "- 7000 characters in `rain`: earthlens datasets search rain" in printed
    assert "`rain`, run 2:" in printed
    assert "- `{'skill': 'earthlens:find-dataset'}`" in printed


def test_a_request_over_its_budget_fails(report, monkeypatch, tmp_path, capsys):
    """Each number above its limit is named."""
    budgets = tmp_path / "budgets.json"
    budgets.write_text('{"rain": {"commands": 1, "output_kb": 5}}', encoding="utf-8")
    monkeypatch.setattr(measure, "BUDGETS", budgets)
    assert measure.main([str(report)]) == 3
    printed = capsys.readouterr().out
    assert "OVER BUDGET `rain`: commands 2.00 instead of 1" in printed
    assert "OVER BUDGET `rain`: output_kb 7.01 instead of 5" in printed


def test_nothing_to_measure_is_an_error(capsys):
    """Without a result, the script says how to use it."""
    assert measure.main([]) == 2
    assert "usage" in capsys.readouterr().err


def test_every_request_has_a_budget():
    """Each request that the workflow runs has a limit for commands, output and cost."""
    budgets = json.loads((_EVALS / "budgets.json").read_text(encoding="utf-8"))
    names = {
        prompt.parent.name
        for prompt in _EVALS.glob("*/prompt.md")
        if re.search(
            r"(?m)^tags: \[(chat|live|no-earthlens)\]", prompt.read_text("utf-8")
        )
    }
    assert names == set(budgets)
    assert {frozenset(b) for b in budgets.values()} == {
        frozenset({"commands", "output_kb", "usd"})
    }
