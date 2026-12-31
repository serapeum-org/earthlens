"""Tests for the check of a failing live test against its last good commit (#1520)."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[3] / ".github" / "scripts"

pytestmark = pytest.mark.skipif(
    not (_SCRIPTS / "live_recheck.py").is_file(),
    reason=f"workflow helper not present in {_SCRIPTS}",
)

_GOOD = "a" * 40
_HEAD = "f" * 40
_TEST = "libs/providers/hazards/tests/nsi/test_e2e.py::test_fips"
#: What `groups: dev, extras: gee` and a layered package become.
_LANE_ARGUMENTS = ["--group", "dev", "--extra", "gee", "--with", "pyrosm"]
_OTHER = "libs/providers/hazards/tests/jrc/test_jrc_e2e.py::TestEfhm::test_depth[10]"


@pytest.fixture(scope="module")
def recheck():
    """The loaded script; its sibling is importable only from its own directory."""
    sys.path.insert(0, str(_SCRIPTS))
    try:
        spec = importlib.util.spec_from_file_location(
            "live_recheck", _SCRIPTS / "live_recheck.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.path.remove(str(_SCRIPTS))


def _report(path: Path, *cases: tuple[str, str, str]) -> Path:
    """Write a report of `(test id, result, reason)` cases, as the hooks do."""
    body = ""
    for test, result, reason in cases:
        file, *rest = test.split("::")
        where = file.removesuffix(".py").replace("/", ".")
        classname = ".".join([where, *rest[:-1]])
        props = f'<property name="live_test" value="{test}"/>'
        if result in ("unavailable", "blocked", "no credentials"):
            props += (
                f'<property name="live_kind" value="{result}"/>'
                f'<property name="live_reason" value="{reason}"/>'
            )
        inner = {
            "passed": "",
            "skipped": '<skipped type="pytest.skip" message="m"/>',
        }.get(result, f'<failure message="{reason}"/>')
        body += (
            f'<testcase classname="{classname}" name="{rest[-1]}" time="1.5">'
            f"<properties>{props}</properties>{inner}</testcase>"
        )
    path.write_text(
        f'<testsuites><testsuite tests="{len(cases)}">{body}</testsuite></testsuites>',
        encoding="utf-8",
    )
    return path


class _Runs:
    """Stand in for pytest on a commit: canned results, and a record of the calls."""

    def __init__(self, results: dict[str, dict[str, str]]) -> None:
        self.results = results
        self.calls: list[tuple[str, list[str]]] = []

    def __call__(self, commit: str, tests: list[str]) -> dict[str, str]:
        """Return the prepared results of `tests` on `commit`."""
        self.calls.append((commit, tests))
        known = self.results.get(commit, {})
        return {test: known[test] for test in tests if test in known}


class TestReadOutcomes:
    """What the report says about each live test."""

    def test_every_result_is_read(self, recheck, tmp_path):
        """A result is the live kind when there is one, else pytest's own."""
        report = _report(
            tmp_path / "r.xml",
            (_TEST, "failed", "404 Client Error"),
            (_OTHER, "unavailable", "JRC is down"),
        )
        assert recheck.read_outcomes(report) == {
            _TEST: ("failed", 1.5),
            _OTHER: ("unavailable", 1.5),
        }

    def test_what_only_we_can_repair_keeps_its_own_result(self, recheck, tmp_path):
        """A rejected key fails on every commit, so comparing would clear us."""
        report = _report(tmp_path / "r.xml", (_TEST, "failed", "bad password"))
        marked = report.read_text(encoding="utf-8").replace(
            "</properties>", '<property name="live_ours" value="yes"/></properties>'
        )
        report.write_text(marked, encoding="utf-8")
        outcomes = recheck.read_outcomes(report)
        assert outcomes == {_TEST: ("ours", 1.5)}
        runs = _Runs({_GOOD: {_TEST: "failed"}})
        history = {_TEST: {"good": _GOOD, "since": "2026-12-25"}}
        assert recheck.judge(outcomes, history, _HEAD, runs) == {}
        assert runs.calls == []
        assert recheck.updated(history, {_TEST: "ours"}, _HEAD, "x") == history

    def test_an_older_report_is_matched_by_name(self, recheck, tmp_path):
        """The hooks of an old commit do not write the test id yet."""
        report = _report(tmp_path / "r.xml", (_OTHER, "passed", ""))
        old = report.read_text(encoding="utf-8").replace("live_test", "unknown")
        report.write_text(old.replace("libs.providers.hazards.", ""), encoding="utf-8")
        assert recheck.results_of(report, [_OTHER, _TEST]) == {_OTHER: "passed"}

    def test_a_skip_of_an_old_commit_is_not_a_pass(self, recheck, tmp_path):
        """Commits from before #1520 skipped a test that met an outage."""
        report = _report(tmp_path / "r.xml", (_TEST, "skipped", ""))
        assert recheck.results_of(report, [_TEST]) == {_TEST: "skipped"}


