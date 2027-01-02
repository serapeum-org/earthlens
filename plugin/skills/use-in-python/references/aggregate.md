# Totals and means while downloading

`aggregate=` makes one GeoTIFF per month, or another period, out of the time steps of a download:

```python
from earthlens.core import AggregationConfig, download

files = download(
    "chc",
    dataset="global-daily",
    variables=["precipitation"],
    start="2022-06-01",
    end="2022-08-31",
    aoi="basin.geojson",
    path="data/chirps",
    aggregate=AggregationConfig(freq="1MS", op="sum", min_count=28),
)
```

- **`freq`:** `"1D"` day, `"1MS"` month, `"QS-DEC"` season (December to February, and so on), `"YS"` year.
- **`op`:** `sum`, `mean`, `min`, `max` or `std`. Always set it. The default `auto` adds up rainfall and similar data.
- **`min_count`:** the number of time steps with data that a cell needs. Without it, a cell without any data gets a total
  of 0, which looks like no rain.
- The files go to the folder `aggregated` in `path`, and `files` names only them. Another place: `out_dir=`.

**It does not say when a period is incomplete.** Start and end on full months, or tell the user which ones are not.

**Do not use it for rainfall, runoff, evaporation or radiation of a normal ERA5 download.** That has only four steps
a day, so `sum` and `auto` give a total that is far too low. See
[the guide for ERA5](../../find-dataset/references/era5.md).

It works for these sources: `chc`, `ecmwf`, `nwp`, `amazon-s3`, `earthdata`, `cmems`, `erddap`, `openeo`,
`sentinel-hub`, `stac`, `ghsl` and `worldpop`. The others refuse it. For `gee`, use `cadence="monthly"` and `reducer=`.
For files that are already there, use the `summarise-data` skill.
