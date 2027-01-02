# Sun and wind energy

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
