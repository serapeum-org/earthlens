# Choosing a dataset

Use this when the user describes data ("rainfall", "a satellite image") without naming a dataset. The tables are
starting points for common requests, not the full catalog. earthlens covers 61 providers.

## How to choose

1. Search the catalog. It is offline and needs no account:

   ```bash
   earthlens datasets search precipitation --json
   earthlens datasets where chirps --json
   ```

2. Read the full record before you recommend anything. It has the variable names, and for `chc` and `gee` also the
   dates and limits. For other sources, use the tables below or the provider's page:

   ```bash
   earthlens datasets show chc global-daily --json
   ```

3. Drop every dataset that fails on area, dates or time step.
4. If one is left, use it and say why. If two or three are left, offer them with their differences: grid size, time
   step, period and whether a login is needed. Say which one you would pick, and wait for the answer.

Rules:

- Never invent a dataset id or a variable name. If `show` does not find it, and no `skipped provider` warning was
  printed, it does not exist here.
- The search matches provider, id and title. A dataset can hold a variable its title does not mention.
- The query is one piece of text, not separate words. Search for `chirps`, not `CHIRPS daily`.
- Blank `cadence` or `resolution` means the catalog does not record it, not that the dataset has none. Most ECMWF rows
  are blank. The main ERA5 datasets are filled in.
- `cadence` is the dataset's own time step. For ERA5 it says `hourly`, but a normal download is not. See the ERA5
  section below.
- When datasets are otherwise equal, prefer one that needs no login.
- Check the licence when the user mentions commercial work.

## Rainfall

| Source and dataset | Variable | Grid | Time step | From | Login |
|---|---|---|---|---|---|
| `chc` `global-daily` (CHIRPS 2.0) | `precipitation` | 0.05° | daily | 1981 | no |
| `chc` `chirps-v3-global-daily-rnl` | `precipitation` | 0.05° | daily | 1981 | no |
| `chc` `chirps-v3-global-daily-sat` | `precipitation` | 0.05° | daily | 1998 | no |
| `gee` `NASA/GPM_L3/IMERG_V07` | `precipitation` | 0.1° | daily mean, in mm/hr | 1998 | Earth Engine |
| `ecmwf` `reanalysis-era5-land` | `total-precipitation` | 0.1° | 4 times a day | 1950 | CDS |
| `ecmwf` `reanalysis-era5-single-levels` | `total-precipitation` | 0.25° | 4 times a day | 1940 | CDS |

- CHIRPS is a good default for daily rainfall on land, but all three `chc` datasets here only cover 50°S to 50°N. Do not
  offer them for northern Europe, Canada or anywhere else outside that band.
- CHIRPS and ERA5-Land have no values over the sea. Use IMERG or ERA5 there.
- For rainfall within a day, `gee` does not work, because it averages IMERG over each day. The half-hourly files are on
  `earthdata`: see `earthlens datasets show earthdata GPM_3IMERGHHL_07`. Tell the user what they involve first:
  - They need an Earthdata login, an accepted licence and Python 3.12.
  - They are global files, not cut to the area: 48 a day, about 380 MB. The dry run gives no size.
  - `inspect_file.py` cannot read them, so say that they were not checked.
- For monthly totals, search for a monthly dataset rather than downloading every day.
- **Do not add up ERA5 rainfall from a normal download.** See the ERA5 section below.
- ERA5 is a weather model constrained by observations. CHIRPS and IMERG are built from satellites and gauges. Say this
  when the user is choosing between them.

## ERA5 time steps

ERA5 is an hourly dataset, but earthlens only downloads 00:00, 06:00, 12:00 and 18:00 UTC. Always tell the user this.

- `reanalysis-era5-single-levels` rainfall is the amount in the last hour. Four values a day miss the other 20 hours, so
  they cannot give a daily total.
- `reanalysis-era5-land` rainfall is a running total that starts again each day. The value at 00:00 is the total for the
  day before. Never add the steps together.
