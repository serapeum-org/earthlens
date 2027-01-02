# Floods

| Source and dataset | What it is | Where | Login |
|---|---|---|---|
| `jrc` `efhm` | Map of the depth of a river flood, in metres, 90 m grid | Europe and the Mediterranean | no |
| `gee` `JRC/CEMS_GLOFAS/FloodHazard/v2_1` | The same kind of map, 90 m grid | world | Earth Engine |
| `aqueduct` `country` | People, GDP or urban damage in the flood zone, per country, state or river basin | world | no |
| `flopros` `flopros` | Against how rare a flood each region is protected, partly from a model | world | no |
| `nsi` `nfip` | Flood insurance claims, one row per claim | United States | no |
| `jrc` `sea_level_medium_term` | Forecast of the water level at sea, with tide, storm surge and waves, 0.25° grid | world | no |

- **Which one:** `jrc` `efhm` shows where the water comes and how deep. `aqueduct` has only totals per area. For floods
  that really happened, see [Disasters and their losses](disasters.md). For measured river flow, see
  [rivers-and-groundwater.md](rivers-and-groundwater.md).
- `jrc`, `aqueduct`, `flopros` and `nsi` take everything in `--option`. There, `country=` is the English name, such as
  `Kenya`, for `aqueduct` and `flopros`.
- A **return period** says how rare a flood is. The 100-year flood has a chance of 1 in 100 in any year.
- **`jrc` flood maps** need an area and cut to it. The return periods are 10, 20, 30, 40, 50, 75, 100, 200 and 500
  years, with one file for each. Do not add `--dataset`:

  ```bash
  earthlens download jrc --aoi=4.9,51.8,5.1,52 --option return_periods=[10,100]
  ```

- **Sea level forecast:** the source name is `jrc:sea-level-forecast`, with an area and `--option product=medium_term`
  (15 days) or `product=subseasonal` (46 days). The file has one band per time step. Old forecasts are deleted.
- **When the JRC server is closed**, the message misleads: `not recognized as being in a supported file format`, or
  `no complete cycle`. Tell the user that the server is down.
- **`aqueduct`:** choose `admin_level` (`country`, `state`, `basin`) and `metric` (`population_affected`,
  `gdp_affected`, `urban_damage`):

  ```bash
  earthlens download aqueduct --aoi=32,-5,42,5 --option admin_level=basin \
      --option metric=population_affected --option return_period=100
  ```

  - It has only 2010 and 2030, and only river floods. For 2030, add `--option year=2030` and a scenario, such as
    `--option scenario=ssp2-rcp8p5`.
  - An area selects basins but does not cut them. This example returns the whole Nile and Congo, with their totals.
- **`flopros`:** take `--option layer=merged_riverine`. The value is the return period in years. In every layer, 0 means
  that nothing is recorded, not that there is no protection.
- **`nsi`:** claims need a filter with `state`, `county` (its FIPS number, in quotes) or `year`. An area does nothing:

  ```bash
  earthlens download nfip --option "filters={county: '22071', year: 2005}" --option max_records=500
  ```

  - stderr says how many claims there are in all: 71,538 here. Many amounts are empty.
  - `structures` (buildings and their value) and `nfhl` (official flood zones) did not work in December 2026. Do not
    promise them.
- Licences: `jrc` and `aqueduct` are CC-BY-4.0, `flopros` is CC-BY-3.0, `nsi` is in the public domain.
- For a dataset of `gee`, also read [earth-engine.md](earth-engine.md). It has the options that every one needs.
