---
name: find-dataset
description: Find and compare datasets in the catalog of earthlens, such as rainfall, satellite images, soil or roads. Use when the user asks which data exists for a place or a topic, which dataset fits best, or what resolution, period, licence or login a dataset has. To get the data itself, use download-data.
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

# Find a dataset

- Take dataset ids, variable names and options from the `earthlens` command, never from memory. Never invent one.
- Do not read earthlens' source code, and do not call a provider's service yourself. Work with the `earthlens` command
  and the guides here.
- This skill only reads the catalog, which is offline and needs no account. If `earthlens` is not found, or a source was
  skipped, use the `install-earthlens` skill.

## 1. Read the guide for the data

Open only the guide for the data that the user wants, also when they named the dataset: it has the options and the traps
of each source. Together the guides cover every source of earthlens. Their tables name the datasets to start with, not
the full catalog.

| The user wants | Guide |
|---|---|
| Rainfall, air temperature, wind, weather forecasts, climate projections and indices, drought, storms, weather radar, sun and wind energy, air quality | [atmosphere.md](references/atmosphere.md) |
| Satellite images and radar images, vegetation, land cover, temperature of the land surface | [imagery.md](references/imagery.md) |
| Elevation, sea floor depth, soil, population, settlements, glaciers, protected areas, plants and animals on land | [land.md](references/land.md) |
| Sea temperature, currents and salinity, tide gauges, ocean floats, marine species, river flow, groundwater and water quality | [ocean.md](references/ocean.md) |
| Earthquakes, floods, fires, disasters and their losses, risk indicators, humanitarian data. Also roads, buildings, places and borders | [hazards.md](references/hazards.md) |

## 2. Search the catalog

```bash
earthlens datasets search precipitation --json
earthlens datasets where chirps --json
earthlens datasets show chc global-daily --json
```

- **The search takes one piece of text,** not separate words, and matches the provider, id and title. Search for one
  distinctive word: `ERA5 Land` finds nothing, but `era5-land` does. A dataset can hold a variable that its title does
  not mention.
- **Before you say that earthlens does not have a dataset,** try other spellings, and
  `earthlens datasets list --provider <source> --json`.
- **`warning: skipped provider` on stderr:** without its extra, `ecmwf` or `gee` is left out of every search. The
  dataset may well exist. Use the `install-earthlens` skill, then look again.
- **Read the full record with `show` before you recommend anything.** It has the variable names, and for `chc` and `gee`
  also the dates and limits. For other sources, use the tables in the guides or the provider's page. If `show` answers
  `has no dataset`, it does not exist here.
- **Blank `cadence` or `resolution`** means that the catalog does not record it, not that the dataset has none.
- **`cadence` is the dataset's own time step.** For ERA5 it says `hourly`, but a normal download is not. See
  [ERA5 time steps](references/atmosphere.md#era5-time-steps).

## 3. Choose

1. Drop every dataset that fails on area, dates or time step.
2. When datasets are otherwise equal, prefer one that needs no login.
3. Check the licence when the user mentions commercial work.
4. For monthly or yearly values, look for a dataset that has them. If there is none, take the shorter time step: the
   `summarise-data` skill makes the longer one. ERA5 datasets hold means, not totals.

Then:

- **The user only described the data,** such as "rainfall" or "a satellite image": offer two or three datasets with
  their differences: grid size, time step, period, and whether a login is needed. Say which one you would pick, end the
  reply with that question, and stop there until they answer. Do not pick one for them in a script either.
- **Go on without asking** only if the user named the dataset, told you to choose, or if a single dataset meets what
  they asked for. Say why you use it.
- **The request is outside the dates or the area:** say what is covered, and ask how to go on.

If this was part of a request for data, go on with the `download-data` skill once the dataset is settled.
