# Earth Engine options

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
- If there are several images for one file, it holds their average, or what `default_reducer` in the check of the
  dataset says. For IMERG, the file is a mean rate in mm/hr, so multiply a daily file by 24 for the total.
- It leaves out a day without an image, with a warning on stderr. For images, ask for a few weeks, because a single day
  often has none.
