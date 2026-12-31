---
name: summarise-data
description: Summarise downloaded raster data over time into daily, monthly, seasonal or yearly totals, means, minimums or maximums. Use when the user wants to aggregate or resample NetCDF files or dated GeoTIFFs in time, such as monthly rainfall from daily files or a daily mean temperature from hourly steps, or asks for such a summary of data that still has to be downloaded. Not for averages over an area, plots or trends.
---

# Summarise data over time

## 1. Settle what to make

You need the **files**, the **period** (day, month, season or year) and **how** to summarise.

- **No files yet:** first look for a dataset that already has the wanted time step, for example with
  `earthlens datasets search monthly --json`. That is faster, and needs no calculation. If there is none, get the data
  with the `download-data` skill, then come back here.
- **How:** if the user did not say, take it from the quantity, and tell them:

| Quantity | How |
|---|---|
| An amount per time step, such as rainfall in mm per day | `sum` |
| A state, such as temperature, soil moisture, wind or a vegetation index | `mean` |
| A rate, such as mm/hr or kg/m²/s | `mean`, which is again a rate. For a total, multiply by the length of the period |
| The hottest, coldest or wettest value | `max` or `min` |

**ERA5 rainfall, runoff, evaporation and radiation are not amounts per time step.** A plain `sum` gives a total that is
far too low and looks right. See [ERA5 time steps](../download-data/references/atmosphere.md#era5-time-steps):

- **A normal download** has four steps a day. No total can be made from it.
- **Monthly means** are per day. Multiply each month by its number of days before you add them up.
- **Daily statistics** are per hour. Add them up, then multiply by 24.

## 2. Look at the files

```bash
python "${CLAUDE_PLUGIN_ROOT}/skills/download-data/scripts/inspect_file.py" FILE [FILE ...]
```

Use the Python that has earthlens. Note the dates and the variable names. It does not show the unit: take that from the
dataset's guide or from `earthlens datasets show`, and ask if you cannot tell.

If the files are tables, such as river gauges, skip step 3: group them by station and period with pandas, and count the
values in each group.

## 3. Summarise

```bash
python "${CLAUDE_SKILL_DIR}/scripts/summarise.py" --every month --how sum --out data/monthly "data/chirps/*.tif"
```

- `--every` takes `day`, `month`, `season` (December to February, and so on) or `year`. `--how` takes `sum`, `mean`,
  `min` or `max`.
- Give either one NetCDF file, or GeoTIFFs with the date in their names. Give only the files of one variable.
- It writes one GeoTIFF per period, and prints one JSON object for each: the `file`, the first day of the `period`, the
  number of `steps`, and whether they cover the `complete` period.
- **`choose --variable`:** the NetCDF file has several. Run it once for each that the user wants.
- **`no readable dates`:** ERA5 files that were cut to a polygon can lose their dates. Add the first date and the time
  between two steps from the request, such as `--start 2022-06-01 --step 6h`.
- **`another dimension, such as depth`:** download the data again for one depth or level.
- **`cmip6`** files have no dates either. For monthly data (`Amon`), add the first month and `--step MS`. Do not use the
  script for daily files, because the year of many models has 360 or 365 days, so the dates would be wrong. Download
  the monthly data instead.
- **Do not use the script for these sources:** `nwp`, because the names have the time at which the model ran, not the
  time that the forecast is for. `mswep` and `radklim`, because they give many NetCDF files or archives.

## 4. Check and report

Run the inspection script on the results. Then tell the user:

- the files, the period, how you summarised, and the unit. A sum of mm per day is in mm;
- **every period that is not `complete`**, with its number of steps. Do not present it as a full month or year;
- that a sum is empty where a time step has no value, because the total would be too low. Means, minimums and maximums
  use the steps that are there;
- the command, so they can run it again.
