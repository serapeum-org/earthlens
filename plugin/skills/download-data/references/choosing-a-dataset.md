# Choosing a dataset

Use this when the user describes data ("rainfall", "a satellite image") without naming a dataset.

## Which guide to read

Open only the guide for the data that the user wants. Together the guides cover every source of earthlens. Their
tables name the datasets to start with, not the full catalog.

| The user wants | Guide |
|---|---|
| Rainfall, temperature, wind, weather forecasts, climate projections and indices, drought, storms, weather radar, sun and wind energy, air quality | [atmosphere.md](atmosphere.md) |
| Satellite images and radar images, land cover from Earth Engine | [imagery.md](imagery.md) |
| Elevation, sea floor depth, soil, population, settlements, glaciers, protected areas, plants and animals on land | [land.md](land.md) |
| Sea temperature, currents and salinity, ocean floats, marine species, river flow and gauges | [ocean.md](ocean.md) |
| Earthquakes, floods, fires, disasters and their losses, risk indicators. Also roads, buildings, places and borders | [hazards.md](hazards.md) |

## How to choose

1. Search the catalog. It is offline and needs no account:

   ```bash
   earthlens datasets search precipitation --json
   earthlens datasets where chirps --json
   ```

2. Read the full record before you recommend anything. It has the variable names, and for `chc` and `gee` also the
   dates and limits. For other sources, use the tables in the guides or the provider's page:

   ```bash
   earthlens datasets show chc global-daily --json
   ```

3. Drop every dataset that fails on area, dates or time step.
4. If one is left, use it and say why. If two or three are left, offer them with their differences: grid size, time
   step, period and whether a login is needed. Say which one you would pick, and wait for the answer.

Rules:

- Never invent a dataset id or a variable name. If `show` answers `has no dataset`, it does not exist here. If it
  answers `cannot read the ... catalog`, the provider's extra is missing.
- The search matches provider, id and title. A dataset can hold a variable its title does not mention.
- The query is one piece of text, not separate words. Search for `chirps`, not `CHIRPS daily`.
- Blank `cadence` or `resolution` means the catalog does not record it, not that the dataset has none. Most ECMWF rows
  are blank. The main ERA5 datasets are filled in.
- `cadence` is the dataset's own time step. For ERA5 it says `hourly`, but a normal download is not. See
  [ERA5 time steps](atmosphere.md#era5-time-steps).
- When datasets are otherwise equal, prefer one that needs no login.
- Check the licence when the user mentions commercial work.

## Size

Large downloads usually come from the source's file layout, not from the user's area. For example, `s3` `era5` stores
one global file per variable per month, so one day over a small area still needs a file of about 1.1 GB. `ecmwf` cuts
the area on the server, so it is the better choice for a small region.

Check before you download:

```bash
earthlens download s3 -d era5 -v t2m --start 2022-06-01 --end 2022-06-01 --aoi=-74.9,4.1,-74.7,4.3 --dry-run --json
```

**Do not use the size that `gee` reports.** It is the size of the whole scenes with all their bands, often thousands of
times too large. Count the cells in the area instead, at up to 4 bytes per cell, band and date.

`null` for `size_bytes` means unknown, not zero. `chc` and `ecmwf` never report a size. Then:

- **`chc`:** the finished files are small, but earthlens first fetches the global file for every time step. For daily
  CHIRPS 2.0 that is about 3 MB to transfer per day, whatever the area. Ten years is about 11 GB. earthlens deletes the
  global files as it goes.
- **Other datasets with time steps:** download one step, look at its size and multiply.
- **Datasets without time steps:** use the sizes above or on the provider's page.

Always tell the user that it is an estimate.
