# Troubleshooting

Find the message, then do what its row says. Tell the user what happened in plain words. Do not switch to another
dataset or provider without asking.

**Installing, or a missing extra:** use the `install-earthlens` skill. Its messages are `No module named earthlens`,
`No such command 'download'`, `skipped provider`, `cannot read the '...' catalog`, `is unavailable` and `needs an SDK
that is not installed`.

**A login or a licence:** use the `set-up-login` skill. Its messages are `AuthenticationError`, `could not
authenticate`, `PermissionError`, `is not registered` and HTTP 403.

## Area and dates

| Message | Meaning | What to do |
|---|---|---|
| `aoi file not found` | Wrong path | Check the path with the user |
| `temporal_resolution should be either 'daily' or 'monthly'` | `ecmwf` has no hourly option | See [ERA5 time steps](../../find-dataset/references/atmosphere.md#era5-time-steps) |
| `Earth Engine requests cover whole days` | `gee` does not take a time of day | Remove the time from the dates |
| `requires buffer=` | A single point has no area | Ask how large an area they need, or state the size you chose, then pass `--buffer` in degrees |
| `denotes an antimeridian crossing` | The area crosses 180° longitude | Split it into two requests, as the message explains |
| `PolygonAoiWarning` | This provider cut the data to the polygon's bounding box | Tell the user that cells outside their polygon are included |

These cut to the exact polygon: `bathymetry`, `chc`, `ecmwf`, `fabdem`, `gee`, `ghsl`, `jrc`, `nwp`, `s3`, `soilgrids`,
`stac` and `worldpop`. The exception is the `jrc` coastal sea-level table, which is always global. They keep every cell
that the polygon touches, so the cells at the edge reach a little beyond it. Only `gee` cuts on its own servers.

## No data, or not what was expected

- Compare the request with the dataset's dates and latitude limits. `earthlens datasets show` has them for `chc` and
  `gee`. For other sources, look at the provider's page.
- Very recent dates may not be published yet.
- If the values look wrong, check the units and the nodata value before you suspect the download.
- An empty result is a finding. Report it. Do not widen the area or the dates without asking.

## Slow or failing service

| Message | Meaning | What to do |
|---|---|---|
| `ecmwf` runs for minutes with no progress | CDS puts requests in a queue | Wait. Do not cancel and send it again, because it goes to the back |
| `CadsUnavailableError` | CDS is refusing or failing requests | Report an outage or a queue limit, and try later. Do not change the request |
| HTTP 429 or 5xx | The provider is limiting or failing | earthlens already retries. If it still fails, ask for less data or try later |

Stop after two failures with the same message. Report it instead of trying variations.

## Harmless messages

On Windows, `ERROR 1: Can't load requested DLL: ...ogr_Parquet.dll` can appear before the output. If the command also
printed its result, ignore it.
