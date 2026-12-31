# How large a download is

Large downloads usually come from the source's file layout, not from the user's area. For example, `s3` `era5` stores
one global file per variable per month, so one day over a small area still needs a file of about 1.1 GB. `ecmwf` cuts
the area on the server, so it is the better choice for a small region.

Check before you download:

```bash
earthlens download s3 -d era5 -v t2m --start 2022-06-01 --end 2022-06-01 --aoi=-74.9,4.1,-74.7,4.3 --dry-run --json
```

**Do not use the size that `gee` reports.** It is the size of the whole scenes with all their bands, often thousands of
times too large. Count the cells in the area instead, at up to 4 bytes per cell, band and date.

`null` for `size_bytes` means unknown, not zero. `chc` and `ecmwf` never report a size. Then:

- **`chc`:** the finished files are small, but earthlens first fetches the global file for every time step. For daily
  CHIRPS 2.0 that is about 3 MB to transfer per day, whatever the area. Ten years is about 11 GB. earthlens deletes the
  global files as it goes.
- **Other datasets with time steps:** download one step, look at its size and multiply.
- **Datasets without time steps:** use the size on the provider's page.

Always tell the user that it is an estimate.
