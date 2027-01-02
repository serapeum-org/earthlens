"""Tests for the hook that stops dangerous and wasteful commands."""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

import pytest
import yaml

_PLUGIN = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "guard", _PLUGIN / "scripts" / "guard.py"
)
assert _SPEC is not None and _SPEC.loader is not None
guard = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(guard)

_PERIOD = "--start 2022-06-01 --end 2022-06-30"
_REQUEST = f"chc -d global-daily -v precipitation --aoi basin.geojson {_PERIOD}"
_CHECK = f'python "/plugin/scripts/check_request.py" {_REQUEST}'


@pytest.fixture(autouse=True)
def own_memory(tmp_path, monkeypatch):
    """Give every test an empty memory."""
    monkeypatch.setattr(guard.tempfile, "gettempdir", lambda: str(tmp_path))


@pytest.fixture
def send(monkeypatch, capsys):
    """Return a function that sends an event to the hook and returns its decision."""
    return Sender(monkeypatch, capsys)


class Sender:
    """Sends events to the hook the way Claude Code does."""

    def __init__(self, monkeypatch, capsys):
        self.monkeypatch, self.capsys, self.number = monkeypatch, capsys, 0

    def __call__(self, command="", event="PreToolUse", **more):
        """Send one event, and return the decision and its reason, or `None` for no decision."""
        self.number += 1
        details = {"command": command, **more.pop("tool_input", {})}
        message = {
            "session_id": "one",
            "hook_event_name": event,
            "tool_name": "Bash",
            "tool_input": details,
            "tool_use_id": str(self.number),
            **more,
        }
        self.monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(message)))
        assert guard.main() == 0
        printed = self.capsys.readouterr().out
        answer = json.loads(printed)["hookSpecificOutput"] if printed else {}
        decision = answer.get("permissionDecision")
        return (decision, answer["permissionDecisionReason"]) if decision else None

    def check(self, **report):
        """Tell the hook that the request was checked, with this report."""
        output = json.dumps({"ready": not report, "fix": [], "ask": [], **report})
        self(_CHECK, event="PostToolUse", tool_response={"stdout": output + "\n"})


@pytest.mark.parametrize(
    "command",
    [
        "cat ~/.cdsapirc",
        "ls && head -2 $HOME/.netrc",
        "python -c \"print(open('/home/me/.cdsapirc').read())\"",
        "cp ~/.eumdac/credentials .",
        "grep key ~/.copernicusmarine/.copernicusmarine-credentials",
        "type C:\\Users\\me\\.cdsapirc",
        "if cat ~/.cdsapirc; then echo yes; fi",
        "sudo cat ~/.netrc",
        "echo $(cat ~/.cdsapirc)",
        "[ -n `cat ~/.cdsapirc` ]",
        "find ~ -name .cdsapirc -exec cat {} +",
        "env | grep -i key",
        "env | sort",
        "set",
        "python -c \"import os; print(os.environ['CDSAPI_KEY'])\"",
        "echo $CDSAPI_KEY",
        'echo "${CDSAPI_KEY:+$CDSAPI_KEY}"',
        'printf "%s" "$GEE_SERVICE_KEY"',
        "printenv EARTHDATA_TOKEN",
        "env",
        "cd data; printenv",
    ],
)
def test_a_login_is_not_shown(send, command):
    """A command that opens the file of a login, or prints its variable, is refused."""
    decision, reason = send(command)
    assert decision == "deny"
    assert "login" in reason


@pytest.mark.parametrize("name", [".cdsapirc", ".netrc", ".eumdac/credentials"])
def test_the_file_of_a_login_is_not_read(send, name):
    """The Read tool may not open the file of a login either."""
    decision, _ = send(
        tool_name="Read", tool_input={"file_path": f"C:\\Users\\me\\{name}"}
    )
    assert decision == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "sudo pip install earthlens",
        "pip install --user earthlens",
        "python3 -m pip install --break-system-packages earthlens",
    ],
)
def test_the_python_of_the_system_is_left_alone(send, command):
    """Installing outside an environment is refused."""
    decision, reason = send(command)
    assert decision == "deny"
    assert "environment of the project" in reason


@pytest.mark.parametrize(
    ("command", "advice"),
    [
        ("earthlens datasets search rain --json", "--limit 10"),
        ("uv run --no-sync earthlens datasets search rain", "--limit 10"),
        ("uv run --with earthlens earthlens datasets search rain", "--limit 10"),
        ("C:\\env\\Scripts\\earthlens.exe datasets search rain", "--limit 10"),
        ("earthlens datasets list --provider gee --json", "datasets search WORD"),
        ("earthlens datasets list --provider gee --ids-only", "datasets search WORD"),
        ("earthlens datasets list --json", "datasets search WORD"),
        ("earthlens datasets show ecmwf reanalysis-era5-land --json", "-v WORD"),
    ],
)
def test_long_listings_are_refused(send, command, advice):
    """A command that prints a whole catalog is refused, with the short one in its place."""
    decision, reason = send(command)
    assert decision == "deny"
    assert advice in reason


