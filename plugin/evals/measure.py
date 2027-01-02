"""Measure what each test request costs, and compare it with its budget.

Run it after `claude plugin eval ... --keep-temp`, which keeps the record of every run:

    python plugin/evals/measure.py plugin/evals/results/*/aggregate-result.json

It prints one table row per request, the largest outputs that Claude had to read, every command
that Claude ran, and every request that is over its budget in `budgets.json`. It exits with 3 if there is one.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from statistics import mean
from typing import Any

BUDGETS = Path(__file__).with_name("budgets.json")

#: An output above this many characters is listed, because Claude reads all of it.
LARGE_OUTPUT = 6000

#: The columns of the table: the name in `measure_trace`, the heading, and the decimals.
COLUMNS = (
    ("turns", "Turns", 0),
    ("commands", "Commands", 1),
    ("output_kb", "Output read, KB", 1),
    ("tokens_k", "New tokens, thousands", 1),
    ("usd", "USD", 2),
)


def text_length(content: Any) -> int:
    """Return the number of characters in the content of a tool result."""
    parts = content if isinstance(content, list) else [{"text": content or ""}]
    return sum(len(part.get("text", "")) for part in parts)


def blocks(message: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    """Return the content blocks of one kind from a line of the record."""
    # A line about the program itself has a plain text as its message.
    inner = message.get("message")
    content = inner.get("content") if isinstance(inner, dict) else None
    found = content if isinstance(content, list) else []
    return [block for block in found if block.get("type") == kind]


def measure_trace(lines: list[str]) -> dict[str, Any]:
    """Return the commands, the output and the tokens of one run, from its record.

    Args:
        lines: The lines of `trace.jsonl`, each one JSON object.

    Returns:
        `commands` counts the shell commands. `output_kb` is everything that tools gave back
        to Claude. `tokens_k` leaves out what came from the cache, because that is almost
        free. `large` names each output above `LARGE_OUTPUT`, with its size. `steps` has the
        command, skill or file of each call.
    """
    calls: dict[str, str] = {}
    commands = output = tokens = 0
    large: list[tuple[int, str]] = []
    for message in map(json.loads, lines):
        for call in blocks(message, "tool_use"):
            details = call["input"]
            calls[call["id"]] = str(details.get("command") or details)
            commands += call["name"] == "Bash"
        for result in blocks(message, "tool_result"):
            size = text_length(result.get("content"))
            output += size
            if size > LARGE_OUTPUT:
                large.append((size, calls.get(result["tool_use_id"], "")))
        if message.get("type") == "result":
            usage = message.get("usage", {})
            names = ("input_tokens", "cache_creation_input_tokens", "output_tokens")
            tokens = sum(usage.get(name, 0) for name in names)
    return {
        "commands": commands,
        "output_kb": output / 1000,
        "tokens_k": tokens / 1000,
        "large": large,
        "steps": list(calls.values()),
    }


def measure_case(case: dict[str, Any]) -> dict[str, Any]:
    """Return the averages of a request over the runs that have a record, and all large outputs."""
    runs = []
    for run in case["arms"]["with"]:
        if not run.get("tracePath"):
            continue
        trace = Path(run["tracePath"]).read_text(encoding="utf-8").splitlines()
        measured = measure_trace(trace)
        runs.append({**measured, "turns": run["turns"], "usd": run["costUsd"]})
    averages = {name: mean(run[name] for run in runs) for name, _, _ in COLUMNS}
    large = [item for run in runs for item in run["large"]]
    return {**averages, "large": large, "steps": [run["steps"] for run in runs]}


def over_budget(measured: dict[str, Any], budget: dict[str, float]) -> list[str]:
    """Return what is above the budget of a request, each with both numbers."""
    return [
        f"{name} {measured[name]:.2f} instead of {limit}"
        for name, limit in budget.items()
        if measured[name] > limit
    ]


def table(cases: dict[str, dict[str, Any]]) -> str:
    """Return the measured requests as a Markdown table, the most expensive one first."""
    headings = [heading for _, heading, _ in COLUMNS]
    rows = [["Request", *headings], ["---"] * (len(headings) + 1)]
    for name, measured in sorted(cases.items(), key=lambda item: -item[1]["usd"]):
        numbers = [f"{measured[key]:.{digits}f}" for key, _, digits in COLUMNS]
        rows.append([f"`{name}`", *numbers])
    totals = [
        f"{sum(case[key] for case in cases.values()):.{digits}f}"
        for key, _, digits in COLUMNS
    ]
    rows.append(["**All**", *totals])
    return "\n".join(f"| {' | '.join(row)} |" for row in rows)


def one_line(text: str) -> str:
    """Return the start of a command on one line, without the marks that Markdown gives a meaning."""
    return " ".join(text.split()).replace("`", "'")[:200]


def print_report(cases: dict[str, dict[str, Any]]) -> bool:
    """Print the table, the large outputs and what is over budget. Return whether all is within."""
    budgets = json.loads(BUDGETS.read_text(encoding="utf-8"))
    print(table(cases))
    large = [
        (size, name, text) for name, c in cases.items() for size, text in c["large"]
    ]
    print(f"\nOutputs above {LARGE_OUTPUT} characters: {len(large)}")
    for size, name, text in sorted(large, reverse=True)[:20]:
        print(f"- {size} characters in `{name}`: {one_line(text)}")
    print("\n<details><summary>What Claude did</summary>\n")
    for name, measured in sorted(cases.items()):
        for number, steps in enumerate(measured["steps"], 1):
            print(f"\n`{name}`, run {number}:\n")
            print("\n".join(f"- `{one_line(step)}`" for step in steps))
    print("\n</details>\n")
    within = True
    for name, measured in sorted(cases.items()):
        for problem in over_budget(measured, budgets.get(name, {})):
            within = False
            print(f"OVER BUDGET `{name}`: {problem}")
    return within


def main(arguments: list[str]) -> int:
    """Measure the results in the arguments. Return 3 for a request over budget, 2 for no result."""
    cases: dict[str, dict[str, Any]] = {}
    for argument in arguments:
        report = json.loads(Path(argument).read_text(encoding="utf-8"))
        for case in report["cases"]:
            if any(run.get("tracePath") for run in case["arms"]["with"]):
                cases[case["name"]] = measure_case(case)
    if cases:
        code = 0 if print_report(cases) else 3
    else:
        code = 2
        print("usage: python measure.py aggregate-result.json [...]", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
