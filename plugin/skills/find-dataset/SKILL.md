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
- The catalog is offline and needs no account. If `earthlens` is not found, or a source was skipped, use the
  `install-earthlens` skill.

## 1. Read the guide for the data

Open only the guide that fits, also when the user named the dataset: it has the options and the traps of each source.
The guides name the datasets to start with, not the full catalog.

| Topic | Guides |
|---|---|
| Weather | [rainfall](references/rainfall.md), [air temperature](references/air-temperature.md), [every dataset of ERA5](references/era5.md), [forecasts](references/weather-forecasts.md), [storms](references/storms.md), [weather radar](references/weather-radar.md), [clouds, rain and lightning from satellites](references/satellite-weather.md), [air quality](references/air-quality.md) |
| Climate | [drought](references/drought.md), [projections](references/climate-projections.md), [indices such as El Niño](references/climate-indices.md), [sun and wind energy](references/sun-and-wind-energy.md) |
| Images from above | [satellite images](references/satellite-images.md), [radar images](references/radar-images.md), [weather satellites](references/weather-satellites.md), [vegetation and surface temperature](references/vegetation-and-surface.md), [land cover](references/land-cover.md), [images worked out on a server](references/server-side-images.md), [options for every `gee` dataset](references/earth-engine.md) |
| Land | [elevation](references/elevation.md), [soil](references/soil.md), [glaciers](references/glaciers.md), [protected areas](references/protected-areas.md), [animals and plants, also in the sea](references/species.md) |
| Water | [the sea](references/sea.md), [tide gauges, buoys and floats](references/sea-measurements.md), [depth of the sea floor and lakes](references/sea-floor-and-lakes.md), [rivers, lakes and groundwater](references/rivers-and-groundwater.md) |
| People and maps | [population](references/population.md), [settlements](references/settlements.md), [roads, buildings and places](references/roads-buildings-places.md), [borders](references/borders.md), [humanitarian data](references/humanitarian-data.md) |
| Hazards | [earthquakes](references/earthquakes.md), [floods](references/floods.md), [fires](references/fires.md), [disasters and their losses](references/disasters.md), [risk scores per country](references/risk-scores.md) |

## 2. Search the catalog

If the guide has what the user needs, skip the search. Otherwise:

```bash
earthlens datasets search precipitation --limit 10 --json
earthlens datasets search precipitation --provider gee --limit 10 --json
```

- **Always set `--limit`, and never print the whole list of a source.** Some lists cost 70,000 tokens.
- **The search takes one piece of text,** not separate words, and matches the provider, id and title. Search for one
  distinctive word: `ERA5 Land` finds nothing, but `era5-land` does. A dataset can hold a variable that its title does
  not mention.
- **Before you say that earthlens does not have a dataset,** try one or two other spellings, and search inside the
  likely source. `--ids-only` in place of `--json` is enough for that, and ten times shorter.
- **`warning: skipped provider` on stderr:** without its extra, `ecmwf` or `gee` is left out of every search. The
  dataset may well exist. Use the `install-earthlens` skill, then look again.
- **Blank `cadence` or `resolution`** means that the catalog does not record it, not that the dataset has none.

**Look at a dataset before you recommend it.** Name a word of the variable. Write `python` where `python3` does not
exist:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/check_request.py" ecmwf -d reanalysis-era5-land -v precipitation
```

This prints what the catalog knows: the names and units of the variables with that word, and for some sources the dates
and limits. If only a few variables have the word, `how_to_read` has their scale and classes. It also says whether the
login and the extra are there. `fix` says so when the dataset does not exist. Show
every text in `warnings` to the user.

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
