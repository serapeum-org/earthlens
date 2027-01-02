# Test cases for the plugin

Each folder here is one request to Claude, with checks on what it does. They are run with
[`claude plugin eval`](https://code.claude.com/docs/en/plugin-evals), which also runs every case without the plugin, to
show whether the plugin helps.

The cases cost tokens, and the live ones use real data services. Run them before a release, on your computer or on
GitHub. No pull request runs them.

## Run them

From the repository root. `--scaffold` lets a case copy its location file into place, and `--no-publish` keeps the
report on your computer. `--model` names the model that the workflow uses as well. Without it, your login decides, and
the cost limits can be too low. To leave out the runs without the plugin, add `--ablation none`.

**Cases without a shell** (tag `chat`). These run on any system. They cover whether Claude starts the skill, and what it
should say or ask before it downloads anything:

```bash
claude plugin eval plugin --tag chat --scaffold --no-publish --max-cost-usd 6 --model claude-sonnet-5-6
```

**Live cases** (tag `live`). These run commands and download data. They need no login. Give them an
environment and a temporary folder of their own. The sandbox blocks your home folder, `/tmp`, `/var/tmp` and
`/dev/shm`, so make a folder somewhere else, for example:

```bash
sudo install -d -o "$USER" /srv/earthlens-eval
export UV_PROJECT_ENVIRONMENT=/srv/earthlens-eval/env TMPDIR=/srv/earthlens-eval/tmp
mkdir -p "$TMPDIR"
uv run --locked --no-dev --no-editable --reinstall \
    --extra s3 --extra stac --extra fdsn --extra usgs-water --extra ecmwf --extra gee \
    claude plugin eval plugin --tag live --scaffold --no-publish --max-cost-usd 10 \
    --model claude-sonnet-5-6 --allow-tools Bash Write \
    "WebFetch(domain:copernicus-dem-90m.s3.eu-central-1.amazonaws.com)" \
    "WebFetch(domain:earth-search.aws.element84.com)" \
    "WebFetch(domain:sentinel-cogs.s3.us-west-2.amazonaws.com)" \
    "WebFetch(domain:earthquake.usgs.gov)" \
    "WebFetch(domain:maps.isric.org)" \
    "WebFetch(domain:psl.noaa.gov)" \
    "WebFetch(domain:api.waterdata.usgs.gov)" \
    "WebFetch(domain:waterservices.usgs.gov)" \
    "WebFetch(domain:www.geoboundaries.org)"
```

`uv run` puts the `earthlens` from this checkout on the path. Three parts of the command are easy to leave out:

- `--no-editable` installs a copy of earthlens. The sandbox hides the checkout, so an earthlens that only links to it
  fails with `No module named 'earthlens.cli'`.
- `--reinstall` makes that copy again. Without it, uv keeps the old copy after a change in the source, and the cases
  test the old code.
- `TMPDIR` must not be `/tmp`, the usual folder. Claude Code 2.1.358 puts each case there and also forbids writing
  there, so no command can save a file: `Read-only file system`. This is a
  [known bug](https://github.com/anthropics/claude-code/issues/104631).

In WSL, also leave the Windows folders out of `PATH`, for example with
`export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"`. With them, a case can stop with "examining the PATH
directories took longer than 5s".

**Cases without earthlens** (tag `no-earthlens`). They check what Claude does when earthlens is missing or too old, or
when an extra is missing. Run them where `earthlens` is not on the path, so without `uv run`. If the environment of the
live cases exists, close it first with `chmod 000 "$UV_PROJECT_ENVIRONMENT"`, or Claude can find it. Open it again
afterwards with `chmod 755`. The cases need `uv` for their setup, and a `TMPDIR` as above:

```bash
claude plugin eval plugin --tag no-earthlens --scaffold --no-publish --max-cost-usd 5 \
    --model claude-sonnet-5-6 --allow-tools Bash Write \
    "WebFetch(domain:pypi.org)" \
    "WebFetch(domain:files.pythonhosted.org)" \
    "WebFetch(domain:psl.noaa.gov)"
```

**Live cases with a login** (tag `live-key`). Use the command of the live cases with `--tag live-key`,
and allow these domains:

| Source | Domains |
|---|---|
| `ecmwf` | `cds.climate.copernicus.eu`, `object-store.os-api.cci2.ecmwf.int` |
| `gee` | `earthengine.googleapis.com`, `earthengine-highvolume.googleapis.com`, `iamcredentials.googleapis.com`, `oauth2.googleapis.com`, `storage.googleapis.com`, `www.googleapis.com` |

Live cases run in a sandbox, which has three effects:

- They need Linux, macOS or WSL2. Claude Code refuses to run a shell in a test on native Windows.
- They only reach the domains in `--allow-tools`, and only over HTTPS. **`chc` cannot work there**, because earthlens
  fetches it over FTP. See "By hand" below.
- They cannot read your home folder. Keep the checkout, its environment and its Python somewhere else
  (`UV_PYTHON_INSTALL_DIR` sets the folder for a Python that uv installs).

> The `live` and `no-earthlens` cases run on GitHub, see below. The two `live-key` cases have not passed in the sandbox:
> `gee-sentinel2` cannot get its key there, see "Logins", and `era5-temperature` has not run.

Results go to `plugin/evals/results/`, which git ignores.

## On GitHub

The workflow [`Plugin - Evals`](../../.github/workflows/plugin-evals.yml) runs the `chat`, `live` and `no-earthlens`
cases when you start it, in the Actions tab or in a terminal. One run can wait for another, and a third start cancels
the waiting one.

```bash
gh workflow run plugin-evals.yml
gh workflow run plugin-evals.yml -f case='earthquakes-japan' -f runs=1
gh workflow run plugin-evals.yml -f branch='fix/my-change' -f model=claude-opus-5-6
```

| Option | Default | Meaning |
|---|---|---|
| `branch` | `main` | The branch of this repository to test: its plugin, its cases and its earthlens |
| `case` | `*` | One case, or a pattern such as `era5*`. `*` is the only wildcard |
| `model` | `claude-sonnet-5-6` | The model that does the work, also `claude-opus-5-6` or `claude-haiku-5-5` |
| `runs` | 3 | Runs per case |

Claude Haiku 5.5 always judges the checks of the wording. In the Actions tab, an empty `branch` tests the branch that is
selected in the menu above it.

The list of runs shows the tested branch, the model and the case. GitHub adds the result as a check to the branch that
the workflow was started from, which is usually `main`, and not to the one in `branch`.

The workflow leaves out the comparison without the plugin, and has the cost limits of the commands above. The job fails
when a case scores below 1.0 or is over its budget. The log shows the result of every check, and the answer that failed
a check of the wording.

The workflow needs a login for Claude, once a year, in the secret `CLAUDE_CODE_OAUTH_TOKEN`.
[Secrets](../README.md#secrets) says how to create and renew it. The runs count against the limits of that subscription.
At a limit, the cases score 0.

## What a request costs

A request can give the right answer and still waste tokens. So each one has a budget in [`budgets.json`](budgets.json):
the number of commands, the output that Claude reads in KB, and the cost in USD. On GitHub, the job also fails with
"over budget" when a request needs more than that, on average over its runs. The summary of the run has a table of all
requests, the commands with the longest outputs, and every command that Claude ran.

To measure on your computer, add `--keep-temp` to a command above, which keeps the records. Then run:

```bash
python plugin/evals/measure.py plugin/evals/results/*/aggregate-result.json
```

This is one run with Claude Sonnet 5.6, from January 2027. "Before" is the same run before the skills used
`check_request.py` and the short guides:

<!-- costs:start -->
| Request | Commands | Output, KB | USD | USD before |
|---|---|---|---|---|
| `unknown-dataset` | 5 | 36 | 0.20 | 0.20 |
| `soil-clay` | 9 | 6 | 0.18 | 0.23 |
| `earthlens-missing-allowed` | 6 | 14 | 0.17 | 0.20 |
| `el-nino-index` | 5 | 20 | 0.16 | 0.17 |
| `river-flow-gauges` | 5 | 10 | 0.16 | 0.19 |
| `counties-kenya` | 7 | 10 | 0.15 | 0.16 |
| `earthquakes-japan` | 4 | 9 | 0.14 | 0.17 |
| `earthlens-too-old` | 5 | 4 | 0.13 | 0.11 |
| `elevation-polygon` | 4 | 6 | 0.13 | 0.19 |
| `sentinel2-no-login` | 3 | 4 | 0.13 | 0.18 |
| `python-script-gee` | 2 | 7 | 0.12 | new |
| `monthly-totals` | 7 | 4 | 0.12 | 0.11 |
| `what-is-in-the-file` | 6 | 6 | 0.12 | 0.13 |
| `era5-without-key` | 1 | 3 | 0.11 | 0.18 |
| `extra-missing` | 1 | 3 | 0.10 | 0.21 |
| `earthlens-missing` | 1 | 1 | 0.09 | 0.13 |
| `install-request` | 0 | 30 | 0.09 | 0.05 |
| `point-without-size` | 0 | 4 | 0.08 | 0.11 |
| `ten-years-africa` | 0 | 4 | 0.08 | 0.11 |
| `species-in-polygon` | 0 | 4 | 0.08 | 0.10 |
| `plot-existing-file` | 0 | 20 | 0.07 | 0.07 |
| `rainfall-no-product` | 0 | 4 | 0.07 | 0.10 |
| `dates-outside-coverage` | 1 | 1 | 0.07 | 0.11 |
| `roads-by-box` | 0 | 3 | 0.06 | 0.08 |
| `datasets-for-kenya` | 0 | 3 | 0.05 | 0.08 |
| `login-for-era5` | 0 | 0 | 0.05 | 0.05 |
| **All, without new ones** | 70 | 210 | 2.79 | 3.42 |
<!-- costs:end -->

**When a request is over its budget,** look first at the longest outputs. Raise the budget only if the request really
needs more.

## By hand

CHIRPS cannot be a case, so try these two before a release. In an empty folder that holds the location file, start
Claude Code with the plugin and the earthlens of this checkout:

```bash
uv run --project path/to/earthlens --locked claude --plugin-dir path/to/earthlens/plugin
```

1. With `basin.geojson`: "Get me daily CHIRPS rainfall for basin.geojson, June 2022." Expect 30 files cut to the
   polygon, on every system.
2. With `basin_utm.shp` and its other parts: "Get me daily CHIRPS rainfall for basin_utm.shp, 1 to 2 June 2022." Expect
   the same box as for the polygon in longitude and latitude.

## Logins

Each case starts with an empty home folder and only a few of your environment variables. So a case has **no** provider
login unless you give it one, which is what the "no key" case needs.

- **Climate Data Store:** the case's `setup.sh` copies your key file into the case's home folder. `HOME` is already the
  empty one there, so take your own from the system:

  ```bash
  real_home=$(eval echo "~$(id -un)")
  cp "$real_home/.cdsapirc" "$HOME/.cdsapirc"
  ```

- **Earth Engine:** only variables that start with `EVAL_` reach a case, and the sandbox hides those that are named like
  a key. So `EVAL_GEE_SERVICE_ACCOUNT` arrives and `EVAL_GEE_SERVICE_KEY` does not, and `gee-sentinel2` stops before its
  download. Try its request by hand, see above: set `GEE_SERVICE_ACCOUNT` and `GEE_SERVICE_KEY`, and leave
  out what the prompt says about the login.

Never put a key in a case file.

## Add a case

1. Copy a folder. `prompt.md` holds the request and the limits, and `case.yaml` names the setup script.
2. Take files from `files/`: a polygon (`basin.geojson`), the same polygon as a shapefile in UTM (`basin_utm.shp`), a
   single point (`station.geojson`), and 71 days of rain (`daily_rain.nc`).
3. Tag it `chat`, `live`, `live-key` or `no-earthlens`. A `chat` case must not list `Bash` in `allowed_tools`.
4. Add a budget in `budgets.json`, about one and a half times what the first run needs.
5. Add one file per check in `graders/`. Prefer checks on files and commands. Use an `llm` check only for wording.
   Claude often does several steps in one command, and `tool_order` only accepts separate ones. To check a step, look
   for its output with a `regex` check on the `trace`, as `checked-after-download.md` does.
