"""Tests for the script that turns a catalog refresh into a pull request.

Loaded by path, like the tests of the other workflow helpers. They use real `git`
repositories in a temporary folder; `gh` is replaced, so nothing reaches GitHub.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = (
    Path(__file__).resolve().parents[3] / ".github" / "scripts" / "catalog_refresh.py"
)

pytestmark = pytest.mark.skipif(
    not _SCRIPT.is_file(), reason=f"workflow helper not present at {_SCRIPT}"
)

_INDEX = "libs/providers/ocean/src/earthlens/{}/_index.yaml"
_RUN = "https://github.com/serapeum-org/earthlens/actions/runs/1"


@pytest.fixture(scope="module")
def script():
    """The loaded script."""
    spec = importlib.util.spec_from_file_location("catalog_refresh", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def repo(script, tmp_path, monkeypatch):
    """A clone with two providers, and the bare repository that it pushes to."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "t")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "t@example.com")
    script._git(tmp_path, "init", "-q", "--bare", "-b", "main", "origin.git")
    script._git(tmp_path, "init", "-q", "-b", "main", "work")
    root = tmp_path / "work"
    for name in ("good", "bad"):
        _write(root, name, "old\n")
        (root / "libs/providers/ocean/tests" / name).mkdir(parents=True)
    script._git(root, "remote", "add", "origin", str(tmp_path / "origin.git"))
    script._git(root, "add", ".")
    script._git(root, "commit", "-q", "-m", "start")
    script._git(root, "push", "-q", "origin", "main")
    return root


