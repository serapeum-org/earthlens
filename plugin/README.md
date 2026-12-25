# earthlens plugin for Claude Code

Ask for Earth data in plain words and get checked files back. You give an area, a time range and a description of the
data. The plugin tells Claude how to find the dataset and download it with
[earthlens](https://github.com/serapeum-org/earthlens).

> **Status: in development.** The plugin needs `earthlens download`, which is not in a released version yet. Until the
> next release, use it with earthlens installed from this repository.

## Requirements

- Claude Code
- Python 3.11 or newer
- An account with the data provider, for the providers that need one. Many need none.

## Try it from a local checkout

```bash
claude --plugin-dir ./plugin
```

Then ask for data, for example:

> Get me daily CHIRPS rainfall for `basin.geojson`, June 2022.

You can also start the skill yourself with `/earthlens:download-data`.

## Layout

```
plugin/
  .claude-plugin/plugin.json      name, version (set by the release) and description
  skills/download-data/
    SKILL.md                      the workflow
    references/                   guides that Claude opens when it needs them
    scripts/inspect_file.py       reports what is in a location file or a downloaded file
```

## Check a change

```bash
claude plugin validate plugin --strict
```

## License

GPL-3.0-only, the same as earthlens.