class TestVerdict:
    """The four cases of the table in `docs/testing-rules.md`."""

    @pytest.mark.parametrize("now", ["failed", "unavailable", "blocked"])
    def test_failing_on_both_commits_is_the_server(self, recheck, now):
        """Our change cannot have broken what the old code cannot do either."""
        runs = _Runs({_GOOD: {_TEST: "failed"}})
        found = recheck.judge(
            {_TEST: (now, 1.0)}, {_TEST: {"good": _GOOD}}, _HEAD, runs
        )
        assert found[_TEST] == "server"
        assert runs.calls == [(_GOOD, [_TEST])], "no second run is needed"

    @pytest.mark.parametrize("now", ["failed", "unavailable", "blocked"])
    def test_failing_only_now_is_ours(self, recheck, now):
        """Also when the server answered 500 to a wrong request of ours."""
        runs = _Runs({_GOOD: {_TEST: "passed"}, _HEAD: {_TEST: now}})
        found = recheck.judge(
            {_TEST: (now, 1.0)}, {_TEST: {"good": _GOOD}}, _HEAD, runs
        )
        assert found[_TEST] == "ours"

    def test_passing_the_second_time_is_a_short_problem(self, recheck):
        """The server recovered while we were checking."""
        runs = _Runs({_GOOD: {_TEST: "passed"}, _HEAD: {_TEST: "passed"}})
        found = recheck.judge(
            {_TEST: ("failed", 1.0)}, {_TEST: {"good": _GOOD}}, _HEAD, runs
        )
        assert found[_TEST] == "recovered"

    def test_without_a_good_commit_nothing_is_run(self, recheck):
        """A test that never passed cannot be compared, so its result stands."""
        runs = _Runs({})
        assert recheck.judge({_TEST: ("failed", 1.0)}, {}, _HEAD, runs) == {}
        assert runs.calls == []

    def test_a_check_that_could_not_run_decides_nothing(self, recheck):
        """The old commit did not install, or does not have the test."""
        runs = _Runs({_GOOD: {}})
        found = recheck.judge(
            {_TEST: ("failed", 1.0)}, {_TEST: {"good": _GOOD}}, _HEAD, runs
        )
        assert found == {}

    def test_a_second_try_that_could_not_run_decides_nothing(self, recheck):
        """Stopped before it answered, so there is nothing to blame us for."""
        runs = _Runs({_GOOD: {_TEST: "passed"}, _HEAD: {}})
        found = recheck.judge(
            {_TEST: ("unavailable", 1.0)}, {_TEST: {"good": _GOOD}}, _HEAD, runs
        )
        assert found == {}

    def test_the_same_commit_is_not_compared_with_itself(self, recheck):
        """It passed on this very commit before, so the code is not the cause."""
        runs = _Runs({})
        found = recheck.judge(
            {_TEST: ("failed", 1.0)}, {_TEST: {"good": _HEAD}}, _HEAD, runs
        )
        assert found[_TEST] == "server"
        assert runs.calls == []

    @pytest.mark.parametrize("now", ["passed", "skipped", "no credentials"])
    def test_other_results_need_no_check(self, recheck, now):
        """Only a failure or a server problem raises the question."""
        runs = _Runs({_GOOD: {_TEST: "passed"}})
        history = {_TEST: {"good": _GOOD}}
        assert recheck.judge({_TEST: (now, 1.0)}, history, _HEAD, runs) == {}

    @pytest.mark.parametrize(
        "now, seconds, compared",
        [
            ("unavailable", 1200.0, False),
            ("blocked", 905.0, False),
            ("blocked", 30.0, True),
            ("failed", 1240.0, True),
        ],
    )
    def test_a_long_wait_is_not_repeated(self, recheck, now, seconds, compared):
        """It would tell the same; a failure is worth the time, whatever it took."""
        runs = _Runs({_GOOD: {_TEST: "failed"}})
        history = {_TEST: {"good": _GOOD}}
        found = recheck.judge({_TEST: (now, seconds)}, history, _HEAD, runs)
        assert found == ({_TEST: "server"} if compared else {})
        assert bool(runs.calls) is compared

    def test_tests_of_one_commit_share_a_run(self, recheck):
        """Installing an old commit once is enough."""
        runs = _Runs({_GOOD: {_TEST: "failed", _OTHER: "failed"}})
        now = {_TEST: ("failed", 1.0), _OTHER: ("blocked", 1.0)}
        history = {_TEST: {"good": _GOOD}, _OTHER: {"good": _GOOD}}
        assert set(recheck.judge(now, history, _HEAD, runs).values()) == {"server"}
        assert len(runs.calls) == 1


