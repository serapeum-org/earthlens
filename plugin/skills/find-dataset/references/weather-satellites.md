# Weather satellites

| Source and dataset | What it is | Where | Images | Login |
|---|---|---|---|---|
| `s3` `goes` | One channel, cut to the area | the Americas | one per day, at 00:00 UTC | no |
| `goes` `abi-l2-cmip` | One channel, whole image | the Americas | every 5 minutes | no |
| `eumetsat` `msg-hrseviri` | All channels (Meteosat), whole image | Europe, Africa | every 15 minutes, from 2004 | EUMETSAT |
| `eumetsat` `mtg-fci-l1c` | The same from the newest Meteosat | Europe, Africa | every 10 minutes, from September 2024 | EUMETSAT |
| `eumetsat` `msg-cloud-mask` | Where there are clouds | Europe, Africa | every 15 minutes, from 2004 | EUMETSAT |
| `jaxa` `himawari-ahi-fldk` | One channel, whole image | Asia and the Pacific | every 10 minutes, only the last 30 days | JAXA P-Tree |

- For clouds, take channel `C13` (heat, in kelvin), which works day and night. `C02` is visible light. It is dark at
  night, and 00:00 UTC is evening or night in the Americas.
- **The satellite over America changed in April 2025.** After that, `s3` finds nothing, unless you name the new one:

  ```bash
  earthlens download amazon-s3 -d goes -v C13 --start 2026-12-28 --end 2026-12-28 --aoi=-80,25,-78,27 \
      --option bucket=noaa-goes19
  ```

  In `goes` `abi-l2-cmip` it is the other way round: before April 2025, add `--option satellite=16`.
- **`goes` `abi-l2-cmip`** can choose the time of day. This gives one image of 4 MB, for the United States:

  ```bash
  earthlens download goes -d abi-l2-cmip -v C13 --start "2026-12-28 12:00" --end "2026-12-28 12:04"
  ```

  - **Always name the channel with `-v`.** Without it, you get all 16. The dry run shows it as `products`.
  - A full day of one channel is 288 images. `--option domain=F` gives the whole disk.
- **`eumetsat`** gives whole files, not cut: about 180 MB per image for `msg-hrseviri` and 1 GB for `mtg-fci-l1c`. Give
  hours, not only days. The user has to accept the licence of each dataset in the EUMETSAT portal.
- **`himawari-ahi-fldk`** goes in `--variable`. Choose the channel with `--option "bands=['B13']"`.
- `inspect_file.py` cannot read the whole images. Tell the user before the download that `msg-hrseviri`, `mtg-fci-l1c`
  and `himawari-ahi-fldk` need a special program, such as the Python package `satpy`. EUMETSAT can cut and convert its
  files first, but only from Python: see the
  [Data Tailor page](https://serapeum-org.github.io/earthlens/latest/reference/eumetsat/data-tailor/).