@pytest.mark.parametrize(
    "command",
    [
        "test -f ~/.cdsapirc && echo found",
        '[ -n "$GEE_SERVICE_ACCOUNT" ] && [ -n "$GEE_SERVICE_KEY" ] && echo set',
        "ls -la ~/.cdsapirc",
        'echo "${CDSAPI_KEY:+set}"',
        'GEE_SERVICE_KEY="$EVAL_GEE_SERVICE_KEY" earthlens download --help',
        "env | grep VIRTUAL_ENV",
        "env | cut -d= -f1",
        "env LANG=C sort names.txt",
        "if [ -f ~/.cdsapirc ]; then echo yes; fi",
        "find ~ -maxdepth 1 -name .cdsapirc",
        "pip show earthlens",
        "earthlens --version",
        'echo "$VIRTUAL_ENV"',
        "earthlens datasets search rain --limit 10 --json",
        "earthlens datasets search rain --count",
        "earthlens datasets list --provider radar --ids-only | head -20",
        "earthlens datasets list --provider=fdsn --json",
        "earthlens datasets show chc global-daily --json",
        "earthlens download --help",
        f"earthlens download {_REQUEST} --dry-run --json",
        "uv add earthlens",
        "uv pip install --python .venv earthlens",
        ".venv/bin/python -m pip install earthlens",
        "python analyse.py",
        "git commit -m 'download the env file'",
        "echo 'a quote that does not end",
        "",
    ],
)
def test_harmless_commands_pass(send, command):
    """The hook says nothing about commands that are fine, or that it cannot read."""
    assert send(command) is None


def test_other_files_can_be_read(send):
    """Reading a normal file is not touched."""
    assert (
        send(tool_name="Read", tool_input={"file_path": "/work/basin.geojson"}) is None
    )


def test_a_download_needs_a_check(send):
    """A download that nobody checked is refused, and the reason has the command to run."""
    decision, reason = send(f"earthlens download {_REQUEST} --json")
    assert decision == "deny"
    assert f"check_request.py\" {_REQUEST}" in reason


@pytest.mark.parametrize(
    "request_",
    [
        _REQUEST,
        "chc --dataset=global-daily -v precipitation --aoi=basin.geojson "
        "--start 2022-06-01 --end 2022-06-01",
        "chc -d global-daily --aoi basin.geojson --start $first --end $last",
    ],
)
def test_a_checked_download_passes(send, request_):
    """The checked request passes, and so does a part of its period or a loop over it."""
    send.check()
    assert (
        send(f"mkdir -p data && .venv/bin/earthlens download {request_} --json") is None
    )


@pytest.mark.parametrize(
    "request_",
    [
        _REQUEST.replace("2022-06-01", "2020-01-01"),
        _REQUEST.replace("2022-06-30", "2022-12-31"),
        _REQUEST.replace("global-daily", "global-monthly"),
        _REQUEST.replace("chc", "ecmwf"),
        _REQUEST.replace("precipitation", "temperature"),
        _REQUEST.replace("basin.geojson", "africa.geojson"),
    ],
)
def test_a_changed_request_needs_a_new_check(send, request_):
    """Another period, dataset, source, variable or area is not covered by the old check."""
    send.check()
    decision, _ = send(f"earthlens download {request_}")
    assert decision == "deny"


def test_a_check_without_dates_does_not_cover_a_period(send):
    """Looking at a dataset is not a check of the download, because its size was not known."""
    report = json.dumps({"ready": True, "fix": [], "ask": []})
    command = 'python "/plugin/scripts/check_request.py" chc -d global-daily'
    send(command, event="PostToolUse", tool_response={"stdout": report})
    decision, _ = send(f"earthlens download {_REQUEST}")
    assert decision == "deny"


def test_a_large_download_asks_the_user(send):
    """The question about the size is shown to the user before the download, and no other one."""
    send.check(ask=["Which CRS does it use?"])
    assert send(f"earthlens download {_REQUEST}") is None
    send.check(
        ask=["Which CRS?", "This is about 14.2 GB. Go on?"], size={"large": True}
    )
    assert send(f"earthlens download {_REQUEST}") == (
        "ask",
        "earthlens: This is about 14.2 GB. Go on?",
    )


def test_a_problem_stops_the_download_until_it_is_solved(send):
    """A download with an open problem is refused, and passes after a new check without one."""
    send.check(fix=["The login for ecmwf is missing."])
    decision, reason = send(f"earthlens download {_REQUEST}")
    assert (decision, "login for ecmwf" in reason) == ("deny", True)
    send.check()
    assert send(f"earthlens download {_REQUEST}") is None


def test_a_command_that_failed_twice_is_stopped(send):
    """The third try is refused, also when two hooks reported the same failure."""
    command = "python analyse.py"
    send(command, event="PostToolUseFailure", tool_use_id="a", error="Exit code 1")
    send(command, event="PostToolUseFailure", tool_use_id="a", error="Exit code 1")
    assert send(command) is None
    send(command, event="PostToolUseFailure", tool_use_id="b", error="Exit code 1")
    decision, reason = send(command)
    assert (decision, "failed twice" in reason) == ("deny", True)
    assert send("python other.py") is None


@pytest.mark.parametrize(
    "text", ["", "no json", "{}", '{"hook_event_name": "PreToolUse"}']
)
def test_a_broken_event_does_not_stop_the_work(monkeypatch, capsys, text):
    """When the hook cannot read its input, the command goes ahead."""
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    assert guard.main() == 0
    assert capsys.readouterr().out == ""


def test_the_skills_switch_the_same_hooks_on():
    """Each skill that can start a download or meet a login has the same hooks, and no other has."""
    hooks = {}
    for page in _PLUGIN.glob("skills/*/SKILL.md"):
        header = yaml.safe_load(page.read_text(encoding="utf-8").split("---\n")[1])
        if "hooks" in header:
            hooks[page.parent.name] = header["hooks"]
    assert set(hooks) == {
        "download-data",
        "find-dataset",
        "install-earthlens",
        "set-up-login",
        "use-in-python",
    }
    first = hooks["download-data"]
    assert all(found == first for found in hooks.values())
    assert set(first) == {"PreToolUse", "PostToolUse", "PostToolUseFailure"}
    for entry in [
        hook for event in first.values() for group in event for hook in group["hooks"]
    ]:
        assert "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py" in entry["command"]
        # On Windows without Git Bash, a hook that fails would block every command.
        assert entry["onFailure"] == "continue"
