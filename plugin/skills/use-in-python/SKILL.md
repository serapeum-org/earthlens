---
name: use-in-python
description: Write Python code that uses earthlens, for a script, notebook or program. Use when the user wants the data in memory, averages while downloading, values at points or polygons or a cloud-free image from Google Earth Engine, other folders for the files, or asks how to use the earthlens package. Not for plotting or analysing files that are already there.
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

# Use earthlens in Python

- Take dataset ids, variable names and options from the `earthlens` command, never from memory.
- Never ask for a key, token or password in the chat. Never print or open a credential file or variable. earthlens reads
  the login itself, so it never belongs in the code.
- Use only the functions in this skill and its references. If they are not enough, read the
  [documentation](https://serapeum-org.github.io/earthlens/latest/), not the source code.

## 1. Choose the way

| The user wants | Use |
|---|---|
| A download as part of a script, notebook or program | `download()`, see step 3 |
| The data in memory, to go on with it | `download(..., load=True)`, see step 3 |
| Totals or means per month, season or year while it downloads | [aggregate.md](references/aggregate.md) |
| Values at points, along a time, or the mean of a polygon, without images | [earth-engine.md](references/earth-engine.md) |
| One image without clouds, from many | [earth-engine.md](references/earth-engine.md) |
| Another folder for all results | Step 4 |
| Only the files, once | The `download-data` skill |
| A summary of files that are already there | The `summarise-data` skill |

## 2. Check the request

Choose the dataset with the `find-dataset` skill. Then check the request before you write code, because a script can
fetch many gigabytes as easily as the command. Write `python` where `python3` does not exist:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check_request.py" chc -d global-daily -v precipitation \
    --start 2022-06-01 --end 2022-06-30 --aoi basin.geojson
```

Solve everything in `fix`, ask the user everything in `ask`, and show them every text in `warnings`. The result also has
the `python_name` of the source, which can differ from its name in the command, and the `python` of the project.

## 3. Write the code

```python
from earthlens.core import download

files = download(
    "chc",
    dataset="global-daily",
    variables=["precipitation"],
    start="2022-06-01",
    end="2022-06-30",
    aoi="basin.geojson",
    path="data/chirps",
)
```

- Import from `earthlens.core`. `from earthlens import ...` does not work.
- `aoi` takes a file, a list `[west, south, east, north]`, or a point `(lon, lat)` together with `buffer=` in degrees.
- **Options of one source** are normal arguments, such as `scale=20`. This lists their names:
  `EarthLens.options_for("gee")`, with `EarthLens` from `earthlens.core`.
- The result is a list of paths for grids, and a table for most other data. **An empty result means that nothing was
  downloaded,** without an error. If only some dates fail, there is no error either, only a warning in the log. So the
  code should compare the number of files with the number of dates.
- **`load=True`** returns objects of `pyramids` instead of paths: one `Dataset` per GeoTIFF, or a `NetCDF`.
  `dataset.io.read_array(masked=True)` gives the values, with the missing cells masked.
- A `PolygonAoiWarning` means that the data was cut only to the box around the polygon.

## 4. Where the files go

`path=` always wins. Without it, the files go to `~/.earthlens/data/SOURCE`. To change that for a whole program, before
the first download:

```python
from earthlens.core import set_cache_dir, set_output_dir

set_output_dir("D:/data/earthlens")
set_cache_dir("D:/data/earthlens-cache")
```

The variables `EARTHLENS_DATA_DIR` and `EARTHLENS_CACHE` do the same. The cache can become very large, and can be
deleted at any time.

## 5. Try it

Run the code for one or two days first, with the `python` from step 2, and look at the files with the `check-files`
skill. Then run the whole period, or leave that to the user if it takes long. Tell them what the code does, where the
files go, and the warnings of step 2.
