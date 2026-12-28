# NWP forecasts — introduction

<img src="../../_images/logos/nwp.png" alt="Herbie (NWP archive access) logo" height="60">

The `earthlens.nwp` backend fetches **open numerical-weather-prediction
(NWP) forecasts** from the public clouds and turns them into
bbox-cropped Cloud-Optimized GeoTIFFs. It is one subpackage with sibling
"centre" modules over the open forecast buckets:

| Centre | Models | Protocol | Cost |
|--------|--------|----------|------|
| **NOAA NODD** | GFS, GEFS, HRRR, RAP, NAM, NBM, RRFS, RTMA, URMA, HiResW, HREF | [Herbie](https://herbie.readthedocs.io) `.idx` byte-range subset (S3 / GCS / Azure, unsigned) | free |
| **ECMWF Open Data** | IFS HRES, ENS, AIFS | `ecmwf-opendata` (`s3://ecmwf-forecasts`, CC-BY-4.0) | free |
| **DWD Open Data** | ICON-global, ICON-EU, ICON-D2 and their ensembles | plain HTTPS, per-variable `.grib2` | free |
| **ECCC MSC** | GDPS, RDPS, HRDPS | Herbie (MSC datamart) | free |
| **Météo-France** | ARPEGE (world), AROME (France) | WCS API (`portail-api.meteofrance.fr`, API key) | free w/ key |

**32 models** (incl. ICON-EPS / ENS ensembles), each exposing up to 12 surface fields — 2 m temperature /
dewpoint / relative humidity, 10 m wind (u/v) + gust, precipitation, MSL +
surface pressure, total cloud cover, CAPE, and downward shortwave radiation. The 5 MVP models (GFS / GEFS / HRRR /
IFS-HRES / ICON-global) are live-validated end to end; the rest are
metadata-curated (vet with `tools/nwp/probe_nwp_model.py`) — see
[Catalog & install](catalog.md). Météo-France needs an API key
(`METEO_FRANCE_API_KEY`); **NWM / MRMS / CFS / HAFS** are follow-ons.

## A forecast time axis, not an observation one

Every other earthlens backend is indexed by a single **valid time**
(when an observation was taken). NWP is different: each datum is indexed
by a pair —

```
(cycle_datetime_utc, forecast_step_hours)
```

— "the 2024-06-01 **00Z run**, **+24 h** lead time". A model runs a
fixed set of cycles per day (`cycles_utc`, e.g. `[0, 6, 12, 18]`) out to
a maximum lead time (`horizon_h`). So a request selects:

* a **cycle date range** via `start` / `end` (which cycles to run), and
* a set of **forecast steps** via `steps=` / `horizon=` (which lead
  times within each cycle).

The backend expands `(model) × (cycles in range) × (requested steps)`
into one output COG per `(cycle, step)`. The valid time of any output is
simply `cycle + step`.

## Adopt Herbie, don't reimplement GRIB indexing

GRIB2 files are large, but each message is byte-addressable through a
sidecar `.idx`. [Herbie](https://herbie.readthedocs.io) already owns
~22 per-model templates that translate a variable selector into the
exact byte ranges to fetch, cutting **>99 %** of the download volume for
the NOAA and ECMWF models. earthlens contributes only a **thin adapter**:
it walks the cycle grid, maps each catalog variable to Herbie's `search`
regex, and fans the per-`(cycle, step)` downloads out. For centres
Herbie does not cover (DWD ICON), a small **direct module** downloads
the per-variable GRIB2 files itself.

GRIB **reading** is owned by [pyramids](https://github.com/serapeum-org/pyramids):
`pyramids.grib.open_grib` (the GRIB driver bundled in its wheel) reads the
downloaded subset, the result is cropped to the request bbox, and
written as a COG — exactly like the other raster backends. ICON files are the
exception: they are on a triangular grid GDAL cannot open, so earthlens regrids
them ([details](usage.md#icon-grid)).

See [Usage](usage.md) for the request shape and [Catalog &
install](catalog.md) for the model list and the `[nwp]` extra.
