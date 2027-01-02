# ERA5 time steps

ERA5 is an hourly dataset, but earthlens only downloads 00:00, 06:00, 12:00 and 18:00 UTC. Always tell the user this.

- `reanalysis-era5-single-levels` rainfall is the amount in the last hour. Four values a day miss the other 20 hours, so
  they cannot give a daily total.
- `reanalysis-era5-land` rainfall is a running total that starts again each day. The value at 00:00 is the total for the
  day before. Never add the steps together.
- **The daily and monthly ERA5 datasets hold means, also for rainfall.** Their unit is only shown as `m`, so nothing
  warns you. Multiply to get a total, and tell the user:
  - `reanalysis-era5-land-monthly-means` and `reanalysis-era5-single-levels-monthly-means` have the mean **per day**.
    Multiply each month by its number of days.
  - `derived-era5-single-levels-daily-statistics` has the mean **per hour**. Multiply by 24.
- All of this also goes for runoff, evaporation and radiation.
- To get every hour, use Python and pass the full CDS request with `request=`. See
  [passing a request](https://serapeum-org.github.io/earthlens/latest/reference/ecmwf/datastores/).
