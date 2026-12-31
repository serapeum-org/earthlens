---
name: download-data
description: Download geographic and environmental data for an area with earthlens, and for a time range where the data has one. Covers satellite images, rainfall, temperature, weather, climate, air quality, elevation, soil, land cover, population, glaciers, rivers, the ocean, roads, buildings, borders, protected areas, sightings of animals and plants, earthquakes, floods, fires and other natural hazards. Use whenever the user wants to get such data for a place, given as a GeoJSON or shapefile, a bounding box, a point or a name, even if they do not name earthlens or a dataset. Use it before you write your own download from a public service such as OpenStreetMap, Overpass, geoBoundaries, Natural Earth or GBIF. Not for analysing or plotting data they already have.
---

# Download data with earthlens

Follow the steps in order. Do not start a download before steps 1 to 5 are settled.

## Rules for every step

- Never ask for a key, token or password in the chat. Never print or open a credential file or variable.
- Take dataset ids, variable names and options from the `earthlens` command, never from memory.
- Do not switch to another dataset, area or period without asking.
- Get a yes before a download that needs over about 1 GB, to transfer or on disk, or whose size you cannot estimate.
- When something still needs the user's answer, end the reply with that question. Do not give them a command or a script
  to run instead, even if you cannot run commands yourself.
- When a provider is down, say so. Do not work around it.
- Work with the `earthlens` command, the script and the guides here. Do not read earthlens' source code, and do not call
  a provider's service yourself.
- Stop at the checked files. Do not plot or analyse the data unless the user asked for that.

## 1. Settle the request

You need three things: an **area**, a **time range** and **what data**. Elevation needs no dates.

If something is missing, ask for everything in one message, before you run anything. Do not guess an area or a period.
If the user gives only a place name, suggest a bounding box and let them confirm it.

A single point has no area. Ask how large an area they want around it, or suggest a size and say what it is.

## 2. Check earthlens

```bash
earthlens download --help
python -c "from earthlens.core import __version__; print(__version__)"
```

- **Not found:** look for the project's own environment first, such as `.venv`, uv, pixi or conda. If there is none,
  offer to make one. Never install into the system Python. Ask before you install.
- **`No such command 'download'`, or a version older than the one in
  `${CLAUDE_PLUGIN_ROOT}/.claude-plugin/plugin.json`:** tell the user and offer to upgrade.

Use the same environment for every command below.

## 3. Read the area

For a file, run:

```bash
python "${CLAUDE_SKILL_DIR}/scripts/inspect_file.py" basin.geojson
```

It prints the CRS, the geometry types and the lon/lat box as west, south, east, north. Tell the user the CRS and the
box, so they can spot a wrong file. If the CRS is `null`, ask which one the file uses, unless the box is clearly
lon/lat.

`--aoi` takes a `.geojson`, `.json`, `.gpkg`, `.shp` or `.fgb` file in any CRS, a `W,S,E,N` box or a `lon,lat` point.
Put an equals sign before numbers, because a minus sign is otherwise read as an option: `--aoi=-75,4,-74,5`. A point
also needs `--buffer`, half the width of the box in degrees. Convert any other file type first.

## 4. Choose the dataset

Read [choosing-a-dataset.md](references/choosing-a-dataset.md) first. It says how to choose, and which guide has the
sources for the data that the user wants. Read that guide too, also when the user named the dataset: it has the options
and the traps of each source.

- **The user named one:** find its exact id with `earthlens datasets search <word> --json`. Search for one distinctive
  word, such as `chirps` or `sentinel`. The query is matched as one piece of text, so `ERA5 Land` finds nothing but
  `era5-land` does. Try other spellings, and `earthlens datasets list --provider <source> --json`, before you say that
  earthlens does not have it. Do not invent an id.
- **A source was skipped:** without its extra, `ecmwf` or `gee` is left out of every search. The only sign is
  `warning: skipped provider` on stderr. The dataset may well exist, so install the extra that the warning names, then
  look again.
