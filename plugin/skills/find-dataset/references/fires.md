# Fires

| Source and dataset | Grid | Period | Login |
|---|---|---|---|
| `firms` `VIIRS_SNPP_NRT` | 375 m | about the last two months | FIRMS key |
| `firms` `VIIRS_SNPP_SP` | 375 m | archive from 2012 | FIRMS key |
| `firms` `MODIS_SP` | 1 km | archive from 2000 | FIRMS key |
| `gee` `MODIS/061/MCD64A1` | 500 m, burned area per month | from 2000 | Earth Engine |

- **Which one:** `firms` gives a point for each fire that a satellite saw as it passed. It does not give the edge of a
  fire or the burned area. For that, take `gee`.
- The dataset goes in `--variable`. Names with `NRT` are fast and recent, names with `SP` are the checked archive. An
  old date with an `NRT` dataset gives an empty result:

  ```bash
  earthlens download firms -v VIIRS_SNPP_SP --start 2020-08-01 --end 2020-08-10 --aoi=-120,35,-119,36 \
      --option min_confidence=50
  ```

- `frp` is the power of the fire in megawatts. Use `confidence_pct` (0 to 100), because `confidence` differs per
  satellite.
- For a dataset of `gee`, also read [earth-engine.md](earth-engine.md). It has the options that every one needs.
