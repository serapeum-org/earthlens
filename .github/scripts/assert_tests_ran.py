"""Judge a live lane: warn about outside servers, fail on what is ours to fix.

pytest gives every live test its real result (`earthlens.testing._live`) and
writes the ones that name a problem to the JUnit report, as the `live_kind` and
`live_reason` properties. This script turns them into something a person sees:

- `unavailable` / `blocked` - an outside server is the cause. One warning
  annotation per server problem, a row in the run summary, and a green lane.
- `no credentials` - ours to fix, so the lane fails, unless the backend is
  declared in `_NO_CREDENTIALS_EXPECTED` with a reason. Then it warns.

It also fails a lane, or a backend inside a shared lane, that contributed only
*skips*. A lane where every test skips looks exactly like one where everything
passed; that is how four live lanes ran zero tests for an unknown number of
weeks while reporting success (#1133).

The workflow runs it after every live pytest run that wrote a report, whatever
pytest's exit code was: the warnings matter just as much beside a real failure.

A test that simply failed keeps the lane red, unless `live_recheck.py` found that
the last good commit cannot pass it either: then the server is the cause.

Usage:
    python .github/scripts/assert_tests_ran.py <report.xml> <lane-name> [-]

With `-` it reads the output of `live_recheck.py check` from standard input.

Exits 0 when nothing is ours to fix, and when the report is missing, truncated,
or holds no tests at all - "collected nothing" is pytest's exit code 5, which
the caller has already decided about. Exits 1 for an undeclared missing
credential, a failure of ours, or a backend that contributed only skips. Exits 2
on a bad command line.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NamedTuple

#: Backends whose credentials this repository cannot or will not hold, with the
#: reason. Their tests still show `NO CREDENTIALS` in every run. Keep this list
#: short and evidenced - an entry here is a backend nobody is testing.
_NO_CREDENTIALS_EXPECTED = {
    "wdpa": "WDPA_TOKEN not issued yet (awaiting UNEP-WCMC approval)",
    "mswep": "the GloH2O share is granted per person; CI cannot hold one",
    "airnow": "AIRNOW_API_KEY has never been issued for this repository",
    "s3": "the requester-pays buckets bill the caller for every read",
}

#: The result a missing key gets. Must stay in step with
#: `earthlens.testing._live._NO_CREDENTIALS`; not imported, so this script needs
#: nothing but the standard library.
_NO_CREDENTIALS = "no credentials"


#: The result of a test that is ours to fix.
_FAILED = "failed"

#: What `live_recheck.py` found, as the end of a sentence about the test.
_VERDICTS = {
    "server": "the last good commit {good} does not pass it either",
    "recovered": "it passed on the second try",
    "ours": "the last good commit {good} still passes it, so a change since then broke it",
}


class LiveResult(NamedTuple):
    """One live test that did not pass, and what is known about the cause."""

    backend: str
    test: str
    kind: str
    reason: str
    days: int | None = None


def _backend(classname: str) -> str:
    """Return the backend directory a test belongs to, or `""` for none.

    pytest's `classname` is the dotted path of the test's module, plus the
    class when there is one. Its prefix depends on how the lane invoked
    pytest, and both forms occur in this repository:

        tests.cmems.test_cmems_e2e.TestLive              (a package-scoped lane)
        libs.providers.imagery.tests.gee.test_auth       (a marker-only lane)

    so the search starts at the last `tests` segment. What follows is
    `<backend>/<module>` plus an optional class; a module sitting directly
    under `tests/` has no backend and groups at lane level instead.

    A backend directory is not identified by its name: `test_ecmwf/` is a
    backend even though it is spelled like a module. Position decides it -
    anything before the module segment is the directory.

    Args:
        classname: A `<testcase>` element's `classname`, or its `name` when
            `classname` is empty - a collection-level skip carries the same
            dotted module path there instead.

    Returns:
        str: The backend directory name, or `""` when the test has none.
    """
    parts = classname.split(".")
    if "tests" not in parts:
        return ""
    parts = parts[len(parts) - 1 - parts[::-1].index("tests") + 1 :]
    # Drop a trailing class name. A test module is always `test_*`; anything
    # else in the final position is the class the test lives on.
    if parts and not parts[-1].startswith("test_"):
        parts = parts[:-1]
    # What remains is `<backend>/<module>`, or just `<module>` when the test
    # sits directly under `tests/`.
    return parts[0] if len(parts) >= 2 else ""


def _per_backend(report: Path) -> dict[str, tuple[int, int]]:
    """Return `{backend: (executed, skipped)}` for every backend in the report.

    A lane usually holds several backends, so a lane-level count hides a
    backend that contributed nothing: CMEMS's three tests sat inside a
    nineteen-test ocean lane, and the sixteen that passed kept the lane green
    for months. Grouping restores the granularity the problem actually has.

    Tests sitting directly under `tests/` belong to no backend and collect
    under the `""` key, which the caller skips. An xfail counts as executed.

    Args:
        report: Path to a pytest `--junitxml` report.

    Returns:
        dict[str, tuple[int, int]]: Executed and skipped counts per backend,
            keyed by backend directory name.
    """
    suites = _suites(report)
    counts: dict[str, list[int]] = {}
    for suite in suites:
        for case in suite.iter("testcase"):
            marker = case.find("skipped")
            is_skip = marker is not None and marker.get("type") != "pytest.xfail"
            # A collection-level skip - `pytest.importorskip` at module scope,
            # say - has an empty `classname` and carries the module path in
            # `name` instead, so it would otherwise land in the lane-level
            # bucket and be invisible per backend. That is precisely the shape
            # an uninstalled optional extra produces.
            where = case.get("classname") or case.get("name") or ""
            slot = counts.setdefault(_backend(where), [0, 0])
            slot[1 if is_skip else 0] += 1
    return {name: (ran, skipped) for name, (ran, skipped) in counts.items()}


def _suites(report: Path) -> list[ET.Element]:
    """Return every `<testsuite>` of a report, wrapped or bare.

    Args:
        report: Path to a pytest `--junitxml` report.

    Returns:
        list[ET.Element]: The suite elements.
    """
    root = ET.parse(report).getroot()
    return [root] if root.tag == "testsuite" else root.findall("testsuite")


def _with_verdict(kind: str, reason: str, check: dict[str, str]) -> tuple[str, str]:
    """Let the last good commit correct what the error alone suggests.

    A failure the old commit shares is the server's. An "outage" it does not share
    is ours: a wrong request can be answered with a 500.

    Args:
        kind: The result of the test.
        reason: Its one-line reason.
        check: What `live_recheck.py` found about the test, or `{}`.

    Returns:
        tuple[str, str]: The corrected result, and the reason with the finding.
    """
    verdict = check.get("verdict")
    if verdict is not None:
        found = _VERDICTS[verdict].format(good=check.get("good", "")[:8])
        reason = f"{reason} - {found}"
        if verdict == "ours":
            kind = _FAILED
        elif kind == _FAILED:
            kind = "unavailable"
    return kind, reason


def _live_result(
    case: ET.Element,
    problem: ET.Element,
    checked: dict[str, dict[str, str]],
    today: dt.date,
) -> LiveResult:
    """Return what is known about one test that did not pass.

    Args:
        case: Its `<testcase>` in a JUnit report.
        problem: The `<failure>` or `<error>` in it.
        checked: What `live_recheck.py` found per test, or `{}`.
        today: The current date, to count the days since the first failure.

    Returns:
        LiveResult: The result with its cause, as far as known.
    """
    told = {p.get("name"): p.get("value") or "" for p in case.iter("property")}
    check = checked.get(told.get("live_test", ""), {})
    message = (problem.get("message") or "").strip().partition("\n")[0]
    kind, reason = _with_verdict(
        told.get("live_kind", _FAILED), told.get("live_reason", message), check
    )
    since = check.get("since")
    return LiveResult(
        backend=_backend(case.get("classname") or ""),
        test=case.get("name") or "",
        kind=kind,
        reason=reason,
        days=(today - dt.date.fromisoformat(since)).days + 1 if since else None,
    )


def _live_results(
    report: Path, checked: dict[str, dict[str, str]], today: dt.date
) -> list[LiveResult]:
    """Return the tests that did not pass, in report order.

    Args:
        report: Path to a pytest `--junitxml` report.
        checked: What `live_recheck.py` found per test, or `{}`.
        today: The current date, to count the days since the first failure.

    Returns:
        list[LiveResult]: One entry per test.
    """
    found: list[LiveResult] = []
    for suite in _suites(report):
        for case in suite.iter("testcase"):
            problem = next((c for c in case if c.tag in ("failure", "error")), None)
            if problem is not None:
                found.append(_live_result(case, problem, checked, today))
    return found


def _escaped(text: str) -> str:
    """Escape text for a GitHub workflow command, which ends at a line break."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _undeclared(results: list[LiveResult]) -> list[str]:
    """Return the backends missing a credential nobody declared, sorted.

    Args:
        results: The live results of one lane.

    Returns:
        list[str]: Backend names, each once.
    """
    return sorted(
        {
            r.backend
            for r in results
            if r.kind == _NO_CREDENTIALS and r.backend not in _NO_CREDENTIALS_EXPECTED
        }
    )


