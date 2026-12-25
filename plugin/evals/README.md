# Test cases for the plugin

Each folder here is one request to Claude, with checks on what it does. They are run with
[`claude plugin eval`](https://code.claude.com/docs/en/plugin-evals), which also runs every case without the plugin, to
show whether the plugin helps.

The cases cost tokens, and the live ones use real data services. Run them by hand before a release. They are not part of
CI.

## Run them

From the repository root. `--scaffold` lets a case copy its location file into place, and `--no-publish` keeps the report
on your computer.

**Cases without a shell** (tag `chat`). These run on any system. They cover what Claude should say or ask before it
downloads anything:

```bash
claude plugin eval plugin --tag chat --scaffold --no-publish --max-cost-usd 3
```

**Live cases** (tag `live`). These run commands and download data:

```bash
uv run --locked --extra s3 --extra ecmwf --extra gee \
    claude plugin eval plugin --tag live --scaffold --allow-tools Bash Write --no-publish --max-cost-usd 5
```

`uv run` puts the `earthlens` from this checkout on the path.

Live cases need Linux, macOS or WSL2, because Claude Code refuses to run a shell in a test on native Windows. Shell
commands also run in a network sandbox there. earthlens fetches CHIRPS over FTP, and it is not known yet whether the
sandbox lets that through.

Results go to `plugin/evals/results/`, which git ignores.

## Logins

Each case starts with an empty home folder and only a few of your environment variables. So a case has **no** provider
login unless you give it one, which is what the "no key" case needs.

- **Climate Data Store:** the case's `setup.sh` copies your key file into the case's home folder. `HOME` is already the
  empty one there, so take your own from the system:

  ```bash
  cp "$(getent passwd "$(id -u)" | cut -d: -f6)/.cdsapirc" "$HOME/.cdsapirc"
  ```

- **Earth Engine:** only variables that start with `EVAL_` reach a case. Export `EVAL_GEE_SERVICE_ACCOUNT` and
  `EVAL_GEE_SERVICE_KEY`, and say in the case's prompt that the login is in those two variables.

Never put a key in a case file.

## Add a case

1. Copy a folder. `prompt.md` holds the request and the limits, and `case.yaml` names the setup script.
2. Take location files from `files/`: a polygon (`basin.geojson`), the same polygon as a shapefile in UTM
   (`basin_utm.shp`), and a single point (`station.geojson`).
3. Tag it `chat` or `live`. A `chat` case must not list `Bash` in `allowed_tools`.
4. Add one file per check in `graders/`. Prefer checks on files and commands. Use an `llm` check only for wording.
