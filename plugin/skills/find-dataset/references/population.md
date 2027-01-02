# Population

| Source and dataset | What it is | Grid | Years | Login |
|---|---|---|---|---|
| `worldpop` `pop` | People per cell | 100 m or 1 km | each year, 2000 to 2020. Newer release: 2015 to 2030 | no |
| `worldpop` `pop_density` | People per km² | 1 km | each year, 2000 to 2020 | no |
| `worldpop` `age_structures` | People per cell, by sex and 18 age groups | 100 m | each year, 2000 to 2020 | no |
| `ghsl` `GHS_POP` | People per cell | 100 m or 1 km | every 5 years, 1975 to 2030 | no |
| `ghsl` `GHS_WUP_POP` | The same, with projections | 1 km | every 5 years, 1975 to 2100 | no |

- **Which one:** WorldPop for a certain year or for age groups. GHSL for change over decades, or to compare people with
  [buildings and towns](settlements.md).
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