class TestHistory:
    """What one run teaches the next."""

    def test_a_pass_becomes_the_good_commit(self, recheck):
        """And it ends the count of days."""
        old = {_TEST: {"good": _GOOD, "since": "2026-12-25"}}
        new = recheck.updated(old, {_TEST: "passed"}, _HEAD, "2026-12-31")
        assert new == {_TEST: {"good": _HEAD}}

    def test_the_first_bad_day_is_kept(self, recheck):
        """The count starts at the first failure, not at the last pass."""
        first = recheck.updated(
            {_TEST: {"good": _GOOD}}, {_TEST: "failed"}, _HEAD, "2026-12-25"
        )
        later = recheck.updated(first, {_TEST: "unavailable"}, _HEAD, "2026-12-31")
        assert later == {_TEST: {"good": _GOOD, "since": "2026-12-25"}}

    @pytest.mark.parametrize("result", ["skipped", "no credentials"])
    def test_a_test_that_did_not_run_teaches_nothing(self, recheck, result):
        """Its entry stays as it was, and an unknown test gets none."""
        old = {_TEST: {"good": _GOOD}}
        assert recheck.updated(old, {_TEST: result, _OTHER: result}, _HEAD, "x") == old


def _artifact(number: int, **changes: object) -> dict[str, object]:
    """One entry of GitHub's artifact list, by default from a sweep of `main`."""
    run = {"head_branch": "main", "repository_id": 1, "head_repository_id": 1}
    run.update({key: changes.pop(key) for key in tuple(changes) if key in run})
    return {"id": number, "expired": False, "workflow_run": run, **changes}


class TestOwnMainArtifact:
    """The history names a commit that runs with every secret, so its origin counts."""

    def test_the_newest_sweep_of_main_is_taken(self, recheck):
        """GitHub lists the newest first."""
        assert recheck.own_main_artifact([_artifact(9), _artifact(8)]) == 9

    @pytest.mark.parametrize(
        "changes",
        [
            {"head_repository_id": 2},
            {"head_branch": "feature"},
            {"expired": True},
            {"workflow_run": None},
        ],
        ids=["fork-main", "other-branch", "expired", "no-run"],
    )
    def test_anything_else_is_passed_over(self, recheck, changes):
        """Above all a fork's own `main`, which has the same branch name."""
        assert recheck.own_main_artifact([_artifact(9, **changes)]) is None
        assert recheck.own_main_artifact([_artifact(9, **changes), _artifact(8)]) == 8

    @pytest.mark.parametrize("good", ["main", "--upload-pack=x", "f" * 39, "", 7])
    def test_only_a_full_commit_hash_is_run(self, recheck, good):
        """Whatever else stands in the history never reaches git."""
        runs = _Runs({good: {_TEST: "failed"}})
        history = {_TEST: {"good": good}}
        assert recheck.judge({_TEST: ("failed", 1.0)}, history, _HEAD, runs) == {}
        assert runs.calls == []