- To get every hour, use Python and pass the full CDS request with `request=`. See
  [passing a request](https://serapeum-org.github.io/earthlens/latest/reference/ecmwf/datastores/).

## Temperature

| Source and dataset | Variable | Grid | Time step | Period | Login |
|---|---|---|---|---|---|
| `ecmwf` `reanalysis-era5-land` | `2m-temperature` | 0.1° | 4 times a day | from 1950 | CDS |
| `ecmwf` `derived-era5-land-daily-statistics` | `2m-temperature-daily` | 0.1° | daily mean | from 1950 | CDS |
| `ecmwf` `reanalysis-era5-single-levels` | `2m-temperature` | 0.25° | 4 times a day | from 1940 | CDS |
| `chc` `chirtsdaily-tmax` | `tmax` | 0.05° | daily maximum | 1983 to 2016 | no |

- ERA5 temperatures are in kelvin. Tell the user, or convert if they ask.
- For a daily mean, use the daily statistics. Four readings a day give a rough mean, and can miss the daily maximum and
  minimum.
- `derived-era5-land-daily-statistics` has no rainfall. Do not offer it for that.

## Satellite images

| Source and dataset | Example band | Grid | Login |
|---|---|---|---|
| `s3` `sentinel-2-l2a` | `B04` (red) | 10 m | no |
| `stac` `earth-search/sentinel-2-l2a` | `red` | 10 m | no |
| `gee` `COPERNICUS/S2_SR_HARMONIZED` | `B4` (red) | 10 m | Earth Engine |

- For a small area, prefer `stac`. It reads only the part of the image inside the area. `s3` fetches whole tiles of
  110 km, about 200 MB per band.
- The same band has a different name in each source. Take it from `datasets show`.
- Ask what the image is for, and how much cloud is acceptable. A few clear scenes are usually better than every scene.
- Images are large. Always check the size first.

## Earth Engine options

Add two options to every `gee` download:

```bash
earthlens download gee ... --option engine=pixels --option nodata=-9999
```

- **`engine=pixels`:** without it, the download can stop with `require the pyramids-lazy backend`.
- **`nodata=-9999`:** without it, missing cells, such as clouds or the sea, are stored as 0 and not marked. Zero
  rainfall and no rainfall data then look the same. For images with whole numbers above zero, such as Sentinel-2, use
  `nodata=0`.

`gee` makes one file per day. `--cadence monthly` or `yearly` makes one per month or year, and `--cadence raw` makes one
for the whole period:

- With `monthly` or `yearly`, start on the first day of a month or year. One that began before `--start` is left out,
  without a warning.
- If there are several images for one file, it holds their average, or what `default_reducer` in `datasets show` says. A
  time of day in `--start` or `--end` does not change that. For IMERG, the file is a mean rate in mm/hr, so multiply a
  daily file by 24 for the total.
- It leaves out a day without an image, with a warning on stderr. For images, ask for a few weeks, because a single day
  often has none.

## Elevation

| Source and dataset | What it is | Grid | Login |
|---|---|---|---|
| `dem` `cop-dem-glo-30` | Surface height, including trees and buildings | 30 m | no |
| `dem` `cop-dem-glo-90` | The same, coarser | 90 m | no |
| `fabdem` `fabdem` | Ground height, with trees and buildings removed | 30 m | no |

- For flood or river modelling, ground height is usually what the user needs, so suggest FABDEM. Its licence
  (CC BY-NC-SA 4.0) does not allow commercial use.
- Elevation does not change over time, so do not ask for dates.
- `dem` gives whole 1° by 1° tiles and does not cut them to the area. Tell the user.
- `fabdem` takes only an area. Do not pass `--dataset` or `--variable`, because it rejects both.
- FABDEM comes in 10° by 10° files of 0.8 to 2.4 GB. Even a small area needs a whole file, so warn the user first.

## Earthquakes

`fdsn` gives earthquakes as points, with no login. The catalog goes in `--variable`, not in `--dataset`:

```bash
earthlens download fdsn -v USGS --start 2024-01-01 --end 2024-02-01 --aoi=135,30,146,42 --option min_magnitude=5
```

- `fdsn` stops at 00:00 on the end date. To include the last day, give the day after it, as in this example for January.
- Without `min_magnitude`, it leaves out small earthquakes. The limit is 4.5 for `USGS`. For the others, see
  `default_min_magnitude` in `earthlens datasets show fdsn <catalog> --json`.
- `USGS` covers the whole world. `earthlens datasets list --provider fdsn --json` has the others.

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
  CHIRPS 2.0 that is about 3 MB to transfer per day, whatever the area. Ten years is about 11 GB. On Windows, each
  day also leaves a 57 MB file on disk until you delete it, so a month needs about 1.7 GB. Elsewhere earthlens deletes
  them as it goes.
- **Other datasets with time steps:** download one step, look at its size and multiply.
- **Datasets without time steps:** use the sizes above or on the provider's page.

Always tell the user that it is an estimate.
