"""Keep one GitHub issue with the result of the weekly catalog drift check.

A red run in the Actions tab told nobody that a provider had stopped serving a
dataset. This script turns the report of `earthlens datasets audit --json` into
one open issue, which it finds by its own label.

Usage:
    python .github/scripts/report_drift.py reduce <audit.json> <drift.json>
    python .github/scripts/report_drift.py publish <drift.json>

`reduce` runs in the job that holds the provider keys. It keeps only the fields
that are safe to publish: the error texts of a report can hold whatever an SDK
put into an exception. `publish` runs in a job that may write issues and gets no
provider key. It reads `RESULT` (the result of the audit job) and `RUN_URL` from
the environment, and calls `gh`.

The last result is stored in the issue itself, in a comment that GitHub does not
show. `decide` compares the new result with it and has no side effects.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, NamedTuple

LABEL = "catalog-drift"
TITLE = "Catalog drift: datasets that our providers no longer serve"
ASSIGNEE = "MAfarrag"

#: GitHub refuses an issue text of more than 65,536 characters.
_MAX_BODY = 65_000

#: How many ids to list for each provider. The next smaller number is used while
#: the text is too long, which happens when a provider returns an empty list and
#: every dataset we have from it counts as missing.
_ID_LIMITS = (5_000, 100, 20)

#: How many ids a comment lists for each provider.
_COMMENT_IDS = 50

#: Added to the name of a provider for its missing variables.
_VARIABLES = " (variables)"

_STATE = re.compile(r"<!-- drift-state: (.*) -->")
_RUN_LINK = re.compile(r"\(\S*/actions/runs/\d+\)")


class Decision(NamedTuple):
    """What to do with the issue.

    Attributes:
        action: `"open"`, `"update"`, `"close"` or `"none"`.
        body: The new text of the issue, for `"open"` and `"update"`.
        comment: A comment to add, or `""` for none.
    """

    action: str
    body: str = ""
    comment: str = ""


def _strings(value: Any) -> list[str]:
    """Return a JSON list as a list of text, or an empty list for anything else."""
    return [str(item) for item in value] if isinstance(value, list) else []


def load_rows(path: Path) -> list[dict[str, Any]] | None:
    """Read a report, or return None when there is none that can be used.

    Args:
        path: The JSON file to read.

    Returns:
        The provider rows, or None when the file is missing, is not valid JSON,
        or is not a list of records.
    """
    data: Any = None
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            data = None
    usable = isinstance(data, list) and all(isinstance(row, dict) for row in data)
    return data if usable else None


def reduce_report(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep only the fields of an audit report that are safe to publish.

    Args:
        rows: The rows of `earthlens datasets audit --json`.

    Returns:
        One row per provider with `provider`, `status`, `broken` and
        `variable_drift`. `variable_drift` is left out when the variables could
        not be checked, so that "not checked" does not read as "nothing missing".
    """
    reduced = []
    for row in rows:
        kept: dict[str, Any] = {
            "provider": str(row.get("provider", "?")),
            "status": str(row.get("status", "")),
            "broken": _strings(row.get("broken")),
        }
        if row.get("variable_status") != "error":
            kept["variable_drift"] = _strings(row.get("variable_drift"))
        reduced.append(kept)
    return reduced


def _state(body: str) -> dict[str, list[str]]:
    """Read the last result out of the text of the issue.

    Args:
        body: The text of the issue.

    Returns:
        The missing ids of each provider, or an empty dict when the text holds
        no readable state.
    """
    found = _STATE.search(body)
    state: Any = None
    if found:
        try:
            state = json.loads(found.group(1))
        except ValueError:
            state = None
    items = state.items() if isinstance(state, dict) else ()
    return {name: _strings(ids) for name, ids in items if _strings(ids)}


