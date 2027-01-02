# Points, polygons and cloud-free images with Earth Engine

Earth Engine can do the work on its own servers, and send only the result. All of this needs the login of `gee`.

## Values at points or in polygons

Give a `sampler` and a `geometry`. No image is downloaded:

```python
import geopandas as gpd

from earthlens.core import download
from earthlens.gee.sampling import RegionTimeSeriesSampler

tables = download(
    "gee",
    dataset="UCSB-CHG/CHIRPS/DAILY",
    variables=["precipitation"],
    start="2022-06-01",
    end="2022-06-30",
    aoi="basin.geojson",
    sampler=RegionTimeSeriesSampler(scale_m=5000, reducer="mean"),
    geometry=gpd.read_file("basin.geojson").to_crs(4326),
)
```

| The user wants | Sampler | Result |
|---|---|---|
| The value at each point, over time | `TimeSeriesSampler(scale_m=...)` | one table, a row per point and day |
| The mean of each polygon, over time | `RegionTimeSeriesSampler(scale_m=..., reducer="mean")` | one table, a row per polygon and day |
| The value at each point | `PointSampler(scale_m=...)` | one table per day |
| Several statistics of each polygon | `RegionSampler(scale_m=..., stats=("mean", "max"))` | one table per day |
| The area of each class in a land cover map | `ZonalHistogram(scale_m=..., class_band="Map", normalize="area")` | one table per day |

- `scale_m` is the grid size in metres at which Earth Engine reads the data. Take the one of the dataset: a smaller one
  adds no detail, and a larger one averages.
- `timestamp` counts milliseconds from 1970, in UTC. `pandas.to_datetime(table["timestamp"], unit="ms")` makes dates.
- Set `reducer=` or `stats=`. Without it, the column is called `first` and has the value of one cell.
- Never take the mean of a land cover map. Its values are codes.
- Large polygons can run out of memory on the server: add `tile_scale=4` to `RegionSampler`, up to 16.

## One image without clouds

Take the median of many scenes, without their cloudy cells:

```python
from earthlens.core import download
from earthlens.gee.cloud_masks import sentinel2_scl
from earthlens.gee.filters import ByCloudCoverLte

files = download(
    "gee",
    dataset="COPERNICUS/S2_SR_HARMONIZED",
    variables=["B4", "B3", "B2"],
    start="2022-06-01",
    end="2022-08-31",
    cadence="raw",
    reducer="median",
    filters=[ByCloudCoverLte(max_pct=60, property_name="CLOUDY_PIXEL_PERCENTAGE")],
    cloud_mask=sentinel2_scl,
    aoi="basin.geojson",
    scale=20,
    engine="pixels",
    nodata=0,
    path="data/sentinel2",
)
```

- `cadence="raw"` makes one image of the whole period. `"monthly"` makes one per month.
- For Landsat, use `landsat_sr` from the same module, and `ByCloudCoverLte(max_pct=60)`.
- Cells that were cloudy in every scene stay empty. If there are many, take a longer period.
- The values are whole numbers that have to be scaled: by 0.0001 for Sentinel-2. The check of the dataset shows this in
  `how_to_read`.
- **Size:** one band has up to 4 bytes per cell. At 20 m, 100 km by 100 km is 25 million cells, so about 100 MB per
  band.

## Results that are too large for one download

Earth Engine sends at most 32,768 cells per side at once. Above that, the download stops with a `ValueError` before it
starts. Then add one of these to the arguments:

- **`auto_split=True`** fetches the area in parts and joins them. Use this first.
- **`export_via="gcs", gcs_bucket="NAME"`** writes to a bucket of Google Cloud. The service account needs the role
  `roles/storage.objectAdmin` on it.
- **`export_via="drive", drive_folder="NAME"`** writes to Google Drive.

The last two can take long, and the result is a text such as `gs://...` instead of a file on this computer.
