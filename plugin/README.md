# earthlens plugin for Claude Code

Ask for Earth data in plain words and get checked files back. You give an area, a time range and a description of the
data. The plugin tells Claude how to find the dataset and download it with
[earthlens](https://github.com/serapeum-org/earthlens).

## Install

```
/plugin marketplace add serapeum-org/marketplace
/plugin install earthlens@serapeum
```

This works from the first earthlens release after 0.36.0. The
[documentation page](https://github.com/serapeum-org/earthlens/blob/main/docs/claude-code-plugin.md) has more on using
and updating it.

## Requirements

- Claude Code
- Python 3.11.5 or newer, with an earthlens at least as new as the plugin
- An account with the data provider, for the providers that need one. Many need none.

## Try it from a local checkout

```bash
uv run --locked --extra ecmwf --extra gee claude --plugin-dir ./plugin
```

`uv run` gives Claude the earthlens of the same checkout. The guides describe that one, and it can be ahead of the last
release. Then ask for data, for example:

> Get me daily CHIRPS rainfall for `basin.geojson`, June 2022.

Claude picks the skill for your request. You can also start one yourself:

| Skill | What it does |
|---|---|
| `/earthlens:download-data` | Downloads data, checks it, and saves a script. It uses the next four where it needs them |
| `/earthlens:install-earthlens` | Finds, installs or upgrades earthlens, and the extra package of a source |
| `/earthlens:find-dataset` | Finds and compares datasets |
| `/earthlens:set-up-login` | Checks the login of a source, and explains how to set it up |
| `/earthlens:check-files` | Says what is in a file, and whether it is complete and plausible |
| `/earthlens:summarise-data` | Makes daily, monthly, seasonal or yearly values |
| `/earthlens:use-in-python` | Writes Python code with earthlens, for a script, notebook or program |

## Layout

```
plugin/
  .claude-plugin/plugin.json      name, version (set by the release) and description
  skills/                         one folder per skill, each with the instructions in SKILL.md
    download-data/references/     the size of a download, and what to do on an error
    find-dataset/references/      one short guide per topic, of which Claude opens one or two
    use-in-python/references/     averages while downloading, and points and polygons in Earth Engine
    check-files/scripts/          inspect_file.py reports what is in a file
    summarise-data/scripts/       summarise.py makes one file per day, month, season or year
    install-earthlens/, set-up-login/
  scripts/                        shared by the skills
    check_request.py              checks a whole request before a download, with one command
    guard.py                      the hook that stops dangerous and wasteful commands
    facts.json                    logins, sizes and warnings per source, for both scripts
  evals/                          requests to Claude with checks and a budget, run by hand
  tests/                          tests for the scripts, the version, and the names the skills use
```

## What the scripts take over

Text in a skill is only advice, which Claude can forget in a long session. What must not go wrong is in the scripts.

**`check_request.py`** takes the arguments of `earthlens download`. It finds the Python of the project, and checks
earthlens, the extra, the login, the location file, the dataset, its dates and the size. It prints one small JSON
object: what to fix, what to ask, and the warnings that the user has to see. It downloads nothing, and it only looks
whether a login exists.

**`guard.py`** is a [hook](https://code.claude.com/docs/en/hooks). Claude Code runs it before and after each shell
command, and before it opens a file, but only in a session that started a skill of this plugin. It refuses a command
that

- shows a login, or opens the file of one;
- installs into the Python of the system;
- prints the whole catalog of a large source, or searches without a limit;
- downloads something that `check_request.py` did not check in this session;
- has failed twice already.

Before a download above 1 GB, it makes Claude Code ask you, whatever Claude decided. It lets every command through that
it cannot understand, and it stops nothing when it fails itself. It remembers the checks and failures of a session in a
folder `earthlens-guard-...` in the temporary folder of your system.

**To add a warning** for a source, add it to `warnings` in `facts.json`. It is shown when the source fits, and also
`datasets`, `variables`, `polygon`, `box`, `west_of_zero` and `unless_option`, if it has them.

## Check a change

```bash
claude plugin validate plugin --strict
uv run --locked --extra ecmwf --extra gee pytest -c pyproject.toml plugin/tests
```

The tests in `tests/` run in their own workflow, `.github/workflows/plugin.yml`.

## Release

The plugin is released together with earthlens and has the same version number. When all packages are on PyPI, the
`marketplace` job in `.github/workflows/pypi-release.yml` opens a pull request in
[serapeum-org/marketplace](https://github.com/serapeum-org/marketplace). Users get the new version once that is merged.

The job needs the secret `MARKETPLACE_TOKEN`, see below.

## Secrets

Two workflows need a token that GitHub does not provide by itself. Both tokens are secrets of the organization
`serapeum-org`.

| Secret | Kind of token | Scope | Lasts |
|---|---|---|---|
| `MARKETPLACE_TOKEN` | GitHub, classic | `public_repo` | as long as you choose |
| `MARKETPLACE_TOKEN` | or GitHub, fine-grained | **Contents** and **Pull requests**, read and write | 366 days at most, by default |
| `CLAUDE_CODE_OAUTH_TOKEN` | Claude, from `claude setup-token` | nothing to choose | one year |

**Who can use them:** both are saved for all repositories. So everyone who can push to any repository of the
organization can use them in a workflow, also a collaborator from outside. Only this repository needs them today. To
limit a secret to it, use `--repos earthlens` instead of `--visibility all` in the commands below.

Never put a token in a file, an issue or a chat.

### `MARKETPLACE_TOKEN`

The `marketplace` job in `pypi-release.yml` uses it after a release, to create the branch, the commit and the pull
request in `serapeum-org/marketplace`. The token that a workflow gets by itself only works in its own repository.
Without the secret, the job only warns, and the `ref` in the marketplace has to be changed by hand. With an expired
token, the job fails: renew the token and run the job again.

Create one of these two kinds, from an account that can push to the marketplace:

- **[Classic token](https://github.com/settings/tokens/new?scopes=public_repo&description=earthlens-marketplace):** tick
  only `public_repo`. It can write to every public repository that the account can write to. If the marketplace ever
  becomes private, the token needs the full `repo` scope.
- **[Fine-grained token](https://github.com/settings/personal-access-tokens/new):** it can do less if it leaks. Choose
  `serapeum-org` as the resource owner, only the repository `marketplace`, and read and write access to **Contents** and
  **Pull requests**.

```bash
gh secret set MARKETPLACE_TOKEN --org serapeum-org --visibility all
```

### `CLAUDE_CODE_OAUTH_TOKEN`

The workflow `Plugin - Evals` (`plugin-evals.yml`) uses it to run Claude with a Claude subscription. Without the secret,
the workflow fails. Run `claude setup-token` in your own terminal, approve it in the browser, and copy the token that it
prints:

```bash
claude setup-token
gh secret set CLAUDE_CODE_OAUTH_TOKEN --org serapeum-org --visibility all
```

The token has no scopes to choose. It needs a paid Claude plan, and it runs Claude in the name of that account, so the
test requests count against the account's limits. It cannot start Remote Control sessions or use the connectors of
claude.ai.

### Save or renew a secret

- The commands above ask for the token, so it does not end up in the history of your terminal. Use the same command to
  renew it.
- Keep `--visibility all` or `--repos earthlens`. Without either, only private repositories get the secret, and this one
  is public.
- Your GitHub login needs the scope `admin:org`. `gh auth refresh -s admin:org` adds it.
- A secret of the same name in a repository wins over the one of the organization. Delete it there, or a renewed token
  has no effect: `gh secret delete MARKETPLACE_TOKEN -R serapeum-org/earthlens`.

## License

GPL-3.0-only, the same as earthlens.
