# Test cases for the plugin

Each folder here is one request to Claude, with checks on what it does. They are run with
[`claude plugin eval`](https://code.claude.com/docs/en/plugin-evals), which also runs every case without the plugin, to
show whether the plugin helps.

The cases cost tokens, and the live ones use real data services. Run them by hand before a release. They are not part
of CI.

## Run them

From the repository root. `--scaffold` lets a case copy its location file into place, and `--no-publish` keeps the
report on your computer.

**Cases without a shell** (tag `chat`). These run on any system. They cover what Claude should say or ask before it
downloads anything:

```bash
claude plugin eval plugin --tag chat --scaffold --no-publish --max-cost-usd 3
```

**Live cases** (tag `live`). These run commands and download data. They need no login:

```bash
uv run --locked --no-dev --extra s3 --extra stac --extra fdsn --extra ecmwf --extra gee \
    claude plugin eval plugin --tag live --scaffold --no-publish --max-cost-usd 10 \
    --allow-tools Bash Write \
    "WebFetch(domain:copernicus-dem-90m.s3.eu-central-1.amazonaws.com)" \
    "WebFetch(domain:earth-search.aws.element84.com)" \
    "WebFetch(domain:sentinel-cogs.s3.us-west-2.amazonaws.com)" \
    "WebFetch(domain:earthquake.usgs.gov)"
```

`uv run` puts the `earthlens` from this checkout on the path.

**Live cases with a login** (tag `live-key`). Use the same command with `--tag live-key`, and allow these domains:

| Source | Domains |
|---|---|
| `ecmwf` | `cds.climate.copernicus.eu`, `object-store.os-api.cci2.ecmwf.int` |
| `gee` | `earthengine.googleapis.com`, `earthengine-highvolume.googleapis.com`, `iamcredentials.googleapis.com`, `oauth2.googleapis.com`, `storage.googleapis.com`, `www.googleapis.com` |

Live cases run in a sandbox, which has three effects:

- They need Linux, macOS or WSL2. Claude Code refuses to run a shell in a test on native Windows.
- They only reach the domains in `--allow-tools`, and only over HTTPS. **`chc` cannot work there**, because earthlens
  fetches it over FTP. See "By hand" below.
- They cannot read your home folder. Keep the checkout, its environment and its Python somewhere else.

> The live cases have not run in the sandbox yet. Their requests were tried by hand outside it, except ERA5 with a
> login.

Results go to `plugin/evals/results/`, which git ignores.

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

- **Earth Engine:** only variables that start with `EVAL_` reach a case. Export `EVAL_GEE_SERVICE_ACCOUNT` and
  `EVAL_GEE_SERVICE_KEY`, and ask in the case's prompt to give them to earthlens as `GEE_SERVICE_ACCOUNT` and
  `GEE_SERVICE_KEY`. Keep the key file outside your home folder, because the sandbox cannot read it there.

Never put a key in a case file.

## Add a case

1. Copy a folder. `prompt.md` holds the request and the limits, and `case.yaml` names the setup script.
2. Take location files from `files/`: a polygon (`basin.geojson`), the same polygon as a shapefile in UTM
   (`basin_utm.shp`), and a single point (`station.geojson`).
3. Tag it `chat`, `live` or `live-key`. A `chat` case must not list `Bash` in `allowed_tools`.
4. Add one file per check in `graders/`. Prefer checks on files and commands. Use an `llm` check only for wording.
