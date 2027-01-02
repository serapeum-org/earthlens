# Land cover

| Source and dataset | Variable | Grid | Year | Login |
|---|---|---|---|---|
| `s3` `esa-worldcover` | `map` | 10 m | 2021 | no |
| `gee` `ESA/WorldCover/v100` | `Map` | 10 m | 2020 | Earth Engine |
| `gee` `MODIS/061/MCD12Q1` | `LC_Type1` | 500 m | each year from 2001 | Earth Engine |

- Use `s3` for a detailed map, and `MCD12Q1` for changes over the years. WorldCover 2020 (v100) and 2021 (v200) are two
  versions of the map, so a difference between them is not always a real change.
- `s3` always gives 2021, **whatever the dates are**, but it needs dates:

  ```bash
  earthlens download s3 -d esa-worldcover -v map --start 2021-01-01 --end 2021-12-31 --aoi=5.6,51.9,5.7,52
  ```

- It first fetches the whole tile of 3° by 3°, such as 55 MB, and keeps it in the folder `_raw`. An area over several
  tiles gives several files.
- The values are codes, not amounts, so never average them. WorldCover: 10 trees, 20 shrubs, 30 grass, 40 crops,
  50 buildings, 60 bare, 70 snow and ice, 80 water, 90 wetland, 95 mangroves, 100 moss. For the others,
  name the band in the check of the dataset, such as `-d MODIS/061/MCD12Q1 -v LC_Type1`. It lists the classes.
- For land cover in `gee`, use `--option nodata=0`.
- For a dataset of `gee`, also read [earth-engine.md](earth-engine.md). It has the options that every one needs.
