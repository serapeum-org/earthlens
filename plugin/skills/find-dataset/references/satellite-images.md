# Satellite images

| Source and dataset | Example band | Grid | Login |
|---|---|---|---|
| `s3` `sentinel-2-l2a` | `B04` (red) | 10 m | no |
| `stac` `earth-search/sentinel-2-l2a` | `red` | 10 m | no |
| `gee` `COPERNICUS/S2_SR_HARMONIZED` | `B4` (red) | 10 m | Earth Engine |

- `stac` and `s3` cut the result to the area, but first fetch the whole tile: 110 km wide, about 200 MB per band and
  date. Prefer `stac`, which deletes it afterwards. `s3` keeps it in the folder `_raw`.
- The same band has a different name in each source. The check of the dataset lists them.
- Ask what the image is for, and how much cloud is acceptable. A few clear scenes are usually better than every scene.
- Images are large. Always check the size first.
- For a dataset of `gee`, also read [earth-engine.md](earth-engine.md). It has the options that every one needs.
