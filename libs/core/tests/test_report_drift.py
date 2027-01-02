"""Tests for the script that keeps the catalog drift issue.

Loaded by path, like the tests of the other workflow helpers. `gh` is replaced,
so nothing here reaches GitHub.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_SCRIPT = (
    Path(__file__).resolve().parents[3] / ".github" / "scripts" / "report_drift.py"
)

pytestmark = pytest.mark.skipif(
    not _SCRIPT.is_file(), reason=f"workflow helper not present at {_SCRIPT}"
)

_RUN = "https://github.com/serapeum-org/earthlens/actions/runs/1"
_NEXT_RUN = "https://github.com/serapeum-org/earthlens/actions/runs/2"


@pytest.fixture(scope="module")
def drift():
    """The loaded script."""
    spec = importlib.util.spec_from_file_location("report_drift", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(provider, *broken, status="ok", **fields):
    """One reduced row of a report."""
    row = {"provider": provider, "status": status, "broken": list(broken)}
    return {**row, "variable_drift": [], **fields}


def _opened(drift, *rows):
    """The text of an issue that was opened for these rows."""
    return drift.decide(list(rows), "failure", None, _RUN).body


class TestReduce:
    """`reduce` decides what leaves the job that holds the provider keys."""

    def test_the_error_texts_are_dropped(self, drift, tmp_path, monkeypatch):
        """No text that an SDK wrote reaches the public artifact."""
        monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
        audit, out = tmp_path / "audit.json", tmp_path / "drift.json"
        row = {
            "provider": "gee",
            "status": "error",
            "detail": "key=SECRET",
            "live_count": 0,
            "curated_count": 3,
            "broken": [],
            "untracked": ["x"],
            "variable_status": "error",
            "variable_drift": ["d:wtmp"],
            "variable_detail": "token=SECRET",
        }
        audit.write_text(json.dumps([row]), encoding="utf-8")
        assert drift.main(["reduce"]) == 0
        assert "SECRET" not in out.read_text(encoding="utf-8")
        kept = json.loads(out.read_text(encoding="utf-8"))
        assert kept == [
            {
                "provider": "gee",
                "status": "error",
                "broken": [],
                "variable_drift": ["d:wtmp"],
                "variables_checked": False,
            }
        ]

    @pytest.mark.parametrize("text", [None, "", "noise\n[]", "{}", "[1]"])
    def test_no_file_is_written_for_an_unusable_report(
        self, drift, tmp_path, monkeypatch, text
    ):
        """A missing or broken report leaves nothing for the next job to trust."""
        monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
        audit, out = tmp_path / "audit.json", tmp_path / "drift.json"
        if text is not None:
            audit.write_text(text, encoding="utf-8")
        assert drift.main(["reduce"]) == 0
        assert not out.exists()


class TestDecide:
    """`decide` is the whole logic, without GitHub."""

    def test_a_failed_run_opens_an_issue(self, drift):
        """The missing datasets are in the text and in the hidden state."""
        decision = drift.decide([_row("ecmwf", "b", "a")], "failure", None, _RUN)
        assert decision.action == "open"
        assert "### ecmwf: 2 missing\n\n- `a`\n- `b`" in decision.body
        assert decision.body.endswith('<!-- drift-state: {"ecmwf": ["a", "b"]} -->')

    def test_the_same_result_changes_nothing(self, drift):
        """Another run with the same list does not touch the issue."""
        row = _row("ecmwf", "a")
        # GitHub returns CRLF for a text that was edited in the browser.
        issue = _opened(drift, row).replace("\n", "\r\n")
        assert drift.decide([row], "failure", issue, _NEXT_RUN).action == "none"

    def test_another_list_updates_the_text_and_adds_a_comment(self, drift):
        """The comment names what is new and what came back."""
        issue = _opened(drift, _row("ecmwf", "a", "b"))
        decision = drift.decide([_row("ecmwf", "b", "c")], "failure", issue, _NEXT_RUN)
        assert decision.action == "update"
        assert "- `c`" in decision.body
        assert "- `a`" not in decision.body
        assert "- New in ecmwf: `c`" in decision.comment
        assert "- No longer missing in ecmwf: `a`" in decision.comment

    def test_a_clean_run_closes_the_issue(self, drift):
        """Nothing is missing any more."""
        issue = _opened(drift, _row("ecmwf", "a"))
        decision = drift.decide([_row("ecmwf")], "success", issue, _NEXT_RUN)
        assert decision.action == "close"
        assert _NEXT_RUN in decision.comment

    def test_a_clean_run_without_an_issue_does_nothing(self, drift):
        """The normal week."""
        assert drift.decide([_row("ecmwf")], "success", None, _RUN).action == "none"

    def test_a_provider_that_failed_keeps_its_last_list(self, drift):
        """An outage must not make its datasets vanish, nor close the issue."""
        issue = _opened(drift, _row("cmems", "a"))
        rows = [_row("cmems", status="error"), _row("ecmwf")]
        decision = drift.decide(rows, "success", issue, _NEXT_RUN)
        assert decision.action == "update"
        assert "### cmems: 1 missing, not checked this week" in decision.body
        assert decision.comment == "", "the list did not change"

    def test_a_partly_checked_list_keeps_the_old_and_adds_the_new(self, drift):
        """One failed request hides neither last week's finding nor a new one."""
        issue = _opened(drift, _row("erddap", "a", variable_drift=["a:old"]))
        row = _row("erddap", "a", variable_drift=["b:new"], variables_checked=False)
        decision = drift.decide([row], "failure", issue, _NEXT_RUN)
        assert "### erddap: 1 missing\n" in decision.body
        assert (
            "### erddap (variables): 2 missing, not all checked this week\n\n"
            "- `a:old`\n- `b:new`"
        ) in decision.body
        assert "- New in erddap (variables): `b:new`" in decision.comment

    def test_a_provider_that_could_not_be_checked_is_reported(self, drift):
        """A wrong key fails the run although no dataset is missing."""
        decision = drift.decide([_row("gee", status="error")], "failure", None, _RUN)
        assert decision.action == "open"
        assert "### Not checked this week\n\n- gee" in decision.body

    @pytest.mark.parametrize(
        "rows, result",
        [
            (None, "failure"),
            ([], "success"),
            (None, "cancelled"),
            ([_row("ecmwf")], "cancelled"),
            ([_row("ecmwf")], "failure"),
        ],
        ids=["no-file", "empty", "cancelled", "cancelled-late", "unexplained"],
    )
    def test_a_check_that_did_not_work_says_so(self, drift, rows, result):
        """A broken check opens the issue, and keeps the list of an open one."""
        opened = drift.decide(rows, result, None, _RUN)
        assert opened.action == "open"
        assert opened.body.startswith("The check did not work.")

    def test_a_broken_check_keeps_the_last_list(self, drift):
        """The datasets stay in the issue while the check is broken."""
        issue = _opened(drift, _row("ecmwf", "a"))
        decision = drift.decide(None, "cancelled", issue, _NEXT_RUN)
        assert decision.action == "update"
        assert decision.body.startswith("The check did not work, so the list below")
        assert '{"ecmwf": ["a"]}' in decision.body
        assert decision.comment == ""

    def test_a_long_list_still_fits_into_an_issue(self, drift):
        """GitHub refuses more than 65,536 characters, and the result is stable."""
        rows = [
            _row(f"p{n}", *(f"{'x' * 40}{i:04}" for i in range(900))) for n in (1, 2)
        ]
        issue = _opened(drift, *rows)
        assert len(issue) < 65_536
        assert "### p1: 900 missing" in issue
        assert drift.decide(rows, "failure", issue, _NEXT_RUN).action == "none"

    def test_an_id_cannot_end_the_hidden_state(self, drift):
        """An id with `-->` is read back as it was."""
        issue = _opened(drift, _row("ecmwf", "a --> b"))
        assert drift._state(issue) == {"ecmwf": ["a --> b"]}

    def test_a_damaged_state_counts_as_empty(self, drift):
        """Somebody edited the text by hand; the next run writes it again."""
        issue = "<!-- drift-state: {oops -->"
        decision = drift.decide([_row("ecmwf", "a")], "failure", issue, _RUN)
        assert decision.action == "update"
        assert "- New in ecmwf: `a`" in decision.comment


