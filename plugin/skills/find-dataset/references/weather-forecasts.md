# Weather forecasts

| Source and dataset | Where | Grid | Runs per day | Hours ahead | Login |
|---|---|---|---|---|---|
| `nwp` `gfs` (NOAA) | World | 0.25° | 4 | 384 | no |
| `nwp` `ifs-hres` (ECMWF) | World | 0.25° | 4 | 240 | no |
| `nwp` `icon-eu` (DWD) | Europe | 0.0625° | 4 | 120 | no |
| `nwp` `hrrr` (NOAA) | United States | 3 km | 24 | 18, or 48 every 6 hours | no |

```bash
earthlens download nwp -d gfs -v temperature_2m --start 2026-12-29 --end 2026-12-29 --aoi=4,50,8,53 \
    --option steps=[24,48]
```

- **`--start` and `--end` are the days on which the model ran**, not the days that it predicts. `steps` are the hours
  ahead. Without `steps`, you only get hour 0, which is not a forecast.
- You always get every run of the day. A run that is not out yet gives a warning, and the others arrive.
- `gfs_2026122900_f024.tif` is the run of 29 December, 00 UTC, 24 hours ahead. Add both to get the time it is for. All
  times are UTC.
- **Rain** (`precipitation_acc`) is the total since the start of the run. For one day, subtract two steps. It is in mm,
  but in **metres** in `ifs-hres`. Hour 0 has no rain.
- **Download one variable at a time** from `gfs` and `ifs-hres`. Their bands have no variable names, and the order can
  differ from your request. `gfs` rain has two bands: first the last few hours, then the total since the start.
- Temperature is in °C.
- **Old forecasts:** `icon-eu` only keeps about one day. `gfs` still has runs of June 2025.
- If `ifs-hres` stops at `503 Service Unavailable`, end it and add `--option mirror=azure`.
- To see how sure a forecast is, take several versions of it: `-d gefs` or `-d ens`, with
  `--option "members=['1','2','3']"`. The quotes are needed.
- `gfs` and `hrrr` are in the public domain. The other two are CC-BY-4.0.
