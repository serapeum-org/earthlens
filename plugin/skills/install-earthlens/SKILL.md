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

## 1. Find the environment

Take the first one that the project has, and use the same one for every later command:

1. **A uv project:** it has `uv.lock`.
   - With a `.venv`: `uv run --no-sync earthlens ...`.
   - With its environment in another folder, which `VIRTUAL_ENV` names: `uv run --active --no-sync earthlens ...`. Add
     `--active` to `uv add` as well.
   - With neither, earthlens is not installed. Do not look with `uv run`, because that creates a `.venv`, and without
     `--no-sync` it installs the whole project.
2. **A pixi project:** it has `pixi.toml`, or `[tool.pixi]` in `pyproject.toml`. Use `pixi run --as-is earthlens ...`,
   which installs nothing.
3. **`.venv` or `venv`** in the project folder. Call its programs by their path: `.venv/bin/earthlens`, or
   `.venv\Scripts\earthlens.exe` on Windows.
4. **The active environment,** if `VIRTUAL_ENV` or `CONDA_PREFIX` is set. Do not use conda's `base`.

## 2. Check what is there

```bash
earthlens download --help
python -c "from earthlens.core import __version__; print(__version__)"
```

| Message | Meaning | What to do |
|---|---|---|
| `No module named earthlens`, or the command is not found | Not installed in this environment | Install it |
| `No such command 'download'` | Older than 0.36.0 | Upgrade it |
| A version older than the one in `${CLAUDE_PLUGIN_ROOT}/.claude-plugin/plugin.json` | The guides of this plugin may not fit | Tell the user, and offer to upgrade |
| `warning: skipped provider '...'`, or `cannot read the '...' catalog` | The extra of that source is missing, so its datasets were left out | Install the extra named in the warning and look again. Do not say that the dataset does not exist |
| `backend '...' is unavailable`, or `needs an SDK that is not installed` | The extra of that source is missing | Install the extra named in the message |
| `cannot import name 'EarthLens' from 'earthlens'` | Wrong import | Use `from earthlens.core import EarthLens` |

`earthlens providers list --json` names the `extra` of each source. An empty value means that none is needed. One of
these commands shows whether an extra is there, and changes nothing. If it would install nothing, the extra is there:

```bash
uv pip install --dry-run --python .venv "earthlens[ecmwf]"
.venv/bin/python -m pip install --dry-run "earthlens[ecmwf]"
```

## 3. Check Python

earthlens needs Python 3.11.5 or newer: `python --version`. If there is none, or only an older one, offer
[uv](https://docs.astral.sh/uv/getting-started/installation/), which brings its own Python, or link the
[Python downloads](https://www.python.org/downloads/). Let the user install either of them.

## 4. Ask, then install

Take the first row that fits:

| The project has | Command |
|---|---|
| `uv.lock` | `uv add earthlens` |
| `pixi.toml`, or `[tool.pixi]` in `pyproject.toml` | `pixi add --pypi earthlens`. If it has no Python yet, `pixi add python` first |
| `.venv`, `venv` or an active environment, with uv on this computer | `uv pip install --python .venv --upgrade earthlens` |
| The same, without uv | `.venv/bin/python -m pip install --upgrade earthlens` |
| No environment, or only conda's `base` | `uv venv --python 3.12`, or `python3 -m venv .venv`, and then as for `.venv` |

`.venv` stands for the folder of the environment, here and in step 2: write `venv` or the path in `VIRTUAL_ENV` or
`CONDA_PREFIX` where it has another name.

- **Do not install into the `.venv` of a uv project directly.** The next `uv sync` removes it again.
- **With an extra:** write `"earthlens[ecmwf]"` in place of `earthlens`. Add only the extras that this request needs.
- **To upgrade in a uv project:** `uv add --upgrade-package earthlens earthlens`. With pixi: `pixi upgrade earthlens`.
- It takes about 500 MB on disk.

## 5. Check again

Repeat step 2. Then tell the user the version, and which environment has it. If this was part of a request for data, go
on with that request.
