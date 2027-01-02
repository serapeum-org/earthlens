# Temperature

| Source and dataset | Variable | Grid | Time step | Period | Login |
|---|---|---|---|---|---|
| `ecmwf` `reanalysis-era5-land` | `2m-temperature` | 0.1° | 4 times a day | from 1950 | CDS |
| `ecmwf` `derived-era5-land-daily-statistics` | `2m-temperature-daily` | 0.1° | daily mean | from 1950 | CDS |
| `ecmwf` `reanalysis-era5-single-levels` | `2m-temperature` | 0.25° | 4 times a day | from 1940 | CDS |
| `chc` `chirtsdaily-tmax` | `tmax` | 0.05° | daily maximum | 1983 to 2016 | no |
| `mswep` `mswx` | `Temp` | 0.1° | 3-hourly, daily or monthly | from 1979 | GloH2O |

- ERA5 temperatures are in kelvin. Tell the user, or convert if they ask.
- For a daily mean, use the daily statistics. Four readings a day give a rough mean, and can miss the daily maximum and
  minimum.
- `derived-era5-land-daily-statistics` has no rainfall. Do not offer it for that.
- `mswx` also has wind, humidity, pressure and radiation. Licence and files are as for `mswep` under
  [Rainfall](rainfall.md), but it needs its own approval.