def _merge(
    rows: list[dict[str, Any]], last: dict[str, list[str]]
) -> tuple[dict[str, list[str]], set[str]]:
    """Combine a new report with the last result.

    A provider that could not be checked keeps its last list. Without that, its
    datasets would vanish from the issue and come back a week later.

    Args:
        rows: The reduced rows of this run.
        last: The missing ids that the issue holds now.

    Returns:
        The missing ids by name, without empty lists, and the names that could
        not be checked in this run.
    """
    missing: dict[str, list[str]] = {}
    unchecked: set[str] = set()
    for row in rows:
        name = str(row.get("provider", "?"))
        failed = row.get("status") == "error"
        new: dict[str, Any] = {
            name: None if failed else row.get("broken", []),
            name + _VARIABLES: None if failed else row.get("variable_drift"),
        }
        for key, ids in new.items():
            kept = last.get(key, []) if ids is None else _strings(ids)
            if kept:
                missing[key] = sorted(kept)
            # A failed provider is named once, unless its variables have a list.
            if ids is None and (kept or key == name or not failed):
                unchecked.add(key)
    return missing, unchecked


def _intro(missing: dict[str, list[str]], worked: bool) -> str:
    """Return the first sentence of the issue."""
    if not worked:
        text = "The check did not work"
        text += ", so the list below is from the last run that did." if missing else "."
    elif missing:
        text = (
            "Our catalogs list these datasets, but the providers no longer serve "
            "them. For each one, find out if it was renamed, replaced or retired, "
            "and correct the catalog."
        )
    else:
        text = "No dataset is missing, but the check could not reach every provider."
    return text


def _render(
    missing: dict[str, list[str]],
    unchecked: set[str],
    worked: bool,
    run_url: str,
    limit: int,
) -> str:
    """Write the text of the issue with at most `limit` ids for each provider."""
    lines = [f"{_intro(missing, worked)} See [the run]({run_url})."]
    for name, ids in sorted(missing.items()):
        mark = ", not checked this week" if name in unchecked else ""
        lines += ["", f"### {name}: {len(ids)} missing{mark}", ""]
        lines += [f"- `{dataset}`" for dataset in ids[:limit]]
        if len(ids) > limit:
            lines.append(f"- and {len(ids) - limit} more, see the log of the run")
    rest = sorted(unchecked - set(missing))
    if rest:
        lines += ["", "### Not checked this week", ""]
        lines += [f"- {name}" for name in rest]
    state = json.dumps({name: ids[:limit] for name, ids in sorted(missing.items())})
    # An id with `-->` would end the hidden comment too early.
    state = state.replace(">", "\\u003e")
    lines += [
        "",
        "The weekly `Catalog drift (scheduled)` workflow rewrites this text. "
        "Please write notes in a comment.",
        "",
        f"<!-- drift-state: {state} -->",
    ]
    return "\n".join(lines)


def _body(
    missing: dict[str, list[str]], unchecked: set[str], worked: bool, run_url: str
) -> str:
    """Write the text of the issue, shortened until GitHub accepts it.

    Args:
        missing: The missing ids by name.
        unchecked: The names that could not be checked.
        worked: Whether the check ran at all.
        run_url: The address of the workflow run.

    Returns:
        The text, which ends with the hidden state.
    """
    bodies = [_render(missing, unchecked, worked, run_url, n) for n in _ID_LIMITS]
    return next((body for body in bodies if len(body) <= _MAX_BODY), bodies[-1])


def _changes(
    last: dict[str, list[str]], new: dict[str, list[str]], run_url: str
) -> str:
    """Describe how the list of missing datasets changed.

    Args:
        last: The missing ids before this run.
        new: The missing ids after this run.
        run_url: The address of the workflow run.

    Returns:
        The text of a comment, or `""` when the list is the same.
    """
    lines: list[str] = []
    for title, before, after in (
        ("New", last, new),
        ("No longer missing", new, last),
    ):
        for name in sorted(after):
            ids = sorted(set(after[name]) - set(before.get(name, [])))
            if ids:
                more = len(ids) - _COMMENT_IDS
                shown = ", ".join(f"`{dataset}`" for dataset in ids[:_COMMENT_IDS])
                tail = f" and {more} more" if more > 0 else ""
                lines.append(f"- {title} in {name}: {shown}{tail}")
    head = f"The list of missing datasets changed in [this run]({run_url}).\n\n"
    return head + "\n".join(lines) if lines else ""


