# Land

Elevation, sea floor and lake depth, soil, population, settlements, glaciers, protected areas, and plants and animals.
For land cover, forests and vegetation, see [imagery.md](imagery.md).

`soilgrids`, `glaciers`, `gbif`, `iucn` and `wdpa` take the dataset in `--variable`. With `--dataset`, they stop with a
long Python error about a `list`.

## Elevation

| Source and dataset | What it is | Grid | Login |
|---|---|---|---|
| `dem` `cop-dem-glo-30` | Surface height, including trees and buildings | 30 m | no |
| `dem` `cop-dem-glo-90` | The same, coarser | 90 m | no |
| `fabdem` `fabdem` | Ground height, with trees and buildings removed | 30 m | no |

- For flood or river modelling, ground height is usually what the user needs, so suggest FABDEM. Its licence
  (CC BY-NC-SA 4.0) does not allow commercial use.
- Elevation does not change over time, so do not ask for dates.
- `dem` gives whole 1° by 1° tiles and does not cut them to the area. Tell the user.
- `fabdem` takes only an area. Do not pass `--dataset` or `--variable`, because it rejects both.
- FABDEM comes in 10° by 10° files of 0.8 to 2.4 GB. Even a small area needs a whole file, so warn the user first.

## Sea floor and lake depth

| Source and dataset | What it is | Where | Grid | Login |
|---|---|---|---|---|
| `bathymetry` `emodnet` | Depth of the sea floor, newest release | seas of Europe and the north-east Atlantic | about 115 m | no |
| `bathymetry` `etopo1_ice` | Depth of the sea floor and height of the land, with the ice sheets | world | about 1.9 km | no |
| `bathymetry` `etopo1_bedrock` | The same, with the ground under the ice sheets | world | about 1.9 km | no |
| `gee` `projects/sat-io/open-datasets/GLOBathy/GLOBathy_bathymetry` | Depth of lakes | world | 30 m | Earth Engine |

- In the seas of Europe, use EMODnet. ETOPO1 is too coarse for a harbour or a small bay.
- `bathymetry` is in metres, and **below sea level is negative**: a depth of 50 m is -50. GLOBathy gives the depth as a
  positive number.
- `bathymetry` needs no dates, and the server cuts the area.
- EMODnet covers longitude -70.5 to 43 and latitude 11 to 90. Cells outside are 0, which looks like sea level.
- Do not use `gebco_2020`. Its server no longer has it, so the request fails with a 404 error.
- The ETOPO1 server is slow, from 20 seconds to over a minute. If it does not answer, try once more.
- Licence: EMODnet is free with attribution. ETOPO1 is in the public domain.

## Soil

`soilgrids` has soil maps of the world on a 250 m grid, with no login and no dates. The server cuts the area.

| Source and dataset | What it is | Divide by | To get |
|---|---|---|---|
| `soilgrids` `clay` | Part of the soil that is clay | 10 | % |
| `soilgrids` `sand` | Part of the soil that is sand | 10 | % |
| `soilgrids` `soc` | Organic carbon | 10 | g/kg |
| `soilgrids` `phh2o` | pH in water | 10 | pH |
| `soilgrids` `bdod` | Weight of dry soil for its volume (bulk density) | 100 | kg/dm³ |
| `soilgrids` `nitrogen` | Nitrogen | 100 | g/kg |

- **The files hold whole numbers that have to be divided first**, as the table says. A pH of 65 is 6.5. Always tell the
  user. For the others, divide by 10: `silt` (%), `cfvo` (stones, % of the volume), `cec` (cmol(c)/kg), `ocd` (kg/m³)
  and `ocs` (kg/m²).
- Each property gives six files, one per depth. Choose the depths:

  ```bash
  earthlens download soilgrids -v clay -v phh2o --aoi=5.6,51.9,5.8,52.1 --option "depths=['0-5cm','5-15cm']"
  ```

  The others are `15-30cm`, `30-60cm`, `60-100cm` and `100-200cm`. `ocs` has only `0-30cm`.
- The values are the mean of a prediction, not measurements. For the uncertainty, add
  `--option "quantiles=['Q0.05','mean','Q0.95']"`.
- The licence is CC-BY-4.0. The user has to cite SoilGrids 2.0 (Poggio et al., 2021).

## Population

| Source and dataset | What it is | Grid | Years | Login |
|---|---|---|---|---|
| `worldpop` `pop` | People per cell | 100 m or 1 km | each year, 2000 to 2020. Newer release: 2015 to 2030 | no |
| `worldpop` `pop_density` | People per km² | 1 km | each year, 2000 to 2020 | no |
| `worldpop` `age_structures` | People per cell, by sex and 18 age groups | 100 m | each year, 2000 to 2020 | no |
| `ghsl` `GHS_POP` | People per cell | 100 m or 1 km | every 5 years, 1975 to 2030 | no |
| `ghsl` `GHS_WUP_POP` | The same, with projections | 1 km | every 5 years, 1975 to 2100 | no |

