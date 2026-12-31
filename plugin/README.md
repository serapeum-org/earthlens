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
- Python 3.11 or newer, with an earthlens at least as new as the plugin
- An account with the data provider, for the providers that need one. Many need none.

## Try it from a local checkout

```bash
uv run --locked --extra ecmwf --extra gee claude --plugin-dir ./plugin
```

`uv run` gives Claude the earthlens of the same checkout. The guides describe that one, and it can be ahead of the last
release. Then ask for data, for example:

> Get me daily CHIRPS rainfall for `basin.geojson`, June 2022.

You can also start the skill yourself with `/earthlens:download-data`. A second skill, `/earthlens:summarise-data`,
turns files with many time steps into daily, monthly, seasonal or yearly values.

## Layout

```
plugin/
  .claude-plugin/plugin.json      name, version (set by the release) and description
  skills/download-data/
    SKILL.md                      the workflow
    references/                   guides that Claude opens when it needs them
    scripts/inspect_file.py       reports what is in a location file or a downloaded file
  skills/summarise-data/
    SKILL.md                      how to choose a summary, and what to report
    scripts/summarise.py          makes one file per day, month, season or year
  evals/                          requests to Claude with checks, run by hand
  tests/                          tests for the scripts, the version, and the names the skills use
```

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

The job needs the secret `MARKETPLACE_TOKEN`: a fine-grained token for that repository only, with read and write access
to contents and pull requests. Without it, the job only warns, and the `ref` there has to be changed by hand. When the
token has expired, the job fails: renew the token and run the job again.

## License

GPL-3.0-only, the same as earthlens.