def _comparable(body: str) -> str:
    """Return an issue text without what differs between two equal results."""
    return _RUN_LINK.sub("", body.replace("\r\n", "\n")).strip()


def decide(
    rows: list[dict[str, Any]] | None, result: str, issue: str | None, run_url: str
) -> Decision:
    """Decide what to do with the issue. This function has no side effects.

    Args:
        rows: The reduced report, or None when the check left none.
        result: The result of the audit job: `"success"`, `"failure"`,
            `"cancelled"` or `"skipped"`.
        issue: The text of the open issue, or None when no issue is open.
        run_url: The address of the workflow run.

    Returns:
        The action to take, with the text and the comment that it needs.
    """
    last = _state(issue or "")
    worked = bool(rows) and result in {"success", "failure"}
    missing, unchecked = _merge(rows or [], last) if worked else (last, set[str]())
    if result == "failure" and not missing and not unchecked:
        # The job failed, and nothing in its report explains why.
        worked = False
    body = _body(missing, unchecked, worked, run_url)

    if worked and result == "success" and not missing:
        comment = f"No dataset is missing any more. See [the run]({run_url})."
        decision = Decision("none" if issue is None else "close", comment=comment)
    elif issue is None:
        decision = Decision("open", body)
    elif _comparable(body) == _comparable(issue):
        decision = Decision("none")
    else:
        # Compare with the stored state, which can be shorter than `missing`.
        decision = Decision("update", body, _changes(last, _state(body), run_url))
    return decision


def _gh(*args: str, text: str | None = None) -> str:
    """Run `gh` and return what it prints.

    Args:
        *args: The arguments of `gh`.
        text: What to send to its standard input.

    Returns:
        The standard output. Errors go to the log of the run.

    Raises:
        subprocess.CalledProcessError: When `gh` fails, so that the job fails.
    """
    done = subprocess.run(
        ["gh", *args], check=True, input=text, stdout=subprocess.PIPE, encoding="utf-8"
    )
    return done.stdout


def publish(report: Path) -> None:
    """Open, update or close the issue.

    Args:
        report: The reduced report. It may be missing, which means that the
            check did not work.
    """
    # `gh issue create --label` fails when the label does not exist.
    _gh(
        "label",
        "create",
        LABEL,
        "--force",
        "--color=D93F0B",
        "--description=The weekly check of our catalogs against the providers",
    )
    found = json.loads(
        _gh("issue", "list", f"--label={LABEL}", "--state=open", "--json=number,body")
    )
    number = str(found[0]["number"]) if found else ""
    issue = (found[0]["body"] or "") if found else None
    decision = decide(
        load_rows(report), os.environ["RESULT"], issue, os.environ["RUN_URL"]
    )
    if decision.action == "open":
        create = ("issue", "create", f"--title={TITLE}", f"--label={LABEL}")
        _gh(*create, f"--assignee={ASSIGNEE}", "--body-file=-", text=decision.body)
    elif decision.action == "update":
        _gh("issue", "edit", number, "--body-file=-", text=decision.body)
        if decision.comment:
            _gh("issue", "comment", number, "--body-file=-", text=decision.comment)
    elif decision.action == "close":
        _gh("issue", "close", number, f"--comment={decision.comment}")
    print(f"drift issue: {decision.action} {number}".rstrip())


def main(argv: list[str]) -> int:
    """Run `reduce` or `publish`.

    Args:
        argv: The command-line arguments after the program name.

    Returns:
        0 when the command ran, also when `reduce` found no usable report and
        wrote no file. 2 on a bad command line.
    """
    code = 0
    if len(argv) == 3 and argv[0] == "reduce":
        rows = load_rows(Path(argv[1]))
        if rows is None:
            print("no usable audit report; the issue will say that the check failed")
        else:
            text = json.dumps(reduce_report(rows), indent=2)
            Path(argv[2]).write_text(text, encoding="utf-8")
    elif len(argv) == 2 and argv[0] == "publish":
        publish(Path(argv[1]))
    else:
        name = Path(__file__).name
        print(f"usage: {name} reduce <audit.json> <drift.json>", file=sys.stderr)
        print(f"       {name} publish <drift.json>", file=sys.stderr)
        code = 2
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
