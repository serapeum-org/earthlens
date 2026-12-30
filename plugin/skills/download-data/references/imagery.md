# Imagery

## Satellite images

| Source and dataset | Example band | Grid | Login |
|---|---|---|---|
| `s3` `sentinel-2-l2a` | `B04` (red) | 10 m | no |
| `stac` `earth-search/sentinel-2-l2a` | `red` | 10 m | no |
| `gee` `COPERNICUS/S2_SR_HARMONIZED` | `B4` (red) | 10 m | Earth Engine |

- For a small area, prefer `stac`. It reads only the part of the image inside the area. `s3` fetches whole tiles of
  110 km, about 200 MB per band.
- The same band has a different name in each source. Take it from `datasets show`.
- Ask what the image is for, and how much cloud is acceptable. A few clear scenes are usually better than every scene.
- Images are large. Always check the size first.

## Earth Engine options

Add two options to every `gee` download:

```bash
earthlens download gee ... --option engine=pixels --option nodata=-9999
```

- **`nodata=-9999`:** without it, missing cells, such as clouds or the sea, are stored as 0 and not marked. Zero
  rainfall and no rainfall data then look the same. For images with whole numbers above zero, such as Sentinel-2, use
  `nodata=0`.
- **`engine=pixels`:** without it, `nodata` is ignored.

`gee` makes one file per day. `--cadence monthly` or `yearly` makes one per month or year, and `--cadence raw` makes one
for the whole period:

- `--start` and `--end` take whole days. A time of day is refused.
- With `monthly` or `yearly`, the first and last file hold only the days that were asked for. If one of them is not a
  whole month or year, tell the user.
- If there are several images for one file, it holds their average, or what `default_reducer` in `datasets show` says.
  For IMERG, the file is a mean rate in mm/hr, so multiply a daily file by 24 for the total.
- It leaves out a day without an image, with a warning on stderr. For images, ask for a few weeks, because a single day
  often has none.
