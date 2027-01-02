# Radar and heavy rain

| Source and dataset | What it is | Where | Time step | Period | Login |
|---|---|---|---|---|---|
| `radklim` `radklim-rw` | Rain from radar, corrected with gauges, on a 1 km grid | Germany | hourly | 2001 to 2025 | no |
| `radklim` `radklim-yw` | The same | Germany | 5 minutes | 2001 to 2025 | no |
| `radklim` `radolan-rw` | The same for now, not suited for statistics | Germany | an hourly total every 10 minutes | last 2 days | no |
| `catrare` `t5` | Heavy rain events, as polygons or points | Germany | one row per event | 2001 to 2025 | no |
| `radar` `KTLX` (Oklahoma City) | Raw scans of one station (NEXRAD) | United States | 5 to 10 minutes | last 2 to 3 days | no |

- **Which one:** `catrare` tells when and where it rained heavily. `radklim-rw` has the amounts.
- **`radklim-rw` and `radklim-yw`** are one archive per year for all of Germany, about 800 MB and 13 GB. A smaller area
  or a shorter period does not help, and the dry run gives no size. Ask first.
- **`radolan-rw`:** each file is the rain of the last 60 minutes. To add up hours, take one file per hour, not all six.
  The values are in tenths of a millimetre, and 65535 means no data. The files cover all of Germany.

  ```bash
  earthlens download radklim -d radolan-rw --start 2026-12-29T08:00:00 --end 2026-12-29T09:00:00
  ```

- **`catrare`** has no `-d`. The dataset goes in an option:

  ```bash
  earthlens download catrare --start 2021-07-13 --end 2021-07-15 --aoi=6,50,8,51.5 --option threshold=t5
  ```

  - `t5` has rain that comes once in 5 years or less often. `w3` selects by severity.
  - `Duration` is in hours, `RRmax` is the most rain at one place in mm, `Area` counts cells of 1 km.
  - An event that touches the area comes with its whole polygon. For the place with the most rain, add
    `--option geometry_layer=points`.
  - The first request takes over two minutes.
- **`radar`** takes the station in `--variable`. Find it by the name
  of a town, such as `earthlens datasets search oklahoma --provider radar --limit 10 --json`.

  ```bash
  earthlens download radar -v KTLX --start 2026-12-29T12:00:00 --end 2026-12-29T12:15:00
  ```

  - `radar.geojson` only lists the scans. They are the `.ar2v` files beside it, about 2 MB each. They are not rain
    amounts, and need a special program such as the Python package `pyart`. Say so before the download.
  - Even one scan takes one to two minutes, and so does the dry run.
- `inspect_file.py` cannot read files of `radolan-rw` and `radar`.
- The German data is free with credit to Deutscher Wetterdienst (CC-BY-4.0).
