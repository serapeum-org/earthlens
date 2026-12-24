# Choosing a dataset

Use this when the user describes data ("rainfall", "a satellite image") without naming a dataset. The tables are
starting points for common requests, not the full catalog. earthlens covers 61 providers.

## How to choose

1. Search the catalog. It is offline and needs no account:

   ```bash
   earthlens datasets search precipitation --json
   earthlens datasets where chirps
   ```

2. Read the full record before you recommend anything. It has the variable names, dates and limits:

   ```bash
   earthlens datasets show chc global-daily --json
   ```

3. Drop every dataset that fails on area, dates or time step.
4. If one clear choice is left, use it and say why. If two or three are left, offer them with their differences:
   grid size, time step, period and whether a login is needed.

Rules:

- Never invent a dataset id or a variable name. If `show` does not find it, it does not exist here.
- The search matches provider, id and title. A dataset can hold a variable its title does not mention.
- Blank `cadence` or `resolution` means the catalog does not record it, not that the dataset has none. All ECMWF rows
  are blank today, so use the tables below.
- When datasets are otherwise equal, prefer one that needs no login.
- Check the licence when the user mentions commercial work.

## Rainfall

| Source and dataset | Variable | Grid | Time step | From | Login |
|---|---|---|---|---|---|
| `chc` `global-daily` (CHIRPS 2.0) | `precipitation` | 0.05° | daily | 1981 | no |
| `chc` `chirps-v3-global-daily-rnl` | `precipitation` | 0.05° | daily | 1981 | no |
| `chc` `chirps-v3-global-daily-sat` | `precipitation` | 0.05° | daily | 1998 | no |
| `gee` `NASA/GPM_L3/IMERG_V07` | `precipitation` | 0.1° | 30 minutes | 1998 | Earth Engine |
| `ecmwf` `reanalysis-era5-land` | `total-precipitation` | 0.1° | hourly | 1950 | CDS |
| `ecmwf` `reanalysis-era5-single-levels` | `total-precipitation` | 0.25° | hourly | 1940 | CDS |

- CHIRPS is a good default for daily rainfall on land, but `global-daily` only covers 50°S to 50°N. Do not offer it for
  northern Europe, Canada or anywhere else outside that band.
- CHIRPS and ERA5-Land have no values over the sea. Use IMERG or ERA5 there.
- For rainfall within a day, use IMERG or ERA5. For monthly totals, search for a monthly dataset rather than downloading
  every day.
- ERA5 is a weather model constrained by observations. CHIRPS and IMERG are built from satellites and gauges. Say this
  when the user is choosing between them.

## Temperature

| Source and dataset | Variable | Grid | Time step | Period | Login |
|---|---|---|---|---|---|
| `ecmwf` `reanalysis-era5-land` | `2m-temperature` | 0.1° | hourly | from 1950 | CDS |
| `ecmwf` `derived-era5-land-daily-statistics` | `2m-temperature-daily` | 0.1° | daily | from 1950 | CDS |
| `ecmwf` `reanalysis-era5-single-levels` | `2m-temperature` | 0.25° | hourly | from 1940 | CDS |
| `chc` `chirtsdaily-tmax` | `tmax` | 0.05° | daily maximum | 1983 to 2016 | no |

- ERA5 temperatures are in kelvin. Tell the user, or convert if they ask.
- Use the daily statistics when the user wants daily values. Hourly data is 24 times as many time steps.
- `derived-era5-land-daily-statistics` has no rainfall. Do not offer it for that.

## Satellite images

| Source and dataset | Example band | Grid | Login |
|---|---|---|---|
| `s3` `sentinel-2-l2a` | `B04` (red) | 10 m | no |
| `stac` `earth-search/sentinel-2-l2a` | `red` | 10 m | no |
| `gee` `COPERNICUS/S2_SR_HARMONIZED` | `B4` (red) | 10 m | Earth Engine |

- The same band has a different name in each source. Take it from `datasets show`.
- Ask what the image is for, and how much cloud is acceptable. A few clear scenes are usually better than every scene.
- Images are large. Always check the size first.

## Elevation

| Source and dataset | What it is | Grid | Login |
|---|---|---|---|
| `dem` `cop-dem-glo-30` | Surface height, including trees and buildings | 30 m | no |
| `dem` `cop-dem-glo-90` | The same, coarser | 90 m | no |
| `fabdem` `fabdem` | Ground height, with trees and buildings removed | 30 m | no |

- For flood or river modelling, ground height is usually what the user needs, so suggest FABDEM. Its licence
  (CC BY-NC-SA 4.0) does not allow commercial use.
- Elevation does not change over time, so do not ask for dates.

## Size

Large downloads usually come from the source's file layout, not from the user's area. For example, `s3` `era5` stores
one global file per variable per month, so one day over a small area still needs a file of about 1.1 GB. `ecmwf` cuts
the area on the server, so it is the better choice for a small region.

Check before you download:

```bash
earthlens download s3 -d era5 -v t2m --start 2022-06-01 --end 2022-06-01 --aoi=-74.9,4.1,-74.7,4.3 --dry-run --json
```

`null` for `size_bytes` means unknown, not zero. In that case, download one time step, look at its size and multiply.
