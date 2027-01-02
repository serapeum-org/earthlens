---
name: install-earthlens
description: Check, install or upgrade earthlens, and the extra package that one of its data sources needs. Use when the user wants to install or update earthlens, when the `earthlens` command or module is not found, when it has no `download` command, or when a source is skipped or unavailable because its extra is missing.
allowed-tools: Bash(earthlens datasets search *), Bash(earthlens datasets show *)
hooks:
  PreToolUse:
    - matcher: Bash|PowerShell|Read
      hooks:
        - type: command
          command: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py" 2>/dev/null || python "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py"
          timeout: 10
          onFailure: continue
  PostToolUse:
    - matcher: Bash|PowerShell
      hooks:
        - type: command
          command: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py" 2>/dev/null || python "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py"
          timeout: 10
          onFailure: continue
  PostToolUseFailure:
    - matcher: Bash|PowerShell
      hooks:
        - type: command
          command: python3 "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py" 2>/dev/null || python "${CLAUDE_PLUGIN_ROOT}/scripts/guard.py"
          timeout: 10
          onFailure: continue
---

# Install or upgrade earthlens

- **Ask before you install, upgrade or create anything**, and name the command. Go on without asking only if the user
  already said that you may install what you need.
- Never install into the system Python. Never use `sudo`, `--user` or `--break-system-packages`.
- Do not get the data in another way because earthlens is missing.
- Never ask for a key, token or password in the chat. Never print or open a credential file or variable.

## 1. Look

Add the source if the request needs one, such as `ecmwf`. Write `python` where `python3` does not exist:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check_request.py" ecmwf
```

Run it, do not read it. It changes nothing. It finds the environment that the project uses, and prints one JSON object:

- `fix`: earthlens or the extra is missing or too old. It has the command that fits this project.
- `ask`: earthlens is older than this plugin. Ask the user whether to upgrade it.
- `earthlens`: the `version`, and the `program` and `python` of the environment. Use these for every later command.

If there is no Python at all, link [uv](https://docs.astral.sh/uv/getting-started/installation/), which brings its own
Python, or the [Python downloads](https://www.python.org/downloads/). Let the user install either of them.

## 2. Ask, then install

Show the user the command from `fix`, which environment it changes, and that it takes about 500 MB on disk. After a
yes, run it in the folder of the project.

- **Do not change the command to install into the `.venv` of a uv project directly.** The next `uv sync` removes it
  again.
- Add only the extras that this request needs.
- In a project with uv or pixi, the command also changes `pyproject.toml` and the lock file. Say so.

## 3. Check again

Repeat step 1. Then tell the user the version, and which environment has it. If this was part of a request for data, go
on with that request.

## Messages of earthlens about its installation

| Message | Meaning |
|---|---|
| `No module named earthlens`, or the command is not found | Not installed in this environment |
| `No such command 'download'` | Older than 0.36.0 |
| `warning: skipped provider '...'`, or `cannot read the '...' catalog` | The extra of that source is missing, so its datasets were left out. Install it and look again. Do not say that the dataset does not exist |
| `backend '...' is unavailable`, or `needs an SDK that is not installed` | The extra of that source is missing |
| `cannot import name 'EarthLens' from 'earthlens'` | Wrong import. Use `from earthlens.core import EarthLens` |
