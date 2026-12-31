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
- **Do not add up ERA5 rainfall from a normal download.** See [ERA5 time steps](#era5-time-steps).
- ERA5 is a weather model constrained by observations. CHIRPS and IMERG are built from satellites and gauges. Say this
  when the user is choosing between them.
- **`mswep`** joins gauges, satellites and weather models, for the whole world. It is only for non-commercial use, and
  the user has to ask GloH2O for access, which a person approves.
  - Choose the time step with `--cadence`: `hourly`, `3hourly`, `daily` or `monthly`.
  - Each file covers the whole world. The area is not cut.
  - Do not use versions 3.15 and 3.16 for trends: they are too low from 2000 to 2015. GloH2O advises version 2.80. The
    folder that they share with the user decides the version, not `version=`.
- For rain from weather radar, see [Radar and heavy rain](#radar-and-heavy-rain).

## ERA5 time steps

ERA5 is an hourly dataset, but earthlens only downloads 00:00, 06:00, 12:00 and 18:00 UTC. Always tell the user this.

- `reanalysis-era5-single-levels` rainfall is the amount in the last hour. Four values a day miss the other 20 hours, so
  they cannot give a daily total.
- `reanalysis-era5-land` rainfall is a running total that starts again each day. The value at 00:00 is the total for the
  day before. Never add the steps together.
- **The daily and monthly ERA5 datasets hold means, also for rainfall.** Their unit is only shown as `m`, so nothing
  warns you. Multiply to get a total, and tell the user:
  - `reanalysis-era5-land-monthly-means` and `reanalysis-era5-single-levels-monthly-means` have the mean **per day**.
    Multiply each month by its number of days.
  - `derived-era5-single-levels-daily-statistics` has the mean **per hour**. Multiply by 24.
- All of this also goes for runoff, evaporation and radiation.
- To get every hour, use Python and pass the full CDS request with `request=`. See
  [passing a request](https://serapeum-org.github.io/earthlens/latest/reference/ecmwf/datastores/).

## Temperature

| Source and dataset | Variable | Grid | Time step | Period | Login |
|---|---|---|---|---|---|
| `ecmwf` `reanalysis-era5-land` | `2m-temperature` | 0.1° | 4 times a day | from 1950 | CDS |
| `ecmwf` `derived-era5-land-daily-statistics` | `2m-temperature-daily` | 0.1° | daily mean | from 1950 | CDS |
| `ecmwf` `reanalysis-era5-single-levels` | `2m-temperature` | 0.25° | 4 times a day | from 1940 | CDS |
| `chc` `chirtsdaily-tmax` | `tmax` | 0.05° | daily maximum | 1983 to 2016 | no |
| `mswep` `mswx` | `Temp` | 0.1° | 3-hourly, daily or monthly | from 1979 | GloH2O |

- ERA5 temperatures are in kelvin. Tell the user, or convert if they ask.
- For a daily mean, use the daily statistics. Four readings a day give a rough mean, and can miss the daily maximum and
  minimum.
- `derived-era5-land-daily-statistics` has no rainfall. Do not offer it for that.
- `mswx` also has wind, humidity, pressure and radiation. Licence and files are as for `mswep` under
  [Rainfall](#rainfall), but it needs its own approval.

## Radar and heavy rain

| Source and dataset | What it is | Where | Time step | Period | Login |
|---|---|---|---|---|---|
| `radklim` `radklim-rw` | Rain from radar, corrected with gauges, on a 1 km grid | Germany | hourly | 2001 to 2025 | no |
| `radklim` `radklim-yw` | The same | Germany | 5 minutes | 2001 to 2025 | no |
| `radklim` `radolan-rw` | The same for now, not suited for statistics | Germany | an hourly total every 10 minutes | last 2 days | no |
| `catrare` `t5` | Heavy rain events, as polygons or points | Germany | one row per event | 2001 to 2025 | no |
| `radar` `KTLX` (Oklahoma City) | Raw scans of one station (NEXRAD) | United States | 5 to 10 minutes | last 2 to 3 days | no |

- **Which one:** `catrare` tells when and where it rained heavily. `radklim-rw` has the amounts.
- **`radklim-rw` and `radklim-yw`** are one archive per year for all of Germany, about 800 MB and 13 GB. A smaller area
  or a shorter period does not help, and the dry run gives no size. Ask first.
- **`radolan-rw`:** each file is the rain of the last 60 minutes. To add up hours, take one file per hour, not all six.
  The values are in tenths of a millimetre, and 65535 means no data. The files cover all of Germany.

  ```bash
  earthlens download radklim -d radolan-rw --start 2026-12-29T08:00:00 --end 2026-12-29T09:00:00
  ```

- **`catrare`** has no `-d`. The dataset goes in an option:

  ```bash
  earthlens download catrare --start 2021-07-13 --end 2021-07-15 --aoi=6,50,8,51.5 --option threshold=t5
  ```

  - `t5` has rain that comes once in 5 years or less often. `w3` selects by severity.
  - `Duration` is in hours, `RRmax` is the most rain at one place in mm, `Area` counts cells of 1 km.
  - An event that touches the area comes with its whole polygon. For the place with the most rain, add
    `--option geometry_layer=points`.
  - The first request takes over two minutes.
- **`radar`** takes the station in `--variable`. Find it with `earthlens datasets list --provider radar --json`.

  ```bash
  earthlens download radar -v KTLX --start 2026-12-29T12:00:00 --end 2026-12-29T12:15:00
  ```

  - `radar.geojson` only lists the scans. They are the `.ar2v` files beside it, about 2 MB each. They are not rain
    amounts, and need a special program such as the Python package `pyart`. Say so before the download.
  - Even one scan takes one to two minutes, and so does the dry run.
- `inspect_file.py` cannot read files of `radolan-rw` and `radar`.
- The German data is free with credit to Deutscher Wetterdienst (CC-BY-4.0).

## Weather from satellites

For images of clouds, see [imagery.md](imagery.md#weather-satellites). `goes` also has products made from the images,
for the Americas and the Pacific:

| Source and dataset | What it is | Time step | Login |
|---|---|---|---|
| `goes` `abi-l2-tpw` | Water vapour in the air | 5 minutes | no |
| `goes` `abi-l2-acha` | Height of the cloud tops | 5 minutes | no |
| `goes` `abi-l2-dmw` | Wind, from clouds that move | 15 minutes | no |
| `goes` `abi-l2-lst` | Temperature of the land surface | hourly | no |

```bash
earthlens download goes -d abi-l2-tpw --start 2026-12-28T10:00:00 --end 2026-12-28T10:59:00
```

- Give hours, not only days. The files are small, but one day has 288 of them, or 576 for `abi-l2-dmw`.
- The area is not cut. You get the United States, or with `--option domain=F` the whole disk that the satellite sees.
- For the Pacific, add `--option satellite=west`. Before April 2025, add `--option satellite=16`.
- `abi-l2-rrqpe` (rain) has no files after 2 November 2026.
- `inspect_file.py` cannot read these files.

## Weather forecasts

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

## Storms

| Source and dataset | Where | Records | Login |
|---|---|---|---|
| `tropycal` `north_atlantic` | Atlantic, Caribbean, Gulf of Mexico | IBTrACS or HURDAT2 | no |
| `tropycal` `west_pacific` | Typhoons | IBTrACS | no |
| `tropycal` `all` | World | IBTrACS | no |

These are tracks of tropical storms: hurricanes, typhoons and cyclones. Winter storms are not in it.

```bash
earthlens download tropycal -v north_atlantic --start 2024-09-20 --end 2024-10-15 --option source=hurdat \
    --option geometry=track
```

- The region goes in `--variable`. The others are in `earthlens datasets list --provider tropycal --json`.
- `geometry=track` gives one line per storm. Without it, you get one point for every 6 hours, with wind (`vmax_kt`, in
  knots), pressure (`mslp_hpa`) and category.
- With an area, you only get the points inside it, not the whole path of the storm.
- `hurdat` is the record of the US hurricane centre, only for `north_atlantic` and `east_pacific`. The default,
  `ibtracs`, covers all regions from 1848 and is slower.
- With `--json`, two lines of other text come first. The JSON is the last line.

## Drought

| Source and dataset | What it is | Where | Grid | Time step | Period | Login |
|---|---|---|---|---|---|---|
| `drought` `usdm` | US Drought Monitor, as polygons | United States | none | weekly | from 2000 | no |
| `drought` `edo-cdiad` | Combined Drought Indicator, from rain, soil and plants | Europe | 0.04° | 10 days | from 2012 | no |
| `chc` `spei-fldas-03-month` | SPEI over 3 months | 50°S to 50°N | 0.05° | monthly | from 1982 | no |
| `chc` `spi-chirps3-06-pentad` | SPI over 30 days | 50°S to 50°N | 0.05° | 5 days | from 1981 | no |
| `drought` `speibase-12` | SPEI over 12 months | World | 0.5° | monthly | 1901 to 2023 | no |

- **SPI** compares the rain with what is normal for that place and season. **SPEI** also counts evaporation. Below 0 is
  drier than normal: -1 is moderate, -1.5 severe and -2 extreme.
- **`usdm`:** `DM` goes from 0 (abnormally dry) to 4 (exceptional drought). The polygons are not cut to the area: each
  week is about 5 MB for the whole country.
- **`edo-cdiad`:** 1 is watch, 2 warning and 3 alert. Cells without data are sea, but also land **without** drought.
  The newest map can be a month old.

  ```bash
  earthlens download drought -d edo-cdiad --start 2026-11-01 --end 2026-11-30 --aoi=5,45,15,50
  ```

- **Do not look for drought in the other `edo-` and `gdo-` datasets**, such as `edo-spaST`, `gdo-smian` or `gdo-twsan`.
  Their files have no negative numbers. A dry place is 0, the same as a normal one.
- **`speibase-12`** first downloads the file for the whole world, about 380 MB. The number is the length in months: 01,
  03, 06, 12, 24 or 48.
- For SPEI, use `-v spei`, for SPI `-v spi`. The newest SPEI is about three months old.
- `usdm` is in the public domain. The Copernicus maps (`edo-`) and SPEIbase are free with credit.

## Climate projections

| Source and dataset | What it is | Grid | Time step | Period | Login |
|---|---|---|---|---|---|
| `isimip` `pr` | 5 models, corrected with observations | 0.5° | daily | up to 2100 | no |
| `cmip6` `tas` | All models (CMIP6), as they are | about 1° to 3° | monthly, daily | 1850 to 2100 | no |
| `gee` `NASA/GDDP-CMIP6` | CMIP6, corrected and on a finer grid | 0.25° | daily | from 1950 | Earth Engine |

- **Which one:** `isimip` or `gee` as input for another model, such as for floods or crops. `cmip6` is raw: the user has
  to correct it against measurements first.
- **Ask which scenario:** `ssp126` has low emissions, `ssp245` intermediate, `ssp370` high and `ssp585` very high.
  `isimip` does not have `ssp245`. Ask for the model too, or say which one you took.
- Rain (`pr`) is in kg/m²/s: multiply by 86,400 for mm per day. Temperature is in kelvin.
- **`isimip`** has `gfdl-esm4`, `ipsl-cm6a-lr`, `mpi-esm1-2-hr`, `mri-esm2-0` and `ukesm1-0-ll`:

  ```bash
  earthlens download isimip -v pr --start 2030-01-01 --end 2030-12-31 --aoi=6,51,8,53 \
      --option gcm=gfdl-esm4 --option scenario=ssp585
  ```

  - The server cuts the area, and puts requests in a queue. One came after 13 seconds, others were still waiting
    after 9 minutes. Run it in the background, and tell the user.
  - The files hold whole decades: a request for 2030 gives 2021 to 2030.
- **`cmip6`** needs four options, and no `-d` or `-v`:

  ```bash
  earthlens download cmip6 --start 2050-01-01 --end 2050-12-31 --aoi=5,45,15,55 --option source_id=MPI-ESM1-2-HR \
      --option experiment_id=ssp585 --option variable_id=tas --option table_id=Amon
  ```

  - `source_id` is the model. `table_id` is `Amon` for monthly, `day` for daily and `Omon` for the sea.
  - **An area west of 0° longitude does not work.** If the area crosses 0°, its western part is missing, without a
    warning. Leave `--aoi` out: one year of monthly data for the whole world is less than 1 MB for a coarse model.
  - The file has no dates. Its bands are the time steps in order, and the file name has the first and last day.
  - The user has to name the model when they publish.

## Climate indices

| Source and dataset | What it is | Unit | Login |
|---|---|---|---|
| `climate_indices` `oni` | El Niño and La Niña, as a 3-month mean | °C | no |
| `climate_indices` `nao` | North Atlantic Oscillation | none | no |
| `climate_indices` `pdo` | Pacific Decadal Oscillation | none | no |

- One number per month for the whole world, as a table. An area is ignored.
- The index goes in `--variable`, which you can repeat. There are 10, among them `soi`, `ao`, `pna` and `amo`.
- Empty values at the end are not published yet. In late December 2026, `nao` ended in July and `oni` in October.

## Sun and wind energy

| Source and dataset | What it is | Where | Time step | Login |
|---|---|---|---|---|
| `solar_wind_atlas` `wind_100m` | Map of the mean wind speed at 100 m, on a 250 m grid | World | long-term mean | no |
| `solar_wind_atlas` `pvout` | Map of the electricity from solar panels, on a 1 km grid | World | long-term mean | no |
| `pvgis` `seriescalc` | Sun and solar power at one point | Europe, Africa, most of Asia, the Americas | hourly | no |
| `pvgis` `tmy` | A typical year of weather at one point | as above | hourly | no |
| `nrel` `nsrdb-psm3` | Sun at one point | the Americas, parts of other continents | hourly, 1998 to 2024 | NREL |
| `nrel` `wtk` | Wind at one point, 10 to 160 m high | United States | hourly, about 2007 to 2014 | NREL |

- **Which one:** `solar_wind_atlas` to compare places on a map, the others for the hours at one place.
- **`solar_wind_atlas`** needs no dates. The layer goes in `--variable`:

  ```bash
  earthlens download solar_wind_atlas -v wind_100m --aoi=12,55,12.5,55.5
  ```

  - The solar layers (`pvout`, `ghi`, `dni` and others) first download a file of about 2.7 GB **each**, for any area.
    Ask first. The wind layers only load the area.
  - `pvout` is in kWh per day for each kWp of panels. `capacity_factor_iec2` is a fraction from 0 to 1.
- **`pvgis`:** `point` has the **latitude first**, unlike `--aoi`:

  ```bash
  earthlens download pvgis -v seriescalc --start 2022-01-01 --end 2022-12-31 --option point=[45,8]
  ```

  - This gives the sun (`G(i)`, in W/m²), temperature and wind. For the electricity from solar panels, add an `--option`
    for each of `pvcalculation=1`, `peakpower=1` (kWp), `loss=14` (%), `angle=35` and `aspect=0` (south). `P` is then
    the power in watts.
  - It gives whole years. `tmy` ignores the dates, but fails without them.
  - An area becomes points every 0.1°, at most 400. Change that with `spacing_deg`.
- **`nrel`:** the product is an option, not `-d`: `--option product=wtk`. The default is `nsrdb-psm3`. The quantity goes
  in `--variable`, such as `ghi`, `dni` or `windspeed_100m`. `point` has the latitude first here too. Every point and
  year is one request, and one second. Times are local.

## Air quality

| Source and dataset | Where | Stations | Time step | Login |
|---|---|---|---|---|
| `eea_aq` `pm25` | Europe | official | hourly or daily, from 2002 | no |
| `airnow` `pm25` | United States, Canada | official | hourly | AirNow |
| `openaq` `pm25` | World | official and low-cost | hourly to yearly | OpenAQ |
| `sensor_community` `pm25` | World, many in European cities | low-cost, run by citizens | every few minutes | no |

All of these give a table. The pollutant goes in `--variable`: `pm25`, `pm10`, `no2`, `o3`, `so2` or `co`.

- **`eea_aq`** works per country, not per area. Give the two letters of the country:

  ```bash
  earthlens download eea-aq -v pm25 --start 2024-06-01 --end 2024-06-30 --option country=MT
  ```

  - The table has no coordinates, so you cannot pick a city or make a map. Say so.
  - It first downloads many years of the whole country. Malta took 12 seconds, a large country can be gigabytes.
  - `agg_type` tells whether a row is an hour or a day. Invalid measurements are empty.
- **`airnow`** gives the amount in `value` and the US air quality index in `aqi`.
- **`openaq`** gives daily means. For others, add `--cadence hourly`, `monthly`, `yearly` or `raw`. It stops at 500
  stations: change that with `max_locations`.
- **`sensor_community`** has `pm25`, `pm10`, `pm1`, `temperature`, `humidity` and `pressure`. It is not official data.
  - It only finds sensors that send data now, also when you ask for an old date. The newest day is yesterday.
  - If a large city gives an empty table, its list of live sensors is probably down. Do not say that there are none.
  - The licence (ODbL) asks for credit, and to share changed data under the same licence.