def _announce(results: list[LiveResult]) -> None:
    """Print one annotation per backend and kind of problem.

    GitHub shows ten annotations of a level per step, so tests that share a
    backend and a kind share one line, with the number of tests and the first
    reason. The run summary lists every test.

    Args:
        results: The live results of one lane.
    """
    undeclared = _undeclared(results)
    groups: dict[tuple[str, str], list[LiveResult]] = {}
    for result in results:
        groups.setdefault((result.backend, result.kind), []).append(result)
    for (backend, kind), members in groups.items():
        no_key = kind == _NO_CREDENTIALS and backend in undeclared
        level = "error" if no_key or kind == _FAILED else "warning"
        advice = (
            " - supply the credential, or declare the backend in "
            "_NO_CREDENTIALS_EXPECTED with a reason"
            if no_key
            else ""
        )
        days = max((m.days for m in members if m.days is not None), default=None)
        lasting = f", day {days}" if days is not None else ""
        print(
            f"::{level} title={kind.upper()} ({backend})::{len(members)} test(s)"
            f"{lasting}, first {members[0].test}: {_escaped(members[0].reason)}{advice}"
        )


def _write_summary(results: list[LiveResult], lane: str) -> None:
    """Append every live result to the run summary, when GitHub provides one.

    Args:
        results: The live results of one lane.
        lane: The lane name, used as the heading.
    """
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if not target or not results:
        return
    rows = [
        f"| {r.kind.upper()} | {r.backend} | `{r.test}` | {r.days or ''} "
        f"| {r.reason.replace('|', '/')} |"
        for r in results
    ]
    table = [
        f"### {lane}: live tests that did not pass",
        "",
        "| Result | Backend | Test | Day | Reason |",
        "|---|---|---|---|---|",
        *rows,
        "",
    ]
    with open(target, "a", encoding="utf-8") as handle:
        handle.write("\n".join(table) + "\n")


