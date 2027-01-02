# Vegetation, surface temperature and other products

| Source and dataset | What it is | Grid | Time step | From | Login |
|---|---|---|---|---|---|
| `stac` `planetary-computer/modis-13Q1-061` | How green the land is (NDVI, EVI) | 250 m | 8 days | 2000 | no |
| `jaxa` `sgli-ndvi-d-monthly` | The same (NDVI) | 0.025° | monthly | 2018 | no |
| `jaxa` `modis-ndvi-monthly` | The same (NDVI) | 0.05° | monthly | 2002 | no |
| `jaxa` `sgli-lst-d-daily` | Temperature of the land surface by day, in kelvin | 0.025° | daily | 2018 | no |
| `earthdata` `MOD13Q1_061` | NDVI and EVI, original files | 250 m | 16 days | 2000 | Earthdata |

- NDVI goes from -1 to 1. Higher is greener. For NDVI on a 10 m grid, see
  [Images worked out on a server](server-side-images.md).
- The temperature of the surface is not the temperature of the air. Clouds leave gaps in it.
- **`stac` MODIS:** add `--option epsg=4326` for lon/lat. The file stores NDVI × 10,000, but its built-in scale is
  wrong. A program that uses it, such as `inspect_file.py`, shows up to 90,000,000: divide that by 100,000,000.

  ```bash
  earthlens download stac -d planetary-computer/modis-13Q1-061 -v 250m_16_days_NDVI --start 2024-06-25 \
      --end 2024-06-30 --aoi=5.6,51.95,5.8,52.1 --option epsg=4326
  ```

- **`jaxa`** takes the dataset in `--variable`, and always needs `resolution`, in cells per degree: 40 for `sgli`, 20
  for `modis`. Without it, the message is `Please use method filterResolution before filterBounds`.

  ```bash
  earthlens download jaxa -v sgli-ndvi-d-monthly --start 2024-07-01 --end 2024-07-31 --aoi=5,44,10,49 \
      --option resolution=40
  ```

  - One request gives one time step: a single month or day. For more, send one request each, with its own `--out`,
    because the file names have no date.
  - If a cell is missing, `inspect_file.py` shows `null` for `min` and `max`, even when the other cells are fine.
  - `--json` prints progress first. The JSON is the last line.
  - Datasets with `"protocol": "gportal"` in `datasets show` do not work now, because JAXA closed their search service.
- **`earthdata`** has about 8,000 NASA datasets, such as lights at night (`VNP46A2_2`) and forest height
  (`GEDI02_A_002`). It needs Python 3.12, and gives whole files, not cut, with every band.