- **The user only described the data**, such as "rainfall" or "a satellite image": offer two or three datasets with
  their differences, say which one you would pick, and stop there until they answer. Go on without asking only if they
  told you to choose, or if a single dataset meets what they asked for.
- **The user wants monthly or yearly values:** look for a dataset that has them. If there is none, download the shorter
  time step, then use the `summarise-data` skill. ERA5 datasets hold means, not totals: read the section "ERA5 time
  steps" of the atmosphere guide.

Then check the variable names, the dates and the area limits with `earthlens datasets show <source> <dataset> --json`.
If the request is outside them, say what is covered and ask how to go on.

## 5. Check the login, the extra and the size

1. Read [credentials.md](references/credentials.md) and check the login. If it is missing, link the setup page and
   stop.
2. `earthlens providers list --json` names the `extra` for each source. If it is not empty, install it in the same
   environment, e.g. `"earthlens[ecmwf]"`.
3. Run the download command from step 6 with `--dry-run`. It fetches nothing.

If `size_bytes` is `null`, the size is unknown. Work it out as `choosing-a-dataset.md` says under Size. Often that means
downloading one time step and multiplying. Tell the user the estimate.

If it is over about 1 GB to transfer or on disk, stop here. Give the size, suggest something smaller, such as a shorter
period or monthly data, and ask.

## 6. Download

```bash
earthlens download chc -d global-daily -v precipitation --start 2022-06-01 --end 2022-06-30 \
    --aoi basin.geojson --out data/chirps --json
```

- The result is one JSON object on stdout. The files are in `outputs`. Take them from there, not from the folder.
- **An empty `outputs` means that nothing was downloaded, even if the command succeeded.** The reason is on stderr.
- A long download can run in the background. ECMWF requests wait in a queue, so do not cancel and resend them.
- On an error, look it up in [troubleshooting.md](references/troubleshooting.md). Stop after the same error twice.

## 7. Check the files

```bash
python "${CLAUDE_SKILL_DIR}/scripts/inspect_file.py" FILE [FILE ...]
```

Compare the result with the request:

- **Dates:** is every time step there? Count the files or `steps`.
- **Area:** does `bbox` cover the requested box? A difference of one cell is normal.
- **Values:** is `cells_with_data` above zero, and are `min` and `max` believable for the unit? Cells without data are
  normal over the sea, or outside a polygon.
- **`nodata` is `null`:** the file cannot tell missing cells from real values, so `cells_with_data` counts them all. In
  `gee` files, missing cells are then 0. [imagery.md](references/imagery.md) has the options that prevent it.
- **Tables and points:** are `rows` or `features` above zero?

Report anything that does not match. Do not hide it or fix it silently.

## 8. Leave a script and report

Save the request as a short Python script beside the location file, so the user can run it again from any folder. Put
no credentials in it:

```python
from pathlib import Path

from earthlens.core import download

here = Path(__file__).parent
files = download(
    "chc",
    dataset="global-daily",
    variables=["precipitation"],
    start="2022-06-01",
    end="2022-06-30",
    aoi=here / "basin.geojson",
    path=here / "data" / "chirps",
)
print(files)
```

**Some sources have another name in Python.** Write `amazon-s3` for `s3`, and a hyphen in `eea-aq`, `risk-indicators`,
`sensor-community`, `sentinel-hub`, `solar-wind-atlas` and `usgs-water`.

Do not run the script, because that would download everything again. Then tell the user:

- the dataset, its source and why you chose it;
- the period, the area, the grid size and the unit;
- where the files and the script are;
- anything that could mislead them. For ERA5 and ERA5-Land, that a normal download has only 00, 06, 12 and 18 UTC,
  even though the catalog says hourly. For a polygon, whether the data was cut to its shape or only to its box:
  troubleshooting.md lists the sources that cut to the shape.
