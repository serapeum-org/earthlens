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

Follow the steps in order. Other skills do parts of the work. **Start each of them when its step comes,** because their
instructions are left out here. After each step, tell the user in one or two sentences what you found.

## Rules for every step

- Never ask for a key, token or password in the chat. Never print or open a credential file or variable.
- Take dataset ids, variable names and options from the `earthlens` command, never from memory.
- Do not switch to another dataset, area or period without asking.
- When something still needs the user's answer, end the reply with that question. Do not give them a command or a script
  to run instead, even if you cannot run commands yourself.
- When a provider is down, say so. Do not work around it.
- Do not read earthlens' source code, and do not call a provider's service yourself.
- Do not plot or analyse the data unless the user asked for that.
- This plugin refuses commands that waste tokens, show a login, or download something unchecked. The message says what
  to run instead. Do that, and do not look for a way around it.

## 1. Settle the request

You need three things: an **area**, a **time range** and **what data**. Elevation needs no dates.

If something is missing, ask for everything in one message, before you run anything. Do not guess an area or a period.
If the user gives only a place name, suggest a bounding box and let them confirm it. A single point has no area: ask how
large an area they want around it, or suggest a size and say what it is.

## 2. Choose the dataset

Use the `find-dataset` skill first, even if the user named the dataset or you know one. It has the options and traps of
the source. If it offers a choice, stop until the user answers.

## 3. Check the request

Give this script the arguments of the download. Write `python` where `python3` does not exist:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check_request.py" SOURCE -d DATASET -v VARIABLE \
    --start 2022-06-01 --end 2022-06-30 --aoi basin.geojson --out data/NAME
```

It downloads nothing. It finds the Python of the project, and checks earthlens, the extra, the login, the location file,
the dataset and the size together, so do not check these one by one. It prints one JSON object:

| Key | What to do |
|---|---|
| `fix` | Solve it, then check again. Use the `install-earthlens` skill when earthlens or an extra is missing, and the `set-up-login` skill when a login is missing. Without a login, link its setup page and stop |
| `ask` | Ask the user, and stop until they answer |
| `warnings` | Show every one to the user now, word for word |
| `area` | Tell the user the CRS and the box, so that they can spot a wrong file |
| `size` | Tell the user the estimate. If `bytes` is `null`, see [download-size.md](references/download-size.md) |
| `command` | The download. It is missing as long as there is something to fix |
| `earthlens` | Use its `program` and `python` for every later command |

- `--aoi` takes a `.geojson`, `.json`, `.gpkg`, `.shp` or `.fgb` file in any CRS, a `W,S,E,N` box or a `lon,lat` point.
  Convert other file types first.
- Put an equals sign before numbers, as in `--aoi=-75,4,-74,5`, or a minus sign is read as an option.
- A point also needs `--buffer`, half the width of the box in degrees.
- **Get a yes** before a download of more than about 1 GB, to transfer or on disk, or whose size you cannot estimate.

## 4. Download

Run `command`.

- The files are in `outputs` of the JSON object on stdout.
- **An empty `outputs` means that nothing was downloaded, even if the command succeeded.** The reason is on stderr.
- A long download can run in the background. ECMWF requests wait in a queue, so do not cancel and resend them.
- On an error, look it up in [troubleshooting.md](references/troubleshooting.md). Stop after the same error twice.

## 5. Check the files

Use the `check-files` skill on the files in `outputs`, and compare them with the request.

## 6. Leave a script and report

Save the request as a Python script beside the location file, without credentials. `SOURCE` is the `python_name` from
step 3, which can differ from the name in the command:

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

Do not run it: it would download everything again. Then tell the user:

- the dataset, its source and why you chose it;
- the period, the area, the grid size and the unit;
- where the files and the script are;
- the warnings of steps 3 and 5 that matter for using the data.
