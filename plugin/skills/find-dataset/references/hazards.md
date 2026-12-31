# Hazards, and maps of roads, buildings and borders

Earthquakes, floods, fires, disasters and their losses, risk scores and humanitarian data. This guide also has data that
users do not expect here: [roads, buildings and places](#roads-buildings-and-places), and [borders](#borders).

Almost all of it is tables, points or shapes, not grids. The sources differ in how they take the dataset and the
country:

| How to name the dataset | Sources |
|---|---|
| `--variable` | `fdsn`, `gdacs`, `firms`, `emdat`, `osm`, `risk_indicators` |
| `--dataset` | `overture`, `hdx`, `flodis`, `admin` |
| Neither. Everything goes in `--option` | `jrc`, `aqueduct`, `flopros`, `hanze`, `nsi` |

- With the wrong flag, the command stops with a long Python error, or with `addresses its data by facet keyword
  arguments`.
- `--option country=` is a code of three letters (`KEN`) for `admin`, `emdat`, `flodis` and `risk_indicators`, a code of
  two letters for `hanze`, and the English name (`Kenya`) for `aqueduct` and `flopros`.
- Most of these sources write the same data twice, under two names. `outputs` has the one to give to the user.

## Earthquakes

`fdsn` gives earthquakes as points, with no login. The catalog goes in `--variable`, not in `--dataset`:

```bash
earthlens download fdsn -v USGS --start 2024-01-01 --end 2024-01-31 --aoi=135,30,146,42 --option min_magnitude=5
```

- The whole end date is included, so this example covers all of January.
- Without `min_magnitude`, it leaves out small earthquakes. The limit is 4.5 for `USGS`. For the others, see
  `default_min_magnitude` in `earthlens datasets show fdsn <catalog> --json`.
- `USGS` covers the whole world. `earthlens datasets list --provider fdsn --json` has the others.

## Floods

| Source and dataset | What it is | Where | Login |
|---|---|---|---|
| `jrc` `efhm` | Map of the depth of a river flood, in metres, 90 m grid | Europe and the Mediterranean | no |
| `gee` `JRC/CEMS_GLOFAS/FloodHazard/v2_1` | The same kind of map, 90 m grid | world | Earth Engine |
| `aqueduct` `country` | People, GDP or urban damage in the flood zone, per country, state or river basin | world | no |
| `flopros` `flopros` | Against how rare a flood each region is protected, partly from a model | world | no |
| `nsi` `nfip` | Flood insurance claims, one row per claim | United States | no |
| `jrc` `sea_level_medium_term` | Forecast of the water level at sea, with tide, storm surge and waves, 0.25° grid | world | no |

- **Which one:** `jrc` `efhm` shows where the water comes and how deep. `aqueduct` has only totals per area. For floods
  that really happened, see [Disasters and their losses](#disasters-and-their-losses). For measured river flow, see
  [ocean.md](ocean.md#rivers-lakes-and-groundwater).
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

## Fires

| Source and dataset | Grid | Period | Login |
|---|---|---|---|
| `firms` `VIIRS_SNPP_NRT` | 375 m | about the last two months | FIRMS key |
| `firms` `VIIRS_SNPP_SP` | 375 m | archive from 2012 | FIRMS key |
| `firms` `MODIS_SP` | 1 km | archive from 2000 | FIRMS key |
| `gee` `MODIS/061/MCD64A1` | 500 m, burned area per month | from 2000 | Earth Engine |

- **Which one:** `firms` gives a point for each fire that a satellite saw as it passed. It does not give the edge of a
  fire or the burned area. For that, take `gee`.
- The dataset goes in `--variable`. Names with `NRT` are fast and recent, names with `SP` are the checked archive. An
  old date with an `NRT` dataset gives an empty result:

  ```bash
  earthlens download firms -v VIIRS_SNPP_SP --start 2020-08-01 --end 2020-08-10 --aoi=-120,35,-119,36 \
      --option min_confidence=50
  ```

- `frp` is the power of the fire in megawatts. Use `confidence_pct` (0 to 100), because `confidence` differs per
  satellite.

## Disasters and their losses

| Source and dataset | What it is | Where | Period | Login |
|---|---|---|---|---|
| `gdacs` `FL` | Alerts for floods, as points. Also `EQ`, `TC` (cyclones), `VO` (volcanoes), `WF` (fires), `DR` (droughts) | world | up to today | no |
| `emdat` `emdat:events` | Deaths, people affected and damage, one row per disaster | world | 1900 to 2024 | no |
| `emdat` `gdis:points` | Places of natural disasters, as points | world | 1960 to 2018 | Earthdata |
| `hanze` `River` | Floods with deaths, people affected and losses | Europe | 1871 to 2025 | no |
| `flodis` `damages` | Floods from `emdat` that a satellite also saw, with the people and infrastructure in the water | world | 2000 to 2018 | no |

- **Which one:** `gdacs` for recent disasters, `emdat` for losses, `hanze` for floods in Europe.
- **`gdacs` finds at most 100 alerts**, the newest ones, and only then cuts to the area. So even a short result can be
  incomplete. If stderr says `hard cap`, use shorter periods or fewer types. Without `alert_level`, small events come
  too:

  ```bash
  earthlens download gdacs -v TC -v FL --start 2024-01-01 --end 2024-12-31 --option "alert_level=[Orange, Red]"
  ```

  - `severity` is the magnitude for `EQ` and km/h for `TC`. For floods it is 0: use `alert_level`.
  - Points are the centre of an event, not the area it hit. For a complete list of earthquakes, use `fdsn`.
- **`emdat`: use the country, not an area.** Only 1 in 10 events has coordinates, and an area drops all the others. With
  an area, there are no droughts or wildfires at all:

  ```bash
  earthlens download emdat -v emdat:events --start 2000-01-01 --end 2010-12-31 \
      --option hazard=flood --option country=BGD
  ```

  - Only the years of the dates count. Damage is in thousands of US dollars, and it is empty for almost 4 of 5 events.
  - **The licence is strict:** free only for research, teaching and information by universities, non-profit institutes,
    international public organisations, governments and media. Other use needs a paid agreement with CRED. Nobody may
    pass the database on. Always tell the user.
  - `gdis:points` is CC-BY-4.0. Avoid `gdis:polygons`: it is a download of 2.2 GB.
- **`hanze`:** the filters are `country`, `region` (NUTS-3 code), `flood_type` (`River`, `Flash`, `Coastal`,
  `River/Coastal`) and an area. Greece is `EL` and the United Kingdom is `UK`:

  ```bash
  earthlens download hanze --start 1990-01-01 --end 2020-12-31 --option "country=[DE, NL]" --option flood_type=River
  ```

  - It gives a table. For a map of the regions with their number of floods, add `--option with_geometry=true`.
  - Compare years with `Losses (real value)`, in euros of 2025. More than half of the losses are empty. The figures are
    a beta version. The licence is CC-BY-4.0.
- **`flodis`:** filter with `--option country=MOZ`. An area does nothing. `-d displacement` has the people who had to
  leave their homes, from 2008. The licence is CC-BY-4.0.

## Risk scores per country

| Source and dataset | What it is | Login |
|---|---|---|
| `risk_indicators` `thinkhazard:all` | Level of 11 hazards, from very low to high | no |
| `risk_indicators` `inform:risk` | One score for the risk of a crisis, from 0 to 10 | no |
| `risk_indicators` `gfw:tree_cover_loss` | Hectares of forest lost per year | Global Forest Watch |

```bash
earthlens download risk-indicators -v thinkhazard:all --option country=KEN
```

- Give one dataset at a time. The result is a table for the whole country. An area does nothing.
- Without a country, `inform:risk` returns all countries. Its parts are `inform:hazard_exposure`,
  `inform:vulnerability` and `inform:coping_capacity`.
- `inform:climate_risk` comes from another model. Do not compare it with `inform:risk`.
- INFORM comes from JRC. `No INFORM Risk release workbook link found` can mean that the JRC site is closed.

## Humanitarian data

| Source and dataset | What it is | Login |
|---|---|---|
| `hdx` `acled-political-violence` | Conflict events and deaths per month and district, one Excel file of 43 MB | no |
| `hdx` `cod-ab-kenya` | Official borders for aid work, for one country | no |
| `hdx` `hotosm-uganda-roads` | OpenStreetMap roads of one country | no |

- `hdx` is the UN's data exchange. It gives whole files as they are. An area and dates do nothing.
- **Any HDX dataset works, also when the catalog does not list it.** The id is the last part of its web address on
  `data.humdata.org`. Choose the format with `--variable`. Without it, you can get every file:

  ```bash
  earthlens download hdx -d cod-ab-kenya -v GeoJSON
  ```

- **Files of borders are ZIP archives with a wrong ending**, such as `.geojson.zip.geojson`. Rename them to `.zip` and
  unpack them before you check them.
- The dry run does not know the size, and `wfp-food-prices` is 226 MB. Look at the dataset's page.
- Some datasets are old: `wfp-food-prices` stops in 2021 and `undp-gender-inequality-index` in 2014. Check the years,
  and tell the user.
- Each dataset has its own licence, on its page. For `acled`, the user has to agree to ACLED's terms of use.

## Roads, buildings and places

| Source and dataset | What it is | Largest area | Login |
|---|---|---|---|
| `osm` `live:roads` | Roads and paths of today. Also `live:buildings`, `live:hospitals`, `live:schools`, `live:cafes` | a town | no |
| `osm` `bulk:buildings` | One layer for a region or country. Also `bulk:roads`, `bulk:pois`, `bulk:landuse`, `bulk:natural` | a country | no |
| `overture` `buildings` | Buildings, many with height and type | 0.5 square degrees | no |
| `overture` `places` | Shops, offices, sights and other places, with a category | 9 square degrees | no |
| `overture` `transportation` | Roads and railways | 0.5 square degrees | no |

- **Which one:** `osm` `live:` is the fastest for a small area, and has every OpenStreetMap tag, such as name, road type
  and speed limit. `overture` `places` has more businesses. For a whole country, take `osm` `bulk:`.
- **`osm` `live:`** uses a free public server that can be slow or refuse requests. 1 km of a city took 9 to 17 seconds.
  Keep the area small, send one request at a time, and after a refusal wait some minutes:

  ```bash
  earthlens download osm -v live:roads --aoi=4.89,52.365,4.905,52.375
  ```

  - `live:roads` has footpaths and cycle paths too. The type is in `highway`.
  - It leaves out shapes that are made of several parts, so some large buildings and hospitals are missing.
  - For something else, give an Overpass query, with the quotes exactly as here. The `-v` is still needed, and only
    gives the file its name:

    ```bash
    earthlens download osm -v live:cafes --aoi=4.87,52.355,4.905,52.375 \
        --option "query='[out:json][timeout:60];(nwr[\"tourism\"=\"museum\"]({bbox}););out geom;'"
    ```

- **`osm` `bulk:`** first downloads the whole region: 9 MB for Malta, 1.4 GB for the Netherlands. Then it cuts to the
  area. Name the region as on `download.geofabrik.de`:

  ```bash
  earthlens download osm -v bulk:buildings --option region=europe/andorra --aoi=1.5,42.5,1.55,42.52
  ```

  It gives **only shapes**, without names, types or any other tag. If the user needs those, use `live:` or `overture`.
- **`history:` datasets of `osm` do not work.** Their server closed in November 2026. Do not offer them.
- **`overture`:** ask for GeoPackage, because the default `.parquet` files cannot be checked with `check-files`:

  ```bash
  earthlens download overture -d places --aoi=4.89,52.365,4.905,52.375 --option file_format=gpkg \
      --option "where=basic_category = 'restaurant' AND confidence > 0.7"
  ```

  - It is slow, also for a tiny area. For 1 km, places took 20 seconds, roads 50 and buildings 2 minutes. `where` makes
    the file smaller, not the download faster.
  - Places have a `confidence` from 0 to 1, and some are closed for good: see `operating_status`.
  - It is always the newest version, and dates do nothing.
- **Licence:** all `osm` data, and `overture` rows with `ODbL-1.0` in `license_id`, need the credit "© OpenStreetMap
  contributors". A database made from them has to be shared under the same licence. Tell the user.

## Borders

| Source and dataset | What it is | Where | Login |
|---|---|---|---|
| `admin` `geoboundaries:adm1` | Provinces of one country, in detail. `adm0` is the country, `adm2` to `adm5` are smaller units | world | no |
| `admin` `natural_earth:countries` | All countries in one file, simple shapes | world | no |
| `admin` `tiger:county` | Counties. Also `tiger:state` and `tiger:tract` | United States | no |
| `overture` `divisions` | Every border around a place, from country to neighbourhood | world | no |

- **For the regions of one country, take `geoboundaries` without asking,** and say so. The others are for other needs:
  all countries in one file, the United States, or everything around a place. Offer the `cod-ab` borders of `hdx` only
  to users who do aid work.
- **An area does nothing with `admin`.** You always get the whole country or the whole world:

  ```bash
  earthlens download admin -d geoboundaries:adm1 --option country=KEN
  ```

- Not every country has all levels: `404` for `geoboundaries` means that this one does not exist.
- `natural_earth:countries` is coarse. Add `--option scale=10m` for the most detail. Sometimes the command prints its
  result but does not end. The files are complete then, so stop it.
- `tiger:tract` needs the FIPS number of the state, such as `--option state=06` for California.
- `overture` `divisions` gives whole shapes, not cut to the area: 26 MB for 1 km of a city.
- `cgaz:adm0`, `cgaz:adm1` and `cgaz:adm2` are the whole world without gaps, in one file of 145 to 240 MB.
- Licences: `geoboundaries` and `cgaz` are CC-BY-4.0. `natural_earth` and `tiger` are in the public domain.
