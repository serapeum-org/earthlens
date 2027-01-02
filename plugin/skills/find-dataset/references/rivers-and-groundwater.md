# Rivers, lakes and groundwater

| Source and dataset | What it is | Where | Period | Login |
|---|---|---|---|---|
| `usgs_water` `discharge` | Measured river flow and level, wells and water quality | United States | decades, up to today | no |
| `caravan` `grdc` | Measured daily river flow, with the weather and the basin | 25 countries | 1950 to 2023 | no |
| `nwm` `chrtout` | Modelled flow for 2.7 million river reaches | United States | the last 500 days or so, and forecasts | no |

- **Which one:** `usgs_water` for the United States. `caravan` elsewhere, if its extensions have the country. Both are
  measurements, `nwm` is a model. For modelled flow anywhere in the world, there is `ecmwf` `cems-glofas-historical`,
  which needs a login of its own (`EWDS_KEY`).
- **`usgs_water`:** name the quantity in `--variable`, such as `discharge`, `gage_height`, `groundwater_level` or
  `temperature`. Flow is in cubic feet per second: multiply by 0.0283 for m³/s.

  ```bash
  earthlens download usgs_water -v discharge --start 2023-01-01 --end 2023-01-31 --aoi=-77.2,38.9,-77,39
  ```

  - It gives daily means. For every 15 minutes, add `--option service=instantaneous`.
  - For one station, give its number instead of an area, **quoted twice**: `--option "sites='01646500'"`. Without the
    inner quotes, it is read as another number, and the request fails.
  - `--option service=sites` lists the stations in an area.
  - Water quality samples (`service=samples`) need a free token in `API_USGS_PAT`.
  - The data is in the public domain.
- **`caravan`:** choose the extension with `--dataset`: `grdc`, `germany`, `czechia`, `spain`, `denmark` or `israel`.

  ```bash
  earthlens download caravan -d denmark -v streamflow --start 2019-01-01 --end 2019-12-31 --aoi=10,55.5,10.5,56
  ```

  - `streamflow` is in **mm per day over the basin**, not m³/s. Always say this. Empty values are real gaps.
  - It is an archive. `grdc` ends in 2023, `germany` and `denmark` in 2020.
  - `grdc` is the open part of the GRDC archive. Do not call it the whole GRDC database.
  - Do not use `base` without asking. Its current version is one file of 29 GB. For a quick look, add
    `--option version=1.2`, which is smaller and older.
  - The licence is CC-BY-4.0.
- **`nwm`:** the river reaches have numbers (`feature_id`, also called COMID). The user has to know them.

  ```bash
  earthlens download nwm -d chrtout -v streamflow --start 2026-12-28 --end 2026-12-28 \
      --option sites=[101,179] --option cycles=[0] --option steps=[1]
  ```

  - Always limit `cycles` (hours at which the model starts) and `steps` (hours ahead). Without them, one day is 432
    files of 14 MB.
  - An area or the number of a gauge does not work for `chrtout`.
  - It leaves the file for the whole country beside the small result.
