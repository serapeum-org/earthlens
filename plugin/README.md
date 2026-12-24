# earthlens plugin for Claude Code

Ask for Earth data in plain words and get checked files back. You give an area, a time range and a description of the
data. The plugin tells Claude how to find the dataset and download it with
[earthlens](https://github.com/serapeum-org/earthlens).

> **Status: in development.** The structure and the reference guides are here. The download workflow itself is still a
> stub, so the skill does not start on its own yet.

## Requirements

- Claude Code
- Python 3.11 or newer
- An account with the data provider, for the providers that need one. Many need none.

## Try it from a local checkout

```bash
claude --plugin-dir ./plugin
```

Then run `/earthlens:download-data`.

## Layout

```
plugin/
  .claude-plugin/plugin.json      name, version and description
  skills/download-data/
    SKILL.md                      the workflow
    references/                   guides that Claude opens when it needs them
```

## Check a change

```bash
claude plugin validate plugin --strict
```

## License

GPL-3.0-only, the same as earthlens.