- **Which one:** WorldPop for a certain year or for age groups. GHSL for change over decades, or to compare people with
  [buildings and towns](#settlements-and-buildings).
- Except for `pop_density`, a cell holds the number of people in it. Add the cells up for a total.
- **For `worldpop`, give the area as a file**, such as GeoJSON. It does not cut to a `W,S,E,N` box: you then get every
  country that is near the box, whole. If the user has only a box, write it to a GeoJSON file first. A point is refused.
  For a full country, use its code of three letters, as in the example below.
- `worldpop` first fetches the whole file of each country near the area. At 100 m, Luxembourg is 2 MB, but Germany is
  307 MB, and a small box in Luxembourg fetches both. `--option resolution=1km` has files under 5 MB.
- For a year after 2020, both extra options are needed. This release puts people only where there are buildings:

  ```bash
  earthlens download worldpop -v pop --start 2025-01-01 --end 2025-12-31 --aoi=LUX \
      --option generation=R2025A --option constrained=true
  ```

- `age_structures` gives 36 files per year, and a table with the totals for the area.
- Licence: `worldpop` is CC-BY-4.0. `ghsl` is free with attribution.

## Settlements and buildings

| Source and dataset | What it is | Grid | Years | Login |
|---|---|---|---|---|
| `ghsl` `GHS_BUILT_S` | Area covered by buildings, in m² per cell | 100 m or 1 km | every 5 years, 1975 to 2030 | no |
| `ghsl` `GHS_BUILT_H_ANBH` | Height of buildings, in m | 100 m | 2018 | no |
| `ghsl` `GHS_SMOD` | Kind of settlement, from city to empty land, as codes | 1 km | every 5 years, 1975 to 2030 | no |

- A period gives one file for each of its 5-year steps. For a year in between, the nearest step is used: 2023 gives
  2025. Tell the user which year they got.
- **For totals of `GHS_POP` or `GHS_BUILT_S`, add `--option resolution=3ss`** (about 90 m). That grid is already in
  lon/lat. The normal 100 m grid is converted to it, so its totals are not exact:

  ```bash
  earthlens download ghsl -v GHS_POP --start 2020-01-01 --end 2020-12-31 --aoi=6.1,49.5,6.3,49.7 \
      --option resolution=3ss
  ```

- `GHS_SMOD`, and everything at 1 km, is one file for the whole world, about 300 MB per year. Finer grids come in tiles.
- The codes of `GHS_SMOD` are in the `.legend.json` file beside the result. 30 is a city centre, 10 is water.
- `File is not a zip file` means that the server of the JRC is closed. Say so, and try another day.
- For single buildings and roads, see [hazards.md](hazards.md#roads-buildings-and-places).

## Glaciers

| Source and dataset | What it is | Result | Login |
|---|---|---|---|
| `glaciers` `rgi:outlines` | One outline per glacier, with its date, area and height | shapes | no |
| `glaciers` `glims:outlines` | Outlines of the same glaciers in different years | shapes | no |
| `glaciers` `wgms:mass_balance` | Ice gained or lost, per glacier and year, in metres of water | table | no |
| `glaciers` `wgms:front_variation` | How far the end of a glacier moved, in metres. Negative is a retreat | table | no |

- For a map of glaciers, use `rgi:outlines`. In `glims:outlines`, a glacier appears several times: compare `src_date`.
- `glims:outlines` needs an area. `--option max_features=200` limits it. If you get exactly that many, there are more.
- The two tables cover only glaciers that somebody measured. Filter them by area, or by a part of the name:

  ```bash
  earthlens download glaciers -v wgms:front_variation --option glacier_name=aletsch
  ```

- No dates are needed, and `--start` and `--end` do not filter the rows.
- RGI and GLIMS are CC-BY-4.0. The citation is printed on stderr.

## Protected areas

`wdpa` gives national parks and other protected areas as polygons. It needs a token (`WDPA_TOKEN`), even for a dry run.

| Source and dataset | What it is | Result | Login |
|---|---|---|---|
| `wdpa` `KEN` | Protected areas of Kenya. Any country works, by its code of three letters | shapes | Protected Planet |

- You always get the whole country. **An area is ignored.**
- `--start` and `--end` are required, but have no effect. The data is the current list.
- For a single protected area, give its WDPA number in `--variable`.
- Areas that are only known as a point are left out.
- Commercial use needs written permission, sharing the data is restricted, and the user has to cite it. Tell the user
  before the download.

## Plants and animals

For species in the sea, there is also `obis`: see [ocean.md](ocean.md#marine-species).

| Source and dataset | What it is | Result | Login |
|---|---|---|---|
| `gbif` `birds` | Sightings of birds. Also `mammals`, `animals`, `plants` and `fungi` | points | no |
| `iucn` `KE` | How threatened the species of a country are (Red List). `KE` is Kenya | table | IUCN |

```bash
earthlens download gbif -v birds --start 2020-01-01 --end 2020-12-31 --aoi=-0.1,51.5,0,51.6 --option max_records=5000
```

- **`gbif`:** for one species, use `-v "taxon:Panthera leo"`, with the scientific name.
  - `max_records` is the limit, at most 100,000. stderr says if there are more: `matched 46973 records; capped at 5000`.
  - **A capped result is not a fair sample.** In a test for all of 2020, the first 600 were all from January. Suggest a
    smaller area or a shorter period.
  - If there are none, you still get a file, with 0 features.
  - Some records do not allow commercial use, and earthlens does not warn. Look for `by-nc` in the `license` column.
  - Sightings show where people looked, not where the species lives.
- **`iucn`** needs a token (`IUCN_TOKEN`), also for `--dry-run`. Dates are required, but have no effect.
  - For one species, use `-v "species:Panthera leo"`. The rows are its assessments. The current one has `latest` true.
  - For a country, use `-v country:KE`, with a code of two letters. **You get only the first 100 assessments**, so do
    not call it the full list.
  - No commercial use, and no sharing of the data without written permission from the IUCN.
