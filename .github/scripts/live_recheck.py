"""Ask the last good commit whose fault a live test is.

A live test that does not pass says little about the cause. A `404` can mean that
the service is down or that it changed, and a `500` can be our own wrong request.
So the test is run again on the last `main` commit where it passed:

- it does not pass there either - our change did not break it: `server`;
- it passes there, and still not here - our change broke it: `ours`;
- it passes there, and here the second time - a short problem: `recovered`.

A test that never passed, that waited very long for the server, or that could not be
run again gets no verdict, and `assert_tests_ran.py` judges it by its result alone. So
does a failure that `earthlens.testing` marked as ours, such as a rejected key: an
old commit fails on it too, and that would clear us.

Which commit was good, and since when a test has been failing, is kept in one
JSON file that every merge sweep passes on to the next one as an artifact:

    {"<file>::<test>": {"good": "<commit>", "since": "<first bad day>"}}

That file decides which commit runs in a step that holds every service secret. So
`fetch` takes it only from a sweep of this repository's own `main`, and `check`
runs nothing but a full commit hash.

Usage:
    python live_recheck.py fetch <history.json>
    python live_recheck.py check <report.xml> <history.json> <out.json>
        --commit <sha> [--groups "groups: dev, extras: gee"] [--with <package>]
        [--python 3.12]
    python live_recheck.py merge <history.json> <out.json> <lane.json>...
        --commit <sha>
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

#: Results that raise the question whose fault it is.
_IN_DOUBT = frozenset({"failed", "unavailable", "blocked"})

#: A server problem that took longer than this many seconds to show is not looked
#: at again: the second run would wait just as long to say the same.
_LONG_WAIT = 600.0

#: Seconds one test may take in a second run, as in the lane itself. Without it one
#: hanging test would use up the limit of the whole run, and with it the report.
_TEST_LIMIT = 1200

#: The artifact that carries the history, and the file inside it.
_ARTIFACT = "live-history"

#: A full commit hash; a branch name or an option of git is not one.
_COMMIT = re.compile(r"[0-9a-f]{40}")

#: Seconds an old commit may take to install and run its tests.
_OLD_COMMIT_LIMIT = 1800

#: `(commit, tests) -> {test: result}`, leaving out what could not be run.
Runner = Callable[[str, list[str]], dict[str, str]]


def _result(case: ET.Element) -> str:
    """Return the result of a `<testcase>`.

    Args:
        case: One `<testcase>` of a JUnit report.

    Returns:
        str: The live kind when the hooks wrote one, `ours` for a failure that only
            we can repair, otherwise `passed`, `failed` or `skipped`.
    """
    told = {p.get("name"): p.get("value") or "" for p in case.iter("property")}
    if "live_kind" in told:
        found = told["live_kind"]
    elif "live_ours" in told:
        found = "ours"
    elif any(child.tag in ("failure", "error") for child in case):
        found = "failed"
    elif case.find("skipped") is not None:
        found = "skipped"
    else:
        found = "passed"
    return found


def read_outcomes(report: Path) -> dict[str, tuple[str, float]]:
    """Return `{test id: (result, seconds)}` for the live tests of a report.

    Args:
        report: Path to a pytest `--junitxml` report of the current code.

    Returns:
        dict[str, tuple[str, float]]: One entry per test that carries the
            `live_test` property.
    """
    outcomes: dict[str, tuple[str, float]] = {}
    for case in ET.parse(report).getroot().iter("testcase"):
        for prop in case.iter("property"):
            if prop.get("name") == "live_test":
                seconds = float(case.get("time") or 0)
                outcomes[prop.get("value") or ""] = _result(case), seconds
    return outcomes


def results_of(report: Path, tests: list[str]) -> dict[str, str]:
    """Return the results of `tests` in the report of an old commit.

    Matched by module, class and test name, because the hooks of an old commit do
    not write the test id, and the module path depends on where pytest started.

    Args:
        report: Path to a pytest `--junitxml` report.
        tests: The test ids to look for.

    Returns:
        dict[str, str]: The result of each test that the report holds.
    """
    found: dict[str, str] = {}
    cases = list(ET.parse(report).getroot().iter("testcase"))
    for test in tests:
        file, *inner = test.split("::")
        where = "." + ".".join([Path(file).stem, *inner[:-1]])
        for case in cases:
            classname = "." + (case.get("classname") or "")
            if case.get("name") == inner[-1] and classname.endswith(where):
                found[test] = _result(case)
    return found


def _comparable(result: str, seconds: float, good: object) -> bool:
    """Return whether a second look at a test can say something new.

    Args:
        result: The result of the test on the current code.
        seconds: How long it took.
        good: Its last good commit according to the history, or `None`.

    Returns:
        bool: `True` for a result in doubt that did not take very long, or that
            failed, when the history names a full commit hash.
    """
    waited = result != "failed" and seconds > _LONG_WAIT
    known = _COMMIT.fullmatch(str(good)) is not None
    return result in _IN_DOUBT and not waited and known


def judge(
    outcomes: dict[str, tuple[str, float]],
    history: dict[str, dict[str, str]],
    commit: str,
    run: Runner,
) -> dict[str, str]:
    """Return a verdict for every test that can be compared.

    Args:
        outcomes: The result and the duration of each test on the current code.
        history: What earlier sweeps learned about each test.
        commit: The current commit.
        run: Runs tests on a commit.

    Returns:
        dict[str, str]: `server`, `ours` or `recovered` per test. A test without
            an entry could not be compared.
    """
    by_commit: dict[str, list[str]] = {}
    for test, (result, seconds) in outcomes.items():
        good = history.get(test, {}).get("good")
        if good is not None and _comparable(result, seconds, good):
            by_commit.setdefault(good, []).append(test)
    # It passed on this very commit before, so the code is not the cause.
    verdicts = dict.fromkeys(by_commit.pop(commit, []), "server")
    before: dict[str, str] = {}
    for good, tests in by_commit.items():
        before.update(run(good, tests))
    verdicts.update({t: "server" for t, result in before.items() if result != "passed"})
    suspects = [test for test, result in before.items() if result == "passed"]
    again = run(commit, suspects) if suspects else {}
    for test, result in again.items():
        verdicts[test] = "recovered" if result == "passed" else "ours"
    return verdicts


def updated(
    history: dict[str, dict[str, str]], results: dict[str, str], commit: str, today: str
) -> dict[str, dict[str, str]]:
    """Return the history after one more run.

    Args:
        history: What earlier sweeps learned.
        results: The result of each test in this run.
        commit: The commit this run tested.
        today: The date of this run, `YYYY-MM-DD`.

    Returns:
        dict[str, dict[str, str]]: A new history; `history` is not changed.
    """
    new = {test: dict(entry) for test, entry in history.items()}
    for test, result in results.items():
        if result == "passed":
            new[test] = {"good": commit}
        elif result in _IN_DOUBT:
            new.setdefault(test, {}).setdefault("since", today)
    return new


def uv_arguments(groups: str) -> list[str]:
    """Turn the lane table's `groups:` text into `uv run` arguments.

    Args:
        groups: For example `groups: dev, extras: gee,eedai`.

    Returns:
        list[str]: For example `["--group", "dev", "--extra", "gee", ...]`.
    """
    arguments: list[str] = []
    for word, flag in (("groups", "--group"), ("extras", "--extra")):
        match = re.search(rf"{word}:\s*([\w,-]+)", groups)
        names = match[1].strip(",").split(",") if match else []
        for name in names:
            arguments += [flag, name]
    return arguments


def own_main_artifact(artifacts: list[dict[str, Any]]) -> int | None:
    """Return the id of the newest artifact that a sweep of our `main` wrote.

    The branch name alone is not enough: a run of a pull request from a fork
    carries the branch name of the fork, which is usually `main` as well.

    Args:
        artifacts: The `artifacts` list of GitHub's API, newest first.

    Returns:
        int | None: The id, or `None` when there is no such artifact.
    """
    found = None
    for artifact in artifacts:
        run = artifact.get("workflow_run") or {}
        ours = run.get("head_repository_id") == run.get("repository_id")
        if ours and run.get("head_branch") == "main" and not artifact["expired"]:
            found = artifact["id"]
            break
    return found


def _gh(path: str) -> bytes:
    """Return the answer of `gh api <path>`; needs GH_TOKEN with `actions: read`."""
    return subprocess.run(["gh", "api", path], check=True, capture_output=True).stdout


def _fetch(args: argparse.Namespace) -> None:
    """Download the history of the last sweep, or write nothing when there is none."""
    base = f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/artifacts"
    listing = json.loads(_gh(f"{base}?name={_ARTIFACT}&per_page=50"))
    number = own_main_artifact(listing["artifacts"])
    if number is None:
        print("no history yet")
    else:
        with zipfile.ZipFile(io.BytesIO(_gh(f"{base}/{number}/zip"))) as archive:
            content = archive.read(f"{_ARTIFACT}.json")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(content)
        print(f"history from artifact {number}")


def _checkout(commit: str, into: Path) -> Path:
    """Check a commit out next to the current tree and return its directory.

    Args:
        commit: The commit to check out; fetched first, since the lane's own
            clone has no history.
        into: The directory that will hold it.

    Returns:
        Path: The new tree.

    Raises:
        subprocess.CalledProcessError: When git cannot provide the commit.
    """
    tree = into / commit
    subprocess.run(["git", "fetch", "--depth=1", "origin", commit], check=True)
    subprocess.run(
        ["git", "worktree", "add", "--detach", str(tree), commit], check=True
    )
    return tree


def _run_tests(
    commit: str, tests: list[str], *, install: list[str], current: str, scratch: Path
) -> dict[str, str]:
    """Run tests on a commit, with the packages that commit asks for.

    Args:
        commit: The commit to test.
        tests: The paths of the tests.
        install: The `uv run` command that installs the lane's packages.
        current: The commit that is already checked out here.
        scratch: A directory for the report and the other tree.

    Returns:
        dict[str, str]: The result per test. When the commit cannot be run it
            prints why, and returns nothing.
    """
    report = scratch / f"{commit}.xml"
    print(f"::group::Run {len(tests)} test(s) on {commit[:8]}", flush=True)
    try:
        tree = Path.cwd() if commit == current else _checkout(commit, scratch)
        command = [*install, "pytest", *tests, "-m", "e2e", "-v"]
        command += [f"--junitxml={report}", "--timeout", str(_TEST_LIMIT)]
        subprocess.run(command, cwd=tree, timeout=_OLD_COMMIT_LIMIT, check=False)
        found = results_of(report, tests)
    except (subprocess.SubprocessError, OSError, ET.ParseError) as exc:
        print(f"cannot compare with {commit[:8]}: {type(exc).__name__}: {exc}")
        found = {}
    print("::endgroup::", flush=True)
    return found


def _pytest_on(current: str, groups: str, extra: str, python: str) -> Runner:
    """Return a runner that installs a commit with uv and runs its own tests.

    Args:
        current: The commit that is already checked out here.
        groups: The lane's `groups:` text.
        extra: A package to layer on top of the lock, or `""`.
        python: The Python version of the lane. Without it uv takes the newest it
            finds, which may have no wheels for the old lock.

    Returns:
        Runner: `_run_tests` with everything about the lane filled in.
    """
    layered = ["--with", extra] if extra else []
    install = ["uv", "run", "--locked", "--python", python]
    install += [*uv_arguments(groups), *layered]
    scratch = Path(tempfile.mkdtemp(prefix="live-recheck-"))
    return partial(_run_tests, install=install, current=current, scratch=scratch)


def _read_json(path: Path) -> dict[str, dict[str, str]]:
    """Return the object in a JSON file, or `{}` when there is none to read.

    The first sweep has no history yet, and a damaged one must not stop a lane.

    Args:
        path: The file to read.

    Returns:
        dict[str, dict[str, str]]: The parsed object.
    """
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        found = {}
    return found if isinstance(found, dict) else {}


def _check(args: argparse.Namespace) -> None:
    """Write the result, the verdict and the history of each test of a lane."""
    outcomes = read_outcomes(args.report)
    history = _read_json(args.history)
    runner = _pytest_on(args.commit, args.groups, args.extra, args.python)
    verdicts = judge(outcomes, history, args.commit, runner)
    results = {test: result for test, (result, _seconds) in outcomes.items()}
    after = updated(history, results, args.commit, args.today)
    lane: dict[str, dict[str, str]] = {}
    for test, result in results.items():
        lane[test] = {"result": result}
        if test in verdicts:
            lane[test]["verdict"] = verdicts[test]
        if result in _IN_DOUBT:
            lane[test].update(after[test])
    args.out.write_text(json.dumps(lane, indent=1), encoding="utf-8")


def _joined(lanes: list[dict[str, dict[str, str]]]) -> dict[str, str]:
    """Return one result per test from what the lanes of a sweep wrote.

    Two lanes can run the same test, and only one of them may have the package it
    needs. A pass on this commit counts whatever the other lane says, and a skip
    counts only when there is nothing else. A test that passed at the second try
    has passed: its problem is over.

    Args:
        lanes: The output of `check` per lane.

    Returns:
        dict[str, str]: The result per test path.
    """
    joined: dict[str, str] = {}
    for lane in lanes:
        for test, entry in lane.items():
            recovered = entry.get("verdict") == "recovered"
            result = "passed" if recovered else entry["result"]
            known = joined.get(test, "skipped")
            if result == "passed" or known == "skipped":
                joined[test] = result
    return joined


def _merge(args: argparse.Namespace) -> None:
    """Write the history the next sweep starts from."""
    results = _joined([_read_json(lane) for lane in args.lanes])
    history = updated(_read_json(args.history), results, args.commit, args.today)
    args.out.write_text(json.dumps(history, indent=1, sort_keys=True), encoding="utf-8")
    print(f"{len(results)} result(s) added, {len(history)} test(s) known")


def main(argv: list[str]) -> int:
    """Run one of the three commands.

    Args:
        argv: Command-line arguments after the program name.

    Returns:
        int: 0; the verdicts are data for `assert_tests_ran.py`, not an exit code.
    """
    today = dt.datetime.now(dt.UTC).date().isoformat()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(required=True)
    fetch = commands.add_parser("fetch", help="download the history of the last sweep")
    fetch.add_argument("out", type=Path)
    fetch.set_defaults(command=_fetch)
    check = commands.add_parser("check", help="judge the live tests of one lane")
    check.add_argument("report", type=Path)
    check.add_argument("history", type=Path)
    check.add_argument("out", type=Path)
    check.add_argument("--groups", default="groups: dev")
    check.add_argument("--with", dest="extra", default="")
    check.add_argument("--python", default="3.12")
    check.set_defaults(command=_check)
    merge = commands.add_parser("merge", help="add the lanes of a sweep to the history")
    merge.add_argument("history", type=Path)
    merge.add_argument("out", type=Path)
    merge.add_argument("lanes", type=Path, nargs="*")
    merge.set_defaults(command=_merge)
    for command in (check, merge):
        command.add_argument("--commit", required=True)
        command.add_argument("--today", default=today)
    args = parser.parse_args(argv)
    args.command(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
