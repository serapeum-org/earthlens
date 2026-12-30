# Atmosphere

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
- **Do not add up ERA5 rainfall from a normal download.** See [ERA5 time steps](#era5-time-steps).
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