class TestPublish:
    """`publish` turns the decision into calls of `gh`."""

    def _run(self, drift, monkeypatch, tmp_path, rows, result, issue):
        """Publish a report against a fake `gh`, and return its calls."""
        calls = []
        found = [] if issue is None else [{"number": 7, "body": issue}]

        def fake(*args, text=None):
            calls.append((args, text))
            return json.dumps(found) if args[:2] == ("issue", "list") else ""

        monkeypatch.setattr(drift, "_gh", fake)
        monkeypatch.setenv("RESULT", result)
        monkeypatch.setenv("RUN_URL", _NEXT_RUN)
        monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
        report = tmp_path / "drift.json"
        report.write_text(json.dumps(rows), encoding="utf-8")
        assert drift.main(["publish"]) == 0
        assert calls[0][0][:3] == ("label", "create", "catalog-drift")
        return calls[2:]

    def test_open_sets_the_label_and_the_assignee(self, drift, monkeypatch, tmp_path):
        """The label finds the issue next week, the assignee gets the message."""
        rows = [_row("ecmwf", "a")]
        ((args, text),) = self._run(drift, monkeypatch, tmp_path, rows, "failure", None)
        assert args[:2] == ("issue", "create")
        assert {"--label=catalog-drift", "--assignee=MAfarrag"} <= set(args)
        assert "- `a`" in text

    def test_update_edits_and_comments(self, drift, monkeypatch, tmp_path):
        """A changed list gives one edit and one comment."""
        issue = _opened(drift, _row("ecmwf", "a"))
        rows = [_row("ecmwf", "b")]
        calls = self._run(drift, monkeypatch, tmp_path, rows, "failure", issue)
        assert [args[:3] for args, _ in calls] == [
            ("issue", "edit", "7"),
            ("issue", "comment", "7"),
        ]

    def test_close_says_why(self, drift, monkeypatch, tmp_path):
        """The issue is closed with a comment."""
        issue = _opened(drift, _row("ecmwf", "a"))
        rows = [_row("ecmwf")]
        ((args, _),) = self._run(drift, monkeypatch, tmp_path, rows, "success", issue)
        assert args[:3] == ("issue", "close", "7")
        assert "No dataset is missing any more" in args[3]

    def test_the_same_result_makes_no_call(self, drift, monkeypatch, tmp_path):
        """Nothing is written when nothing changed."""
        rows = [_row("ecmwf", "a")]
        issue = _opened(drift, *rows)
        assert self._run(drift, monkeypatch, tmp_path, rows, "failure", issue) == []


@pytest.mark.parametrize("argv", [[], ["reduce", "a"], ["other"]])
def test_a_bad_command_line_is_a_usage_error(drift, argv, capsys):
    """A path is not an argument any more: the files have fixed names."""
    assert drift.main(argv) == 2
    assert "usage:" in capsys.readouterr().err
