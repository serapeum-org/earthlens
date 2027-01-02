---
name: download-data
description: Download geographic and environmental data for an area with earthlens, and for a time range where the data has one. Covers satellite images, rainfall, temperature, weather, climate, air quality, elevation, soil, land cover, population, glaciers, rivers, the ocean, roads, buildings, borders, protected areas, sightings of animals and plants, earthquakes, floods, fires and other natural hazards. Use whenever the user wants to get such data for a place, given as a GeoJSON or shapefile, a bounding box, a point or a name, even if they do not name earthlens or a dataset. Use it before you write your own download from a public service such as OpenStreetMap, Overpass, geoBoundaries, Natural Earth or GBIF. Not for analysing or plotting data they already have.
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

# Download data with earthlens

Follow the steps in order, and settle steps 1 to 3 before you download. Other skills do parts of the work. **Start each
of them when its step comes,** because their instructions are left out here.

## Rules for every step

- Never ask for a key, token or password in the chat. Never print or open a credential file or variable.
- Take dataset ids, variable names and options from the `earthlens` command, never from memory.
- Do not switch to another dataset, area or period without asking.
- Get a yes before a download that needs over about 1 GB, to transfer or on disk, or whose size you cannot estimate.
- When something still needs the user's answer, end the reply with that question. Do not give them a command or a script
  to run instead, even if you cannot run commands yourself.
- When a provider is down, say so. Do not work around it.
- Do not read earthlens' source code, and do not call a provider's service yourself.
- Do not plot or analyse the data unless the user asked for that.

## 1. Settle the request

You need three things: an **area**, a **time range** and **what data**. Elevation needs no dates.

If something is missing, ask for everything in one message, before you run anything. Do not guess an area or a period.
If the user gives only a place name, suggest a bounding box and let them confirm it. A single point has no area: ask how
large an area they want around it, or suggest a size and say what it is.

## 2. Prepare

1. **earthlens:** run both commands. If one fails, or the version is older than in
   `${CLAUDE_PLUGIN_ROOT}/.claude-plugin/plugin.json`, use the `install-earthlens` skill.

   ```bash
   earthlens download --help
   python -c "from earthlens.core import __version__; print(__version__)"
   ```

2. **The location file:** use the `check-files` skill to read its CRS and box, and tell the user both.
3. **The dataset:** use the `find-dataset` skill first, even if the user named it or you know one. It has the options
   and traps of the source. If it offers a choice, stop until the user answers.
4. **The login:** if the dataset needs one, use the `set-up-login` skill. If it is missing, link the setup page and
   stop.
5. **The extra:** `earthlens providers list --json` names the `extra` of the source. If it is not installed, use the
   `install-earthlens` skill now. `--dry-run` does not notice every missing extra.

`--aoi` takes a `.geojson`, `.json`, `.gpkg`, `.shp` or `.fgb` file in any CRS, a `W,S,E,N` box or a `lon,lat` point.
Put an equals sign before numbers, as in `--aoi=-75,4,-74,5`, or a minus sign is read as an option. A point also needs
`--buffer`, half the width of the box in degrees. Convert other file types first.

## 3. Check the size

Run the command from step 4 with `--dry-run`, which fetches nothing. If `size_bytes` is `null`, work the size out as
[download-size.md](references/download-size.md) says. Tell the user the estimate. Above about 1 GB, stop here, suggest
a shorter period or monthly data, and ask.

## 4. Download

```
earthlens download SOURCE -d DATASET -v VARIABLE --start 2022-06-01 --end 2022-06-30 \
    --aoi basin.geojson --out data/NAME --json
```

- The files are in `outputs` of the JSON object on stdout.
- **An empty `outputs` means that nothing was downloaded, even if the command succeeded.** The reason is on stderr.
- A long download can run in the background. ECMWF requests wait in a queue, so do not cancel and resend them.
- On an error, look it up in [troubleshooting.md](references/troubleshooting.md). Stop after the same error twice.

## 5. Check the files

Use the `check-files` skill on the files in `outputs`, and compare them with the request.

## 6. Leave a script and report

Save the request as a Python script beside the location file, without credentials:

```python
from pathlib import Path

from earthlens.core import download

here = Path(__file__).parent
files = download(
    "SOURCE",
    dataset="DATASET",
    variables=["VARIABLE"],
    start="2022-06-01",
    end="2022-06-30",
    aoi=here / "basin.geojson",
    path=here / "data" / "NAME",
)
print(files)
```

**Some sources have another name in Python.** Write `amazon-s3` for `s3`, and a hyphen in `eea-aq`, `risk-indicators`,
`sensor-community`, `sentinel-hub`, `solar-wind-atlas` and `usgs-water`.

Do not run it: it would download everything again. Then tell the user:

- the dataset, its source and why you chose it;
- the period, the area, the grid size and the unit;
- where the files and the script are;
- anything that could mislead them. For ERA5, that a normal download has only 00, 06, 12 and 18 UTC, even
  though the catalog says hourly. For a polygon, whether the data was cut to its shape or only to its box:
  troubleshooting.md lists the sources that cut to the shape.
