# Troubleshooting

Find the message, then do what its row says. Tell the user what happened in plain words. Do not switch to another
dataset or provider without asking.

## Install

| Message | Meaning | What to do |
|---|---|---|
| `No module named earthlens`, or the command is not found | Not installed in this environment | Install it in the project's environment, never system-wide |
| `No such command 'download'` | earthlens is too old | Upgrade: `pip install --upgrade earthlens` |
| `backend '...' is unavailable`, or `needs an SDK that is not installed` | The provider's extra is missing | Install the extra named in the message, e.g. `pip install "earthlens[ecmwf]"` |
| `warning: skipped provider '...'` | The search left this source out, because its extra is missing | Install the extra and search again. Do not say that the dataset does not exist |
| `require the pyramids-lazy backend` from `gee` | Its default engine needs a package that the extra does not install | Add `--option engine=pixels` |
| `UnicodeEncodeError` from `earthlens datasets`, on Windows | The table has characters that the terminal cannot show | Add `--json` |
| `cannot import name 'EarthLens' from 'earthlens'` | Wrong import | Use `from earthlens.core import EarthLens` |

`earthlens providers list --json` gives the extra for each provider. An empty value means none is needed.

## Login and licence

| Message | Meaning | What to do |
|---|---|---|
| `AuthenticationError` | The login is missing, wrong or expired | See [credentials.md](credentials.md) |
| `cdsapi could not authenticate` | `.cdsapirc` is missing or wrong | Send the user to the CDS setup page |
| `PermissionError` from `ecmwf` | The dataset's licence is not accepted | Give the user the link in the message. Only they can accept it |
| `is not registered to use Earth Engine` | The Google Cloud project is not registered | Send the user to the Earth Engine guide |
| HTTP 403 from `eumetsat` | The product's licence is not accepted | The user accepts it in the EUMETSAT portal |

## Area and dates

| Message | Meaning | What to do |
|---|---|---|
| `aoi file not found` | Wrong path | Check the path with the user |
| `temporal_resolution should be either 'daily' or 'monthly'` | `ecmwf` has no hourly option | See the ERA5 section of [choosing-a-dataset.md](choosing-a-dataset.md) |
| `requires buffer=` | A single point has no area | Ask how large an area they need, or state the size you chose, then pass `--buffer` in degrees |
| `denotes an antimeridian crossing` | The area crosses 180° longitude | Split it into two requests, as the message explains |
| `PolygonAoiWarning` | This provider cut the data to the polygon's bounding box | Tell the user that cells outside their polygon are included |

These cut to the exact polygon: `bathymetry`, `chc`, `ecmwf`, `fabdem`, `gee`, `ghsl`, `jrc`, `nwp`, `s3`, `soilgrids`,
`stac` and `worldpop`. The exception is the `jrc` coastal sea-level table, which is always global.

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

`could not delete intermediate ...` from `chc`, mostly on Windows: the download worked, but a 57 MB global file per time
step is left in the output folder. When the download has finished, delete the files that these messages name, and only
those.

On Windows, `ERROR 1: Can't load requested DLL: ...ogr_Parquet.dll` can appear before the output. If the command also
printed its result, ignore it.
