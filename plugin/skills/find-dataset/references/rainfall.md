# Rainfall

| Source and dataset | Variable | Grid | Time step | From | Login |
|---|---|---|---|---|---|
| `chc` `global-daily` (CHIRPS 2.0) | `precipitation` | 0.05° | daily | 1981 | no |
| `chc` `chirps-v3-global-daily-rnl` | `precipitation` | 0.05° | daily | 1981 | no |
| `chc` `chirps-v3-global-daily-sat` | `precipitation` | 0.05° | daily | 1998 | no |
| `gee` `NASA/GPM_L3/IMERG_V07` | `precipitation` | 0.1° | daily mean, in mm/hr | 1998 | Earth Engine |
| `ecmwf` `reanalysis-era5-land` | `total-precipitation` | 0.1° | 4 times a day | 1950 | CDS |
| `ecmwf` `reanalysis-era5-single-levels` | `total-precipitation` | 0.25° | 4 times a day | 1940 | CDS |
| `mswep` `mswep` | `precipitation` | 0.1° | hourly to monthly | 1979 | GloH2O |

- CHIRPS is a good default for daily rainfall on land, but all three `chc` datasets here only cover 50°S to 50°N. Do not
  offer them for northern Europe, Canada or anywhere else outside that band.
- CHIRPS and ERA5-Land have no values over the sea. Use IMERG or ERA5 there.
- For rainfall within a day, `gee` does not work, because it averages IMERG over each day. The half-hourly files are on
  `earthdata`: see `earthlens datasets show earthdata GPM_3IMERGHHL_07`. Tell the user what they involve first:
  - They need an Earthdata login, an accepted licence and Python 3.12.
  - They are global files, not cut to the area: 48 a day, about 380 MB. The dry run gives no size.
  - `inspect_file.py` cannot read them, so say that they were not checked.
- For monthly totals, search for a monthly dataset rather than downloading every day.
- **Do not add up ERA5 rainfall from a normal download.** See [ERA5 time steps](era5.md).
- ERA5 is a weather model constrained by observations. CHIRPS and IMERG are built from satellites and gauges. Say this
  when the user is choosing between them.
- **`mswep`** joins gauges, satellites and weather models, for the whole world. It is only for non-commercial use, and
  the user has to ask GloH2O for access, which a person approves.
  - Choose the time step with `--cadence`: `hourly`, `3hourly`, `daily` or `monthly`.
  - Each file covers the whole world. The area is not cut.
  - Do not use versions 3.15 and 3.16 for trends: they are too low from 2000 to 2015. GloH2O advises version 2.80. The
    folder that they share with the user decides the version, not `version=`.
- For rain from weather radar, see [Radar and heavy rain](weather-radar.md).
- For a dataset of `gee`, also read [earth-engine.md](earth-engine.md). It has the options that every one needs.
