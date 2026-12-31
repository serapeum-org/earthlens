# Ocean and water

The sea, and rivers, lakes and groundwater on land. For the depth of the sea floor, see [land.md](land.md).

## The sea

| Source and dataset | Example variable | Grid | Time step | From | Login |
|---|---|---|---|---|---|
| `cmems` `cmems_mod_glo_phy_my_0.083deg_P1D-m` (GLORYS12) | `thetao` | 0.083° | daily mean | 1993 | Copernicus Marine |
| `cmems` `cmems_mod_glo_phy_anfc_0.083deg_P1D-m` | `zos` | 0.083° | daily mean, with forecast | 2022 | Copernicus Marine |
| `cmems` `METOFFICE-GLO-SST-L4-REP-OBS-SST` (OSTIA) | `analysed_sst` | 0.05° | daily | 1981 | Copernicus Marine |
| `cmems` `cmems_obs-sl_glo_phy-ssh_my_allsat-l4-duacs-0.125deg_P1D` | `sla` | 0.125° | daily | 1993 | Copernicus Marine |
| `cmems` `cmems_mod_glo_bgc_my_0.25deg_P1D-m` | `chl` | 0.25° | daily mean | 1993 | Copernicus Marine |
| `erddap` `NOAA_DHW` | `CRW_SSTANOMALY` | 0.05° | daily | see the server | no |

- **Which one:** GLORYS12 has temperature (`thetao`), salinity (`so`), currents (`uo`, `vo`) and sea level (`zos`) at
  many depths. OSTIA is the better choice for only the surface temperature. `sla` is the sea level from satellites,
  and `chl` is chlorophyll.
- **Without a login:** `erddap` `NOAA_DHW` has how much warmer the surface is than usual, and the heat stress on corals
  (`CRW_DHW`). It does not have the temperature itself. For that, `ecmwf` `reanalysis-era5-single-levels` with
  `sea-surface-temperature` needs a CDS login, see [atmosphere.md](atmosphere.md).
- OSTIA is in kelvin, GLORYS12 in °C. Tell the user the unit.
- `cmems` cuts the area on the server, so a small box gives a small file. It has seas of Europe and the Arctic in finer
  grids: `earthlens datasets search mediterranean --json`.
- **Datasets with depths:** always limit them, or the file holds all 50 levels. The numbers are metres:

  ```bash
  earthlens download cmems -d cmems_mod_glo_phy_my_0.083deg_P1D-m -v thetao --start 2020-01-01 --end 2020-01-07 \
      --aoi=-10,30,-4,36 --option minimum_depth=0 --option maximum_depth=1
  ```

- Licence: `cmems` is free for every use, with attribution. The NOAA dataset is in the public domain.

## Measurements at sea

| Source and dataset | What it is | Time step | Login |
|---|---|---|---|
| `argo` `phy` | Temperature and salinity at depths down to 2,000 m, from floats that drift | every 10 days per float | no |
| `argo` `bgc` | The same with oxygen, chlorophyll, nitrate and others, from fewer floats | every 10 days per float | no |
| `erddap` `global_daily_rqds` | Sea level at the coast, from tide gauges, checked | daily | no |
| `erddap` `global_daily_fast` | The same, sooner and less checked | daily | no |
| `erddap` `cwwcNDBCMet` | Weather and water temperature (`WTMP`) from buoys | varies | no |

All of these give a table, not a grid.

- **`argo`:** the parameters go in `--variable`, but you always get every column. One float needs no area:

  ```bash
  earthlens download argo -v float:6902746 --start 2020-01-01 --end 2020-12-31
  ```

  It is slow: ten days over a box of 5° took almost two minutes. Users who publish have to name the Argo Program.
- **Tide gauges** come in millimetres. They are free with citation.
- **`erddap` names are case-sensitive**, and each dataset sits on its own server. If one server does not answer, tell
  the user and do not try another dataset without asking.

## Marine species

`obis` gives sightings of animals and plants in the sea as points, with no login. For land, see [land.md](land.md).

```bash
earthlens download obis -v "species:Mola mola" --start 2010-01-01 --end 2020-12-31 --aoi=-20,40,0,55 --option size=2000
```

- The species goes in `--variable`, as `species:` and its scientific name. A few have a common name, such as
  `blue-whale`: see `earthlens datasets list --provider obis --json`.
- `size` is the largest number of sightings. If the result has exactly that many, there are more: say so.
- Sightings show where people looked, not where the species lives.
- Most records are CC-BY. A `LicenseWarning` means that some do not allow commercial use. Pass it on.

## Rivers, lakes and groundwater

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
