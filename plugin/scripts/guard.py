"""Stop commands that are dangerous, or that waste tokens, while a skill of earthlens is active.

Claude Code runs this before and after each shell command, and before it reads a file. The skills
switch it on in their `hooks`, so it never runs in a session that does not use earthlens.

It refuses a command that

- shows a login, or opens its file;
- installs into the Python of the system;
- lists a whole catalog, or searches it without a limit;
- downloads something that `check_request.py` did not check first;
- has failed twice already.

It asks the user before a download that the check called large. When it cannot understand a command,
it lets the command through.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import sys
import tempfile
from pathlib import Path
from typing import Any

FACTS = json.loads(Path(__file__).with_name("facts.json").read_text(encoding="utf-8"))
CHECK = '{} "{}"'.format(
    "python" if os.name == "nt" else "python3",
    Path(__file__).with_name("check_request.py").as_posix(),
)

#: The files and variables that hold a login.
LOGIN_FILES = tuple(
    sorted({name[2:] for login in FACTS["logins"].values() for name in login["files"]})
)
LOGIN_VARIABLES = tuple(
    sorted(
        {
            name
            for login in FACTS["logins"].values()
            for group in login["variables"]
            for name in group
            if re.search("KEY|TOKEN|PASSWORD|SECRET", name)
        }
    )
)

#: Programs that only look whether a file or a variable exists.
HARMLESS = {
    "test",
    "[",
    "[[",
    "ls",
    "stat",
    "find",
    "test-path",
    "echo",
    "if",
    "export",
}

#: The sources whose list of datasets is too long to read.
LONG_LISTS = frozenset(FACTS["long_lists"])

#: How often a command may fail before it is stopped.
FAILURES = 2


def parts_of(command: str) -> list[str]:
    """Return the single commands of a shell line."""
    joined = command.replace("\\\n", " ")
    return [
        part.strip() for part in re.split(r"&&|\|\||[;|\n]", joined) if part.strip()
    ]


def words_of(part: str) -> list[str]:
    """Return the words of a command, or nothing when its quotes do not match."""
    try:
        words = shlex.split(part.replace("\\", "/") if ":\\" in part else part)
    except ValueError:
        words = []
    return words


def shows_login(command: str) -> str | None:
    """Return why a command would show a login, or `None`."""
    reason = None
    # `${NAME:+set}` prints a word of its own when a variable is set, and not its value.
    command = re.sub(r"\$\{\w+:\+[^}$]*\}", "", command)
    for part in parts_of(command):
        program = next(iter(words_of(part)), "").rsplit("/", 1)[-1].lower()
        opens = any(name in part.replace("\\", "/") for name in LOGIN_FILES)
        prints = program in {
            "echo",
            "printf",
            "write-output",
            "write-host",
            "printenv",
            "cat",
        }
        named = [name for name in LOGIN_VARIABLES if re.search(rf"\b{name}\b", part)]
        if opens and program not in HARMLESS:
            reason = "It opens the file of a login. Only check that the file exists: test -f FILE"
        elif named and prints:
            reason = (
                f"It shows a login. Only check that it is set: [ -n \"${named[0]}\" ]"
            )
        elif (
            part in {"env", "printenv", "export -p", "gci env:"} and "|" not in command
        ):
            reason = "It shows all variables, also logins. Ask for the one you need by its name"
    return reason


def installs_into_system(command: str) -> str | None:
    """Return why a command would change the Python of the system, or `None`."""
    found = re.search(
        r"--break-system-packages|\bpip3? install\b[^;&|]* --user\b|\bsudo\b[^;&|]*\b(pip|uv)\b",
        command,
    )
    reason = "It changes the Python of the system. Use the environment of the project"
    return reason if found else None


def earthlens_words(part: str) -> list[str]:
    """Return the words after `earthlens` in a command, or nothing for another program."""
    words = words_of(part)
    names = [word.replace("\\", "/").rsplit("/", 1)[-1].lower() for word in words]
    start = next(
        (i for i, n in enumerate(names) if n in ("earthlens", "earthlens.exe")), None
    )
    return [] if start is None else words[start + 1 :]


def has_short_list(words: list[str]) -> bool:
    """Return whether `datasets list` names a source that has only a few datasets."""
    values = values_of(words, {"--provider": "source", "-p": "source"})
    source = values.get("source", "").replace("-", "_")
    return bool(source) and source not in LONG_LISTS


def lists_too_much(command: str) -> str | None:
    """Return why a catalog command would print too much, or `None`."""
    reason = None
    for part in parts_of(command):
        words = earthlens_words(part)
        limited = {"--limit", "--count", "--ids-only", "--facets-only", "--help"} & {
            word.partition("=")[0] for word in words
        }
        if words[:2] == ["datasets", "search"] and not limited:
            reason = "It can print 18,000 characters. Add --limit 10"
        elif words[:2] == ["datasets", "list"] and not (
            (limited and "|" in command) or has_short_list(words)
        ):
            reason = (
                "It can print 290,000 characters. Search inside the source instead: "
                "earthlens datasets search WORD --provider SOURCE --limit 10 --json, or add "
                "--ids-only | head -50"
            )
        elif words[:2] == ["datasets", "show"] and "ecmwf" in words:
            reason = (
                "It can print 139,000 characters. Name a word of the variable instead: "
                f"{CHECK} ecmwf -d DATASET -v WORD"
            )
    return reason


def request_of(words: list[str]) -> dict[str, str]:
    """Return the source, the dataset and the dates in the arguments of a download or a check."""
    flags = {
        "-d": "dataset",
        "--dataset": "dataset",
        "--start": "start",
        "--end": "end",
    }
    source = words[0].replace("-", "_") if words else ""
    return {"source": source, **values_of(words, flags)}


def values_of(words: list[str], flags: dict[str, str]) -> dict[str, str]:
    """Return the value after each flag, by the name that `flags` gives it."""
    expanded = [piece for word in words for piece in split_flag(word)]
    return {
        flags[flag]: expanded[index + 1]
        for index, flag in enumerate(expanded[:-1])
        if flag in flags
    }


def split_flag(word: str) -> list[str]:
    """Return `--flag=value` as two words, and any other word as it is."""
    flag, equals, value = word.partition("=")
    return [flag, value] if equals and word.startswith("--") else [word]


def covers(checked: dict[str, str], wanted: dict[str, str]) -> bool:
    """Return whether a checked request includes another one. A shell variable fits everything."""
    same = all(
        "$" in wanted.get(key, "") or checked.get(key) == wanted.get(key)
        for key in ("source", "dataset")
    )
    dated = all(key in checked for key in ("start", "end") if key in wanted)
    start, end = wanted.get("start", ""), wanted.get("end", "")
    early = "$" not in start and start < checked.get("start", "")
    late = "$" not in end and end > checked.get("end", end)
    return same and dated and not early and not late


def memory(session: str) -> Path:
    """Return the folder that remembers the checks and the failures of a session."""
    name = hashlib.sha256(session.encode()).hexdigest()[:16]
    folder = Path(tempfile.gettempdir()) / f"earthlens-guard-{name}"
    folder.mkdir(exist_ok=True)
    return folder


def key_of(command: str) -> str:
    """Return a short name for a command."""
    return hashlib.sha256(" ".join(command.split()).encode()).hexdigest()[:16]


def remember(event: dict[str, Any]) -> None:
    """Keep the result of a check, or a failure. Each one is a file, so two hooks cannot collide."""
    folder = memory(event["session_id"])
    command = event["tool_input"].get("command", "")
    if event["hook_event_name"] == "PostToolUseFailure":
        (folder / f"failed-{key_of(command)}-{event['tool_use_id']}").touch()
    elif "check_request.py" in command:
        output = event.get("tool_response")
        text = output.get("stdout", "") if isinstance(output, dict) else str(output)
        line = next((t for t in text.splitlines() if t.startswith('{"ready"')), "{}")
        report = json.loads(line)
        part = next(p for p in parts_of(command) if "check_request.py" in p)
        words = words_of(part)
        after = next(
            i for i, word in enumerate(words) if word.endswith("check_request.py")
        )
        if report and words[after + 1 :]:
            kept = {
                "request": request_of(words[after + 1 :]),
                "fix": report["fix"],
                "ask": report["ask"] if report.get("size", {}).get("large") else [],
            }
            file = folder / f"check-{event['tool_use_id']}.json"
            file.write_text(json.dumps(kept), encoding="utf-8")


def judge_download(command: str, session: str) -> tuple[str, str] | None:
    """Return `deny` or `ask` with a reason for a download that was not checked, or is large."""
    verdict = None
    files = sorted(
        memory(session).glob("check-*.json"), key=lambda f: f.stat().st_mtime_ns
    )
    checks = [json.loads(file.read_text(encoding="utf-8")) for file in files]
    for part in parts_of(command):
        words = earthlens_words(part)
        if words[:1] != ["download"] or {"--dry-run", "--help"} & set(words):
            continue
        wanted = request_of(words[1:])
        found = [check for check in checks if covers(check["request"], wanted)]
        if not found:
            verdict = (
                "deny",
                "This request was not checked. Run this with the same arguments first, and show "
                f"the user its warnings: {CHECK} {shlex.join(words[1:])}",
            )
        elif found[-1]["fix"]:
            verdict = ("deny", f"The check found a problem: {found[-1]['fix'][0]}")
        elif found[-1]["ask"]:
            verdict = ("ask", f"earthlens: {found[-1]['ask'][-1]}")
    return verdict


def judge(event: dict[str, Any]) -> tuple[str, str] | None:
    """Return what to do with a command or a file before it runs, or `None` to let it through."""
    details = event["tool_input"]
    path = str(details.get("file_path", "")).replace("\\", "/")
    command = details.get("command", "")
    reasons = [
        shows_login(command),
        installs_into_system(command),
        lists_too_much(command),
    ]
    if path.endswith(LOGIN_FILES):
        reasons.append(
            "It is the file of a login. Only check that it exists: test -f FILE"
        )
    reason = next((text for text in reasons if text), None)
    verdict = ("deny", reason) if reason else None
    if verdict is None and command:
        failed = memory(event["session_id"]).glob(f"failed-{key_of(command)}-*")
        if len(list(failed)) >= FAILURES:
            text = "This command failed twice already. Do not repeat it: report its message"
            verdict = ("deny", text)
        else:
            verdict = judge_download(command, event["session_id"])
    return verdict


def main() -> int:
    """Read one event from stdin, and print a decision for it if there is one."""
    try:
        event = json.load(sys.stdin)
        verdict = None
        if event["hook_event_name"] == "PreToolUse":
            verdict = judge(event)
        else:
            remember(event)
    except Exception:  # noqa: BLE001 - a hook that fails must not stop the work of the user
        verdict = None
    if verdict:
        decision, reason = verdict
        output = {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
        print(json.dumps({"hookSpecificOutput": output}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