class TestFetch:
    """Downloading the history of the last sweep."""

    @pytest.fixture
    def github(self, recheck, monkeypatch):
        """Answers of `gh api` by the end of the address."""
        answers: dict[str, bytes] = {}
        monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
        monkeypatch.setattr(
            recheck,
            "_gh",
            lambda path: next(v for k, v in answers.items() if path.endswith(k)),
        )
        return answers

    def test_the_file_is_unpacked(self, recheck, github, tmp_path):
        """Only the one file we expect is taken out of the archive."""
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as archive:
            archive.writestr("live-history.json", '{"a": {"good": "b"}}')
            archive.writestr("../escape.txt", "x")
        github["per_page=50"] = json.dumps({"artifacts": [_artifact(9)]}).encode()
        github["/9/zip"] = packed.getvalue()
        out = tmp_path / "in" / "h.json"
        assert recheck.main(["fetch", str(out)]) == 0
        assert json.loads(out.read_text(encoding="utf-8")) == {"a": {"good": "b"}}
        assert [p.name for p in tmp_path.rglob("*") if p.is_file()] == ["h.json"]

    def test_without_a_history_there_is_no_file(
        self, recheck, github, tmp_path, capsys
    ):
        """The first sweep has nothing to read."""
        github["per_page=50"] = b'{"artifacts": []}'
        assert recheck.main(["fetch", str(tmp_path / "h.json")]) == 0
        assert "no history yet" in capsys.readouterr().out
        assert list(tmp_path.iterdir()) == []


class TestCommandLine:
    """The two commands the workflow calls."""

    def test_check_writes_what_the_job_check_reads(
        self, recheck, tmp_path, monkeypatch
    ):
        """Result, verdict, good commit and first bad day, per test."""
        report = _report(
            tmp_path / "r.xml", (_TEST, "failed", "404"), (_OTHER, "passed", "")
        )
        history = tmp_path / "h.json"
        history.write_text(
            json.dumps({_TEST: {"good": _GOOD, "since": "2026-12-25"}}),
            encoding="utf-8",
        )
        runs = _Runs({_GOOD: {_TEST: "failed"}})
        monkeypatch.setattr(recheck, "_pytest_on", lambda *args: runs)
        out = tmp_path / "out.json"
        argv = ["check", str(report), str(history), str(out), "--commit", _HEAD]
        assert recheck.main([*argv, "--today", "2026-12-31"]) == 0
        assert json.loads(out.read_text(encoding="utf-8")) == {
            _TEST: {
                "result": "failed",
                "verdict": "server",
                "good": _GOOD,
                "since": "2026-12-25",
            },
            _OTHER: {"result": "passed"},
        }

    @pytest.mark.parametrize("content", [None, "", "not json"])
    def test_a_missing_history_is_an_empty_one(self, recheck, tmp_path, content):
        """The very first run has none, and a broken one must not stop a lane."""
        report = _report(tmp_path / "r.xml", (_TEST, "failed", "404"))
        history = tmp_path / "h.json"
        if content is not None:
            history.write_text(content, encoding="utf-8")
        out = tmp_path / "out.json"
        argv = ["check", str(report), str(history), str(out), "--commit", _HEAD]
        assert recheck.main([*argv, "--today", "2026-12-31"]) == 0
        entry = json.loads(out.read_text(encoding="utf-8"))[_TEST]
        assert entry == {"result": "failed", "since": "2026-12-31"}

    def test_merge_joins_the_lanes(self, recheck, tmp_path):
        """One file for the next run, whatever the number of lanes."""
        history = tmp_path / "h.json"
        history.write_text(json.dumps({_TEST: {"good": _GOOD}}), encoding="utf-8")
        for name, test, result in (("a", _TEST, "failed"), ("b", _OTHER, "passed")):
            (tmp_path / f"{name}.json").write_text(
                json.dumps({test: {"result": result}}), encoding="utf-8"
            )
        out = tmp_path / "new.json"
        argv = ["merge", str(history), str(out)]
        lanes = [str(tmp_path / "a.json"), str(tmp_path / "b.json")]
        argv += [*lanes, "--commit", _HEAD, "--today", "2026-12-31"]
        assert recheck.main(argv) == 0
        assert json.loads(out.read_text(encoding="utf-8")) == {
            _TEST: {"good": _GOOD, "since": "2026-12-31"},
            _OTHER: {"good": _HEAD},
        }

    @pytest.mark.parametrize(
        "lanes, expected",
        [
            # One lane installs the package of the test, the other skips it.
            ([{"result": "passed"}, {"result": "skipped"}], {"good": _HEAD}),
            ([{"result": "skipped"}, {"result": "passed"}], {"good": _HEAD}),
            ([{"result": "failed"}, {"result": "passed"}], {"good": _HEAD}),
            (
                [{"result": "unavailable"}, {"result": "skipped"}],
                {"good": _GOOD, "since": "2026-12-31"},
            ),
            ([{"result": "skipped"}, {"result": "skipped"}], {"good": _GOOD}),
            # It passed at the second try, so the problem is over.
            ([{"result": "failed", "verdict": "recovered"}], {"good": _HEAD}),
            (
                [{"result": "failed", "verdict": "ours"}],
                {"good": _GOOD, "since": "2026-12-31"},
            ),
        ],
    )
    def test_merge_keeps_the_best_result(self, recheck, tmp_path, lanes, expected):
        """A pass on this commit counts, whatever another lane or try said."""
        history = tmp_path / "h.json"
        history.write_text(json.dumps({_TEST: {"good": _GOOD}}), encoding="utf-8")
        files = [tmp_path / f"{number}.json" for number in range(len(lanes))]
        for path, entry in zip(files, lanes):
            path.write_text(json.dumps({_TEST: entry}), encoding="utf-8")
        out = tmp_path / "new.json"
        argv = ["merge", str(history), str(out), *map(str, files)]
        assert recheck.main([*argv, "--commit", _HEAD, "--today", "2026-12-31"]) == 0
        assert json.loads(out.read_text(encoding="utf-8")) == {_TEST: expected}


