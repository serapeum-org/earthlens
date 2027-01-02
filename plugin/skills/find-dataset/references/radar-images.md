# Radar images

Radar works at night and through clouds, so it is a good choice for floods or for places with many clouds.

| Source and dataset | What it is | Size | From | Login |
|---|---|---|---|---|
| `asf` `opera-rtc-s1` | Strength of the signal, corrected for the terrain, 30 m grid | about 7 MB per piece | 2016 | Earthdata |
| `asf` `sentinel-1-grd` | Strength of the signal, original scene | 1 to 1.7 GB per scene | 2014 | Earthdata |
| `asf` `sentinel-1-slc` | The full signal, to measure how the ground moves (InSAR) | 4 to 8 GB per scene | 2014 | Earthdata |
| `gee` `COPERNICUS/S1_GRD` | `VV` in decibels, 10 m grid, cut to the area | small | 2014 | Earth Engine |

- **Which one:** `gee` for a map of a small area. `asf` for the original files, or for InSAR.
- **`asf`** takes the dataset in `--variable`. With `--dataset`, it stops with the message `0`.
  - The area only chooses the scenes. The files are not cut.
  - Always set `max_results`. A dry run needs no login and says how many scenes there are, but not their size.
  - The user has to approve the app of the Alaska Satellite Facility once, in their Earthdata profile.
  - `opera-rtc-s1` has one small piece per strip of a scene. It gives only the `VH` signal, not `VV`.
  - Other options are `flight_direction=ASCENDING` or `DESCENDING`, `polarization=VV+VH` and `beam_mode=IW`.

  ```bash
  earthlens download asf -v opera-rtc-s1 --start 2024-06-01 --end 2024-06-15 --aoi=5.6,51.9,5.8,52.1 \
      --option max_results=5
  ```

- For InSAR, `--option reference=<scene name>` finds the scenes that fit one `sentinel-1-slc` scene. Limit them with
  `temporal_baseline=[0,60]` (days) and `perpendicular_baseline=[-100,100]` (metres). No area is needed.
- For a dataset of `gee`, also read [earth-engine.md](earth-engine.md). It has the options that every one needs.
