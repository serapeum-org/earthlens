"""ECMWF / CADS backend (CDS + ADS + EWDS + ECDS + XDS).

Reaches all five CADS instances through one
`cdsapi` client and one Personal Access Token, routing each
dataset to its store via the catalog `endpoint`: the Climate Data
Store (C3S — ERA5, CARRA / CERRA, seasonal, CMIP5 / CORDEX, satellite
CDRs), the Atmosphere Data Store (CAMS — air quality, greenhouse
gases, composition), and the Early Warning Data Store (CEMS — GloFAS /
EFAS river discharge, fire danger). Downloads the store's NetCDF
(GRIB and zip-of-NetCDF are handled) and can aggregate it per window;
any dataset is also reachable by a raw request through the passthrough.

Public surface (re-exported from this package):

* `ECMWF` — the backend itself; instantiate with a date range,
  a bbox, and a list of variable short codes, then call
  `ECMWF.download` to fetch every variable.
* `Catalog` — pydantic-backed loader for the bundled multi-store
  catalog (the `catalog/` directory). Variables are addressed by the
  `(dataset, variable)` pair via `Catalog.get_variable`;
  `Catalog.available_datasets` is the per-store availability
  index and `Catalog.store_for` resolves a dataset's store.
* `Dataset` — one CDS dataset's section inside the catalog
  (monthly variant + variables map).
* `Variable` — one variable's metadata (CDS request name,
  NetCDF short name, raw ERA5 unit, pressure-level info).
* `AuthenticationError` — raised when cdsapi cannot
  authenticate against CDS.
* `ERA5_GRID_DEGREES` — ERA5 native grid spacing (0.125°),
  used by `ECMWF._create_grid` to snap user bboxes.
* `CATALOG_PATH` — absolute path to the bundled YAML catalog;
  monkey-patchable to redirect the loader.

The catalog YAML ships with this package as data, loaded by
`Catalog` from `Path(__file__).parent`.

Examples:
    - List datasets and look up a variable by `(dataset, code)`:

        ```python
        >>> from earthlens.ecmwf import Catalog
        >>> cat = Catalog()
        >>> "reanalysis-era5-single-levels" in cat.datasets
        True
        >>> cat.get_variable(
        ...     "reanalysis-era5-single-levels", "2m-temperature"
        ... ).nc_variable
        't2m'

        ```
"""

from __future__ import annotations

from earthlens.ecmwf._helpers import CadsBlockedError, CadsUnavailableError
from earthlens.ecmwf.backend import (
    ECMWF,
    ERA5_GRID_DEGREES,
    AuthenticationError,
)
from earthlens.ecmwf.catalog import CATALOG_PATH, Catalog, Dataset, Variable

__all__ = [
    "ECMWF",
    "Catalog",
    "Dataset",
    "Variable",
    "AuthenticationError",
    "CadsBlockedError",
    "CadsUnavailableError",
    "ERA5_GRID_DEGREES",
    "CATALOG_PATH",
]