def _totals(report: Path) -> tuple[int, int]:
    """Return `(collected, skipped)` summed over every `<testsuite>`.

    `collected` reads the suite `tests` attribute, but `skipped` is counted
    from the `<testcase>` elements so an xfail is not mistaken for a skip; a
    summary-only report with no `<testcase>` elements falls back to the suite
    attribute, the only signal it carries.

    Args:
        report: Path to a pytest `--junitxml` report.

    Returns:
        tuple[int, int]: Total tests collected, and total skipped excluding
            xfails.
    """
    suites = _suites(report)
    collected = sum(int(s.get("tests", 0)) for s in suites)

    # Count skips from the per-testcase elements rather than the suite
    # attribute. pytest records an expected failure as
    # `<skipped type="pytest.xfail">` and folds it into the suite's `skipped`
    # count, but an xfail *ran* - treating it as a skip would fail a lane that
    # executed everything it had, and tell it to supply credentials it does
    # not need.
    skipped = 0
    saw_cases = False
    for suite in suites:
        for case in suite.iter("testcase"):
            saw_cases = True
            marker = case.find("skipped")
            if marker is not None and marker.get("type") != "pytest.xfail":
                skipped += 1
    if not saw_cases:
        # A summary-only report (no <testcase> elements) leaves the attribute
        # as the only signal available.
        skipped = sum(int(s.get("skipped", 0)) for s in suites)
    return collected, skipped


