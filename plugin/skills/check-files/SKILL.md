---
name: check-files
description: Say what is in a geodata file and whether it is complete and plausible, for NetCDF, GeoTIFF, GeoJSON, shapefiles and tables. Use when the user asks what a file contains, which area, dates or values it has, whether a download is complete, or why it looks empty. Not for plots, statistics or changing files.
---

# Check files

```bash
python "${CLAUDE_SKILL_DIR}/scripts/inspect_file.py" FILE [FILE ...]
```

Use the Python that has earthlens. If there is none, use the `install-earthlens` skill. The script prints one JSON
object per file and changes nothing. It reads GeoTIFF, NetCDF, `.geojson`, `.json`, `.gpkg`, `.shp`, `.fgb` and `.csv`.

## A location file

It prints the CRS, the geometry types and the lon/lat box as west, south, east, north. Tell the user the CRS and the
box, so they can spot a wrong file. If the CRS is `null`, ask which one the file uses, unless the box is clearly
lon/lat.

## Data

**Show every text in `warnings` to the user.** They are what the script found suspicious by itself.

Compare the result with what the user asked for, or with what the file claims to be:

- **Dates:** is every time step there? Count the files or `steps`.
- **Area:** does `bbox` cover the requested box? A difference of one cell is normal.
- **Values:** is `cells_with_data` above zero, and are `min` and `max` believable for the unit? Cells without data are
  normal over the sea, or outside a polygon.
- **Unit:** if `unit` is `null`, the file does not name one. Take it from the dataset's guide, or ask.
- **`nodata` is `null`:** the file cannot tell missing cells from real values, so `cells_with_data` counts them all. For
  `gee` files, [earth-engine.md](../find-dataset/references/earth-engine.md) has the options that prevent it.
- **Tables and points:** are `rows` or `features` above zero?

Report anything that does not match. Do not hide it or fix it silently, and do not plot or analyse the data unless the
user asked for that.
