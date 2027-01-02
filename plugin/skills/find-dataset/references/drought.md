# Drought

| Source and dataset | What it is | Where | Grid | Time step | Period | Login |
|---|---|---|---|---|---|---|
| `drought` `usdm` | US Drought Monitor, as polygons | United States | none | weekly | from 2000 | no |
| `drought` `edo-cdiad` | Combined Drought Indicator, from rain, soil and plants | Europe | 0.04° | 10 days | from 2012 | no |
| `chc` `spei-fldas-03-month` | SPEI over 3 months | 50°S to 50°N | 0.05° | monthly | from 1982 | no |
| `chc` `spi-chirps3-06-pentad` | SPI over 30 days | 50°S to 50°N | 0.05° | 5 days | from 1981 | no |
| `drought` `speibase-12` | SPEI over 12 months | World | 0.5° | monthly | 1901 to 2023 | no |

- **SPI** compares the rain with what is normal for that place and season. **SPEI** also counts evaporation. Below 0 is
  drier than normal: -1 is moderate, -1.5 severe and -2 extreme.
- **`usdm`:** `DM` goes from 0 (abnormally dry) to 4 (exceptional drought). The polygons are not cut to the area: each
  week is about 5 MB for the whole country.
- **`edo-cdiad`:** 1 is watch, 2 warning and 3 alert. Cells without data are sea, but also land **without** drought.
  The newest map can be a month old.

  ```bash
  earthlens download drought -d edo-cdiad --start 2026-11-01 --end 2026-11-30 --aoi=5,45,15,50
  ```

- **Do not look for drought in the other `edo-` and `gdo-` datasets**, such as `edo-spaST`, `gdo-smian` or `gdo-twsan`.
  Their files have no negative numbers. A dry place is 0, the same as a normal one.
- **`speibase-12`** first downloads the file for the whole world, about 380 MB. The number is the length in months: 01,
  03, 06, 12, 24 or 48.
- For SPEI, use `-v spei`, for SPI `-v spi`. The newest SPEI is about three months old.
- `usdm` is in the public domain. The Copernicus maps (`edo-`) and SPEIbase are free with credit.