def _silent_backends(report: Path) -> list[str]:
    """Return the backends that contributed only skips, sorted.

    Args:
        report: Path to a pytest `--junitxml` report.

    Returns:
        list[str]: Backend names; tests without a backend are not named.
    """
    return sorted(
        name
        for name, (ran, skipped) in _per_backend(report).items()
        if name and ran == 0 and skipped > 0
    )


def _read_checked(text: str) -> dict[str, dict[str, str]]:
    """Return what `live_recheck.py` wrote, or `{}` when it wrote nothing usable.

    The check is an extra: without it a test is judged by its result alone.

    Args:
        text: The content of its output file.

    Returns:
        dict[str, dict[str, str]]: The findings per test path.
    """
    try:
        found = json.loads(text)
    except ValueError:
        found = {}
    return found if isinstance(found, dict) else {}


def _judge(report: Path, lane: str, checked: dict[str, dict[str, str]]) -> int:
    """Print the verdict on one readable report and return the exit code.

    Args:
        report: Path to a pytest `--junitxml` report.
        lane: The lane name, for the messages.
        checked: What `live_recheck.py` found per test, or `{}`.

    Returns:
        int: 1 when something is ours to fix, 0 otherwise.
    """
    collected, skipped = _totals(report)
    today = dt.datetime.now(dt.UTC).date()
    results = _live_results(report, checked, today)
    _announce(results)
    _write_summary(results, lane)
    failed = any(result.kind == _FAILED for result in results)
    code = 1 if failed or _undeclared(results) else 0
    executed = collected - skipped
    if collected == 0:
        print(f"{lane}: no tests collected; the exit-5 rule governs this case")
    elif executed == 0:
        print(
            f"::error::{lane}: all {collected} collected test(s) skipped - this lane "
            f"exercised nothing and would otherwise report success.",
        )
        code = 1
    else:
        print(
            f"{lane}: {executed} of {collected} test(s) executed, "
            f"{len(results)} did not pass"
        )
        # A lane-level count only notices a *wholly* dead lane. A backend that
        # went quiet inside a shared lane stays hidden behind its neighbours,
        # which is exactly how CMEMS went unexercised. Check each separately.
        for name in _silent_backends(report):
            print(
                f"::error::{lane}: backend '{name}' contributed only skips - it "
                f"exercised nothing while the rest of the lane ran."
            )
            code = 1
    return code


def _judge_file(report: Path, lane: str, checked: dict[str, dict[str, str]]) -> int:
    """Judge a report that may be missing or cut off, and return the exit code.

    Args:
        report: Path to a pytest `--junitxml` report.
        lane: The lane name, for the messages.
        checked: What `live_recheck.py` found per test, or `{}`.

    Returns:
        int: The code of `_judge`, or 0 when there is no complete report.
    """
    code = 0
    if not report.is_file():
        # pytest died before writing one; its exit code carries the failure.
        print(f"{lane}: no junit report at {report}; nothing to assert")
    else:
        try:
            code = _judge(report, lane, checked)
        except ET.ParseError as exc:
            # pytest killed mid-write leaves a truncated report. That is the
            # timeout's failure, and pytest's own exit code already carries it.
            print(
                f"{lane}: junit report at {report} is incomplete ({exc}); "
                f"nothing to assert"
            )
    return code


def main(argv: list[str]) -> int:
    """Check the report and explain the verdict on stdout.

    Args:
        argv: Command-line arguments after the program name: the report path,
            the lane name used in the messages, and optionally `-` to read the
            output of `live_recheck.py check` from standard input.

    Returns:
        int: 0 when nothing is ours to fix, or when there is no complete report
            to judge; 1 for a failure of ours, a missing credential nobody
            declared, or a backend that contributed only skips; 2 for any other
            arguments.
    """
    if len(argv) not in (2, 3) or argv[2:] not in ([], ["-"]):
        print(
            f"usage: {Path(__file__).name} <report.xml> <lane-name> [-]",
            file=sys.stderr,
        )
        code = 2
    else:
        checked = _read_checked(sys.stdin.read()) if len(argv) == 3 else {}
        code = _judge_file(Path(argv[0]), argv[1], checked)
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
