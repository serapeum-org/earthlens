"""Turn a refresh of the catalog indexes into one pull request.

Usage, from the root of the repository:
    python .github/scripts/catalog_refresh.py refresh
    python .github/scripts/catalog_refresh.py check
    python .github/scripts/catalog_refresh.py publish

The steps pass their files on in `$RUNNER_TEMP`.

`refresh` runs `earthlens datasets refresh --write` for each provider in
`$PROVIDERS`, each in a process of its own with a time limit, so that one slow
provider cannot use up the time of the others.

`check` runs the tests of each provider whose files changed, takes back the files
of a provider whose tests fail, and makes `changes.patch` and `report.json`. It
discards changes in the working tree, so it is meant for a fresh checkout in CI.

`publish` runs in a job that may write to the repository and gets no provider
key. It commits the patch to the branch `chore/catalog-refresh`, and opens the
pull request or updates the one that is open. It reads `RUN_URL` from the
environment, and calls `git` and `gh` with the token of the workflow.

The error text of a provider is never published, because it can hold whatever an
SDK put into an exception.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

BRANCH = "chore/catalog-refresh"
TITLE = "feat(catalogs): add the datasets that are new at the providers"

#: GitHub refuses a text of more than 65,536 characters.
_MAX_BODY = 65_000

#: How many new ids to list for each provider. The next smaller number is used
#: while the text is too long.
_ID_LIMITS = (200, 50, 10)

#: Seconds that the refresh of one provider may take, and how many run at the
#: same time. They mostly wait for the network.
_REFRESH_LIMIT = 600
_WORKERS = 4

#: Seconds that the tests of one provider may take.
_TEST_LIMIT = 900

#: The only files that a refresh may change. `publish` ignores everything else in
#: the patch, which comes from a job with less trust.
_ALLOWED = "libs/providers/*"


def _git(root: Path, *args: str) -> str:
    """Run `git` in a repository and return what it prints.

    Args:
        root: The repository.
        *args: The arguments of `git`.

    Returns:
        The standard output.

    Raises:
        subprocess.CalledProcessError: When `git` fails.
    """
    command = ["git", "-C", str(root), *args]
    return subprocess.run(
        command, check=True, stdout=subprocess.PIPE, encoding="utf-8"
    ).stdout


def _gh(*args: str, text: str | None = None) -> str:
    """Run `gh` and return what it prints.

    Args:
        *args: The arguments of `gh`.
        text: What to send to its standard input.

    Returns:
        The standard output.

    Raises:
        subprocess.CalledProcessError: When `gh` fails.
    """
    return subprocess.run(
        ["gh", *args], check=True, input=text, stdout=subprocess.PIPE, encoding="utf-8"
    ).stdout


def _writable() -> set[str]:
    """Return the providers that can write their index."""
    from earthlens._cli_tooling import dispatch_table

    return set(dispatch_table("writer"))


def _refresh_one(provider: str) -> dict[str, Any]:
    """Refresh one provider in a process of its own.

    Args:
        provider: The name of the provider.

    Returns:
        Its row of the report. A provider that takes too long or breaks gives a
        row with the status `"error"`.
    """
    command = [sys.executable, "-m", "earthlens.cli", "datasets", "refresh"]
    command += [provider, "--write", "--json"]
    try:
        done = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            encoding="utf-8",
            timeout=_REFRESH_LIMIT,
            check=False,
        )
        row: dict[str, Any] = json.loads(done.stdout)[0]
    except (subprocess.TimeoutExpired, ValueError, IndexError):
        row = {"provider": provider, "status": "error"}
    return row


def refresh(selector: str, writable: set[str]) -> list[dict[str, Any]]:
    """Refresh the index of several providers.

    Args:
        selector: `"all"`, or names with commas between them.
        writable: The providers that can write their index. `"all"` means these:
            listing the others takes time and cannot change a file.

    Returns:
        One row for each provider.
    """
    names = [name.strip() for name in selector.split(",") if name.strip()]
    if names == ["all"]:
        names = sorted(writable)
    with ThreadPoolExecutor(_WORKERS) as pool:
        return list(pool.map(_refresh_one, names))


def _places(written: str, root: Path) -> tuple[Path, Path]:
    """Find the package and the tests of the provider that owns a file.

    Args:
        written: The path of an index file, as the refresh reports it.
        root: The root of the repository.

    Returns:
        The folder of the package, and the folder of its tests, which is called
        `<package>` or `test_<package>`.
    """
    packages = root.resolve().glob("libs/providers/*/src/earthlens/*")
    package = next(path for path in packages if Path(written).is_relative_to(path))
    tests = package.parents[2] / "tests"
    names = {package.name, f"test_{package.name}"}
    own = [path for path in tests.iterdir() if path.name in names]
    return package, own[0] if own else tests


def _tests_pass(folder: Path) -> bool:
    """Run the offline tests of a provider.

    Args:
        folder: The folder with the tests.

    Returns:
        Whether they all passed within the time limit.
    """
    command = [sys.executable, "-m", "pytest", str(folder), "-m", "not e2e", "-q", "-x"]
    try:
        passed = (
            subprocess.run(command, timeout=_TEST_LIMIT, check=False).returncode == 0
        )
    except subprocess.TimeoutExpired:
        passed = False
    return passed


def check(rows: list[dict[str, Any]], writable: set[str], root: Path) -> dict[str, Any]:
    """Test what a refresh wrote, and take back what does not work.

    Args:
        rows: The report of `earthlens datasets refresh --write --json`.
        writable: The providers that can write their index. The others cannot
            change a file, so they are not worth a line in the pull request.
        root: The root of the repository.

    Returns:
        `changed` with the new and gone ids of each provider that stays in the
        patch, and `skipped` with the reason for each one that does not.
    """
    changed: dict[str, dict[str, list[str]]] = {}
    skipped: dict[str, str] = {}
    for row in rows:
        name = row["provider"]
        if name not in writable:
            continue
        if row["status"] == "error":
            skipped[name] = "it did not answer, or it refused the request"
        elif not row["live_count"]:
            skipped[name] = "it returned an empty list"
        elif row["written"]:
            package, tests = _places(row["written"], root)
            if not _git(root, "status", "--porcelain", "--", str(package)):
                continue
            if _tests_pass(tests):
                _git(root, "add", "--", str(package))
                ids = {"new": row["new_ids"], "gone": row["removed_ids"]}
                changed[name] = ids
            else:
                _git(root, "checkout", "HEAD", "--", str(package))
                _git(root, "clean", "-fdq", "--", str(package))
                skipped[name] = "its tests fail with the new list"
    return {"changed": changed, "skipped": skipped}


def _render(report: dict[str, Any], run_url: str, update: bool, limit: int) -> str:
    """Write the text with at most `limit` new ids for each provider."""
    lines = [
        "Our providers have datasets that our indexes do not list yet. The weekly "
        f"`Catalog refresh (scheduled)` workflow found them in [this run]({run_url}).",
        "",
        "This changes only the lists of what a provider offers; for `radar` that is "
        "the list of stations itself. To support a new dataset, somebody still runs "
        "`earthlens datasets curate`. The issue with the label `catalog-drift` lists "
        "the datasets that we support and that are gone.",
        "",
        "| Provider | New | Gone |",
        "|---|---|---|",
    ]
    changed = sorted(report["changed"].items())
    lines += [
        f"| `{n}` | {len(ids['new'])} | {len(ids['gone'])} |" for n, ids in changed
    ]
    for name, ids in changed:
        # The names come from outside. Without these two they cannot leave the block.
        new = [re.sub(r"[^\x20-\x5f\x61-\x7e]", "?", dataset) for dataset in ids["new"]]
        if new:
            more = [f"... and {len(new) - limit} more"] if len(new) > limit else []
            lines += ["", f"<details><summary>{name}: {len(new)} new</summary>", ""]
            lines += ["```text", *new[:limit], *more, "```", "", "</details>"]
    if report["skipped"]:
        lines += ["", "### Not updated in this run", ""]
        lines += [f"- `{n}`: {why}" for n, why in sorted(report["skipped"].items())]
    if update:
        lines += [
            "",
            "This describes the last run. What earlier runs changed for other providers "
            "is still part of this pull request.",
        ]
    # GitHub runs no CI for a pull request that a workflow opened.
    lines += ["", "To run CI, close and reopen this pull request."]
    return "\n".join(lines)


def body(report: dict[str, Any], run_url: str, update: bool) -> str:
    """Write the text of the pull request, shortened until GitHub accepts it.

    Args:
        report: The result of `check`.
        run_url: The address of the workflow run.
        update: Whether the pull request is already open, and so can hold
            changes of earlier runs.

    Returns:
        The text in Markdown.
    """
    texts = [_render(report, run_url, update, limit) for limit in _ID_LIMITS]
    return next((text for text in texts if len(text) <= _MAX_BODY), texts[-1])


def _commit(root: Path) -> bool:
    """Commit what is staged, and return whether there was anything."""
    staged = bool(_git(root, "diff", "--cached", "--name-only"))
    if staged:
        _git(
            root,
            "-c",
            "user.name=github-actions[bot]",
            "-c",
            "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "commit",
            "-q",
            "-m",
            TITLE,
        )
    return staged


def push(patch: Path, root: Path, update: bool) -> bool:
    """Commit the patch to the branch and push it.

    Args:
        patch: The changes, made against the commit that is checked out.
        root: The root of the repository.
        update: Whether the branch has an open pull request. Then a commit is
            added and everything else on the branch stays, for example a fix by
            a maintainer. Otherwise the branch starts again from this commit.

    Returns:
        Whether the patch holds any change.
    """
    base = _git(root, "rev-parse", "HEAD").strip()
    # The commit below must not land on the local `main`.
    _git(root, "switch", "-q", "--detach")
    _git(root, "apply", "--index", f"--include={_ALLOWED}", str(patch.resolve()))
    files = _git(root, "diff", "--cached", "--name-only", "-z").split("\0")[:-1]
    found = _commit(root)
    if found and update:
        fresh = _git(root, "rev-parse", "HEAD").strip()
        _git(root, "fetch", "-q", "origin", BRANCH)
        _git(root, "switch", "-q", "-C", BRANCH, "FETCH_HEAD")
        name = "user.name=github-actions[bot]"
        email = "user.email=41898282+github-actions[bot]@users.noreply.github.com"
        # Where both sides changed an index, the refreshed files below decide.
        merge = ("merge", "-q", "--no-edit", "-X", "theirs", base)
        _git(root, "-c", name, "-c", email, *merge)
        _git(root, "checkout", fresh, "--", *files)
        _commit(root)
        _git(root, "push", "-q", "origin", BRANCH)
    elif found:
        _git(root, "switch", "-q", "-C", BRANCH)
        # A branch of this name can be left over from a pull request that is closed.
        _git(root, "push", "-q", "--force", "origin", BRANCH)
    return found


def publish(folder: Path, root: Path) -> None:
    """Open the pull request, or update the one that is open.

    Args:
        folder: The folder with `changes.patch` and `report.json`.
        root: The root of the repository, at the commit that was refreshed.
    """
    fields = "--json=number,isCrossRepository"
    found = json.loads(_gh("pr", "list", f"--head={BRANCH}", "--state=open", fields))
    # Anybody can open one from a fork whose branch has the same name.
    numbers = [str(pr["number"]) for pr in found if not pr["isCrossRepository"]]
    if push(folder / "changes.patch", root, update=bool(numbers)):
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        text = body(report, os.environ["RUN_URL"], update=bool(numbers))
        if numbers:
            _gh("pr", "edit", numbers[0], "--body-file=-", text=text)
        else:
            create = ("pr", "create", "--base=main", f"--head={BRANCH}")
            _gh(*create, f"--title={TITLE}", "--body-file=-", text=text)


def main(argv: list[str]) -> int:
    """Run `refresh`, `check` or `publish`.

    Args:
        argv: The command-line arguments after the program name.

    Returns:
        0 when the command ran, 2 on a bad command line.
    """
    code = 0
    root = Path.cwd()
    temp = Path(os.environ["RUNNER_TEMP"])
    folder = temp / "catalog-refresh"
    if argv == ["refresh"]:
        rows = refresh(os.environ["PROVIDERS"], _writable())
        (temp / "refresh.json").write_text(json.dumps(rows), encoding="utf-8")
    elif argv == ["check"]:
        rows = json.loads((temp / "refresh.json").read_text(encoding="utf-8"))
        report = check(rows, _writable(), root)
        for name, why in report["skipped"].items():
            print(f"::warning::{name} is not updated: {why}")
        folder.mkdir(exist_ok=True)
        (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
        patch = folder.resolve() / "changes.patch"
        _git(root, "diff", "--cached", "--binary", f"--output={patch}")
        # Without a new dataset there is nothing to open a pull request for.
        new = any(ids["new"] for ids in report["changed"].values())
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as handle:
            handle.write(f"new={str(new).lower()}\n")
    elif argv == ["publish"]:
        publish(folder, root)
    else:
        name = Path(__file__).name
        print(f"usage: {name} refresh|check|publish", file=sys.stderr)
        code = 2
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