class _Commands:
    """Stand in for `subprocess.run`: record each command, and write a report."""

    def __init__(self, result: str | None) -> None:
        self.result = result
        self.seen: list[tuple[list[str], object]] = []

    def __call__(self, command, **kwargs):
        """Record the call; a pytest command also leaves its report behind."""
        self.seen.append((command, kwargs.get("cwd")))
        if command[0] == "uv" and self.result is not None:
            target = next(a for a in command if a.startswith("--junitxml="))
            _report(Path(target.partition("=")[2]), (_TEST, self.result, "x"))


class TestRunningACommit:
    """How a commit is fetched, installed and tested."""

    def test_an_old_commit_runs_in_its_own_tree(self, recheck, monkeypatch):
        """Fetched by hash, checked out beside us, installed from its own lock."""
        commands = _Commands("passed")
        monkeypatch.setattr(recheck.subprocess, "run", commands)
        run = recheck._pytest_on(_HEAD, "groups: dev, extras: gee", "pyrosm", "3.12")
        assert run(_GOOD, [_TEST]) == {_TEST: "passed"}
        (fetch, _), (add, _), (test, tree) = commands.seen
        assert fetch == ["git", "fetch", "--depth=1", "origin", _GOOD]
        assert add[:4] == ["git", "worktree", "add", "--detach"]
        assert add[-1] == _GOOD
        assert Path(add[4]) == tree
        assert test[:5] == ["uv", "run", "--locked", "--python", "3.12"]
        assert test[5:11] == _LANE_ARGUMENTS
        assert _TEST in test
        assert test[test.index("--timeout") + 1] == "1200"

    def test_the_current_commit_runs_where_it_is(self, recheck, monkeypatch):
        """The second try needs no checkout."""
        commands = _Commands("failed")
        monkeypatch.setattr(recheck.subprocess, "run", commands)
        run = recheck._pytest_on(_HEAD, "groups: dev", "", "3.12")
        assert run(_HEAD, [_TEST]) == {_TEST: "failed"}
        ((command, tree),) = commands.seen
        assert tree == Path.cwd()
        assert "--with" not in command

    def test_a_commit_that_cannot_run_says_so(self, recheck, monkeypatch, capsys):
        """No report means no verdict, and the lane goes on."""
        monkeypatch.setattr(recheck.subprocess, "run", _Commands(None))
        run = recheck._pytest_on(_HEAD, "groups: dev", "", "3.12")
        assert run(_GOOD, [_TEST]) == {}
        assert f"cannot compare with {_GOOD[:8]}" in capsys.readouterr().out


class TestInstallArguments:
    """The lane table's `groups:` text, as `uv run` arguments."""

    @pytest.mark.parametrize(
        "groups, expected",
        [
            ("groups: dev", ["--group", "dev"]),
            (
                "groups: dev, extras: gee,eedai",
                ["--group", "dev", "--extra", "gee", "--extra", "eedai"],
            ),
        ],
    )
    def test_groups_become_uv_arguments(self, recheck, groups, expected):
        """The old commit gets the same extras as the lane."""
        assert recheck.uv_arguments(groups) == expected
