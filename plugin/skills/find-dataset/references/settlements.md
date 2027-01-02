# Settlements and buildings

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
- For single buildings and roads, see [roads-buildings-places.md](roads-buildings-places.md).