def _write(root, name, text):
    """Write the index of a provider, and return its path."""
    path = root / _INDEX.format(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def _row(name, written="", **fields):
    """One row of a refresh report."""
    row = {"provider": name, "status": "ok", "live_count": 5, "written": str(written)}
    return {
        **row,
        "detail": "key=SECRET",
        "new_ids": ["n"],
        "removed_ids": [],
        **fields,
    }


def _patch(script, repo, tmp_path, name, text):
    """Make a patch for one index, and leave the checkout clean at main."""
    script._git(repo, "switch", "-q", "main")
    _write(repo, name, text)
    patch = tmp_path / "changes.patch"
    script._git(repo, "diff", "--binary", f"--output={patch}")
    script._git(repo, "checkout", "-q", "--", ".")
    return patch


def _show(script, repo, name):
    """The index of a provider on the pushed branch."""
    script._git(repo, "fetch", "-q", "origin", script.BRANCH)
    return script._git(repo, "show", f"FETCH_HEAD:{_INDEX.format(name)}")


class TestRefresh:
    """Each provider is refreshed in a process of its own."""

    @pytest.mark.parametrize(
        "selector, expected",
        [("all", ["cmems", "hdx"]), ("hdx, chc", ["hdx", "chc"])],
    )
    def test_all_means_what_can_be_written(
        self, script, monkeypatch, selector, expected
    ):
        """Listing the other providers only takes time."""
        monkeypatch.setattr(script, "_refresh_one", lambda name: name)
        assert script.refresh(selector, {"hdx", "cmems"}) == expected

    @pytest.mark.parametrize(
        "code, expected",
        [
            ("print('[{\"provider\": \"x\", \"status\": \"ok\"}]')", "ok"),
            ("import time; time.sleep(30)", "error"),
            ("raise SystemExit('boom')", "error"),
        ],
        ids=["answers", "hangs", "breaks"],
    )
    def test_a_provider_that_hangs_or_breaks_is_an_error(
        self, script, monkeypatch, code, expected
    ):
        """The others go on, and the pull request names this one."""
        real = subprocess.run

        def fake(command, **kwargs):
            return real([sys.executable, "-c", code], **kwargs)

        monkeypatch.setattr(script.subprocess, "run", fake)
        monkeypatch.setattr(script, "_REFRESH_LIMIT", 3 if "sleep" in code else 30)
        assert script._refresh_one("x") == {"provider": "x", "status": expected}


class TestCheck:
    """Only what passes its tests goes into the patch."""

    def test_a_provider_whose_tests_fail_is_taken_back(self, script, repo, monkeypatch):
        """Its files are as before, and the others are still updated."""
        good, bad = _write(repo, "good", "new\n"), _write(repo, "bad", "new\n")
        bad.with_name("extra.yaml").write_text("x", encoding="utf-8")
        monkeypatch.setattr(script, "_tests_pass", lambda folder: folder.name == "good")

        report = script.check(
            [_row("good", good), _row("bad", bad)], {"good", "bad"}, repo
        )

        assert report == {
            "changed": {"good": {"new": ["n"], "gone": []}},
            "skipped": {"bad": "its tests fail with the new list"},
        }
        assert good.read_text("utf-8") == "new\n"
        assert bad.read_text("utf-8") == "old\n"
        assert not bad.with_name("extra.yaml").exists()

    def test_a_failed_provider_is_named_without_its_error(self, script, repo):
        """A provider that cannot write its index is not worth a line."""
        rows = [
            _row("down", status="error", live_count=0),
            _row("empty", live_count=0),
            _row("read-only", status="error"),
            _row("good", repo / _INDEX.format("good")),
        ]
        report = script.check(rows, {"down", "empty", "good"}, repo)
        assert report["changed"] == {}, "the file of `good` did not change"
        assert sorted(report["skipped"]) == ["down", "empty"]
        assert "SECRET" not in json.dumps(report)

    @pytest.mark.parametrize("name", ["test_ecmwf", "ecmwf"])
    def test_the_tests_folder_can_have_a_prefix(self, script, tmp_path, name):
        """`ecmwf` keeps its tests in `test_ecmwf`, the others have no prefix."""
        written = (tmp_path / _INDEX.format("ecmwf")).resolve()
        tests = (tmp_path / "libs/providers/ocean/tests" / name).resolve()
        written.parent.mkdir(parents=True)
        tests.mkdir(parents=True)
        (tests.parent / "cmems").mkdir()
        assert script._places(str(written), tmp_path) == (written.parent, tests)

    @pytest.mark.parametrize("test, passes", [("pass", True), ("assert 0", False)])
    def test_the_tests_really_run(self, script, tmp_path, test, passes):
        """The result of pytest decides."""
        path = tmp_path / "test_x.py"
        path.write_text(f"def test_x():\n    {test}\n", encoding="utf-8")
        assert script._tests_pass(tmp_path) is passes


class TestCheckCommand:
    """What the step tells the next job."""

    @pytest.mark.parametrize("new, expected", [(["n"], "true"), ([], "false")])
    def test_only_a_new_dataset_leads_to_a_pull_request(
        self, script, repo, tmp_path, monkeypatch, new, expected
    ):
        """A change without a new id waits for the next one that has some."""
        written = _write(repo, "good", "new\n")
        rows = [_row("good", written, new_ids=new)]
        (tmp_path / "refresh.json").write_text(json.dumps(rows), encoding="utf-8")
        monkeypatch.chdir(repo)
        monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
        monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
        monkeypatch.setattr(script, "_writable", lambda: {"good"})
        monkeypatch.setattr(script, "_tests_pass", lambda folder: True)
        assert script.main(["check"]) == 0
        assert (tmp_path / "output").read_text("utf-8") == f"new={expected}\n"
        patch = (tmp_path / "catalog-refresh/changes.patch").read_text("utf-8")
        assert "+new" in patch


class TestPush:
    """The branch that the pull request is made from."""

    def test_a_first_run_makes_the_branch_from_main(self, script, repo, tmp_path):
        """A branch that is left over from an old pull request does not matter."""
        script._git(repo, "push", "-q", "origin", f"main:{script.BRANCH}")
        patch = _patch(script, repo, tmp_path, "good", "new\n")
        assert script.push(patch, repo, update=False)
        assert _show(script, repo, "good") == "new\n"
        assert script._git(repo, "rev-list", "--count", "main..FETCH_HEAD") == "1\n"
        assert script._git(repo, "rev-list", "--count", "origin/main..main") == "0\n"

    def test_a_second_run_keeps_what_is_on_the_branch(self, script, repo, tmp_path):
        """A fix by a maintainer and the last update of another provider stay."""
        script.push(_patch(script, repo, tmp_path, "bad", "week 1\n"), repo, False)
        (repo / "fix.txt").write_text("by a maintainer", encoding="utf-8")
        script._git(repo, "add", "fix.txt")
        script._git(repo, "commit", "-q", "-m", "fix")
        script._git(repo, "push", "-q", "origin", script.BRANCH)
        script._git(repo, "switch", "-q", "main")
        (repo / "main.txt").write_text("new on main", encoding="utf-8")
        script._git(repo, "add", "main.txt")
        script._git(repo, "commit", "-q", "-m", "main moved")

        patch = _patch(script, repo, tmp_path, "good", "week 2\n")
        assert script.push(patch, repo, update=True)

        assert _show(script, repo, "good") == "week 2\n"
        assert _show(script, repo, "bad") == "week 1\n"
        files = script._git(repo, "ls-tree", "--name-only", "FETCH_HEAD").split()
        assert {"fix.txt", "main.txt"} <= set(files)

    def test_the_new_list_wins_over_last_week(self, script, repo, tmp_path):
        """The same index changed in both weeks."""
        for text, update in (("week 1\n", False), ("week 2\n", True)):
            patch = _patch(script, repo, tmp_path, "good", text)
            assert script.push(patch, repo, update)
        assert _show(script, repo, "good") == "week 2\n"

    def test_a_patch_cannot_change_other_files(self, script, repo, tmp_path):
        """The job that made the patch has less trust than this one."""
        (repo / ".github").mkdir()
        (repo / ".github/evil.yml").write_text("x", encoding="utf-8")
        script._git(repo, "add", ".")
        patch = tmp_path / "changes.patch"
        script._git(repo, "diff", "--cached", "--binary", f"--output={patch}")
        script._git(repo, "reset", "-q", "--hard")
        assert not script.push(patch, repo, update=False)
        assert script._git(repo, "ls-remote", "origin", script.BRANCH) == ""


class TestPublish:
    """One pull request at a time."""

    @pytest.mark.parametrize(
        "found, expected",
        [
            ([], ("pr", "create")),
            ([{"number": 9, "isCrossRepository": True}], ("pr", "create")),
            ([{"number": 9, "isCrossRepository": False}], ("pr", "edit", "9")),
        ],
        ids=["none", "fork", "open"],
    )
    def test_opens_or_updates(self, script, tmp_path, monkeypatch, found, expected):
        """A pull request from a fork with the same branch name is not ours."""
        calls, updates = [], []

        def fake(*args, text=None):
            calls.append((args, text))
            return json.dumps(found)

        monkeypatch.setattr(script, "_gh", fake)
        monkeypatch.setattr(
            script, "push", lambda patch, root, update: updates.append(update) or True
        )
        monkeypatch.setenv("RUN_URL", _RUN)
        monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
        folder = tmp_path / "catalog-refresh"
        folder.mkdir()
        report = {"changed": {"good": {"new": ["n"], "gone": []}}, "skipped": {}}
        (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
        assert script.main(["publish"]) == 0
        args, text = calls[1]
        assert args[: len(expected)] == expected
        assert updates == [expected[1] == "edit"]
        assert "| `good` | 1 | 0 |" in text

    def test_nothing_new_opens_nothing(self, script, tmp_path, monkeypatch):
        """The only call is the lookup."""
        calls = []
        monkeypatch.setattr(script, "_gh", lambda *args: calls.append(args) or "[]")
        monkeypatch.setattr(script, "push", lambda patch, root, update: False)
        script.publish(tmp_path, tmp_path)
        assert [args[:2] for args in calls] == [("pr", "list")]


class TestBody:
    """The text of the pull request."""

    def _report(self, *new, skipped=None):
        """A report with one changed provider."""
        ids = {"new": list(new), "gone": ["g"]}
        return {"changed": {"hdx": ids}, "skipped": skipped or {}}

    def test_names_what_is_new_and_who_failed(self, script):
        """Counts, a folded list, and the reason for each provider left out."""
        report = self._report("a", "b", skipped={"gee": "it returned an empty list"})
        text = script.body(report, _RUN, update=False)
        assert "| `hdx` | 2 | 1 |" in text
        assert "<summary>hdx: 2 new</summary>\n\n```text\na\nb\n```" in text
        assert "- `gee`: it returned an empty list" in text
        assert "To run CI, close and reopen this pull request." in text
        assert "earlier runs" not in text, "there were none"
        assert "What earlier runs changed" in script.body(report, _RUN, update=True)

    def test_a_long_list_fits(self, script):
        """GitHub refuses more than 65,536 characters."""
        ids = {"new": [f"{'x' * 60}{i:05}" for i in range(3000)], "gone": []}
        report = {"changed": {f"p{n}": ids for n in range(17)}, "skipped": {}}
        text = script.body(report, _RUN, update=False)
        assert len(text) < 65_536
        assert "p16: 3000 new" in text
        assert "more\n```" in text

    def test_a_name_cannot_leave_its_block(self, script):
        """The names come from the providers, not from us."""
        text = script.body(self._report("a\n```\n@all"), _RUN, update=False)
        assert "a?????@all" in text


@pytest.mark.parametrize("argv", [[], ["check", "a"], ["other"]])
def test_a_bad_command_line_is_a_usage_error(script, argv, capsys, monkeypatch):
    """Anything but the three commands exits 2 with the usage."""
    monkeypatch.setenv("RUNNER_TEMP", "unused")
    assert script.main(argv) == 2
    assert "usage:" in capsys.readouterr().err
