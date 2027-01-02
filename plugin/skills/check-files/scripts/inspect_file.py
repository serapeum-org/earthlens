"""Report what is in a location file or a downloaded file, as one JSON object per line.

Run it with the Python that has earthlens installed:

    python inspect_file.py basin.geojson
    python inspect_file.py data/*.tif

A vector file reports its CRS, geometry types and lon/lat box. A raster or NetCDF file
reports its CRS, box, shape and dates, and for each variable how many cells hold data.
A CSV file reports its columns and number of rows. `warnings` says what looks wrong.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

import pandas as pd
from pyramids.dataset import Dataset
from pyramids.feature import FeatureCollection
from pyramids.netcdf import NetCDF

VECTOR_SUFFIXES = {".geojson", ".json", ".gpkg", ".shp", ".fgb"}
RASTER_SUFFIXES = {".tif", ".tiff"}
NETCDF_SUFFIXES = {".nc", ".nc4"}
TABLE_SUFFIXES = {".csv"}

#: Names the time axis goes by in the files earthlens writes.
TIME_NAMES = ("time", "valid_time")


def finite(value: Any) -> float | None:
    """Return a number as a float, or `None` when it is missing or not a number."""
    number = None if value is None else float(value)
    return number if number is not None and math.isfinite(number) else None


def describe_vector(path: Path) -> dict[str, Any]:
    """Return the CRS, geometry types and `[W, S, E, N]` lon/lat box of a vector file."""
    features = FeatureCollection.read_file(path)
    has_crs = features.crs is not None
    located = features.to_crs(4326) if has_crs else features
    return {
        "crs": str(features.crs) if has_crs else None,
        "types": sorted(set(features.geom_type.dropna())),
        "features": len(features),
        "bbox": [finite(value) for value in located.total_bounds],
    }


def describe_nodata(dataset: Any) -> float | str | None:
    """Return the value that marks missing cells, or `None` when the file has none."""
    value = next(iter(dataset.no_data_value or []), None)
    return "NaN" if value is not None and math.isnan(value) else finite(value)


def describe_values(dataset: Any) -> dict[str, Any]:
    """Return the unit of a dataset, how many cells hold data, and their smallest and largest value.

    A `nodata` of `None` with every cell filled means that the file does not mark its
    missing cells, so they are counted as data.
    """
    values = dataset.io.read_array(masked=True)
    valid = int(values.count())
    return {
        "unit": next(iter(dataset.bands.band_units or []), None) or None,
        "cells": int(values.size),
        "cells_with_data": valid,
        "nodata": describe_nodata(dataset),
        "min": finite(values.min()) if valid else None,
        "max": finite(values.max()) if valid else None,
    }


def describe_grid(dataset: Any) -> dict[str, Any]:
    """Return the CRS, box and `[bands, rows, columns]` shape of a raster."""
    return {
        "crs": f"EPSG:{dataset.epsg}",
        "bbox": [float(value) for value in dataset.total_bounds],
        "shape": [int(size) for size in dataset.shape],
    }


def describe_raster(path: Path) -> dict[str, Any]:
    """Return the grid and the values of a GeoTIFF."""
    dataset = Dataset.read_file(path)
    return {**describe_grid(dataset), **describe_values(dataset)}


def describe_netcdf(path: Path) -> dict[str, Any]:
    """Return the dates of a NetCDF file, and the grid and values of each variable."""
    container = NetCDF.read_file(path)
    times: list[str] = []
    for name in TIME_NAMES:
        times = times or container.get_time_variable(name, "%Y-%m-%d %H:%M") or []
    variables = {}
    for name in container.variable_names:
        variable = container.get_variable(name)
        variables[name] = {**describe_grid(variable), **describe_values(variable)}
    return {
        "steps": len(times),
        "first": min(times, default=None),
        "last": max(times, default=None),
        "variables": variables,
    }


def describe_table(path: Path) -> dict[str, Any]:
    """Return the column names and the number of rows of a CSV file."""
    table = pd.read_csv(path)
    return {"columns": [str(name) for name in table.columns], "rows": len(table)}


def find_warnings(details: dict[str, Any]) -> list[str]:
    """Return what the user has to know about a file before they use it."""
    warnings = []
    if "types" in details and details["crs"] is None:
        warnings.append(
            "The file names no CRS, so its coordinates could be in any system."
        )
    if details.get("features", 1) == 0 or details.get("rows", 1) == 0:
        warnings.append("The file is empty: it has no rows or features.")
    for name, grid in details.get("variables", {"": details}).items():
        label = f"`{name}`" if name else "The file"
        if grid.get("cells_with_data", 1) == 0:
            warnings.append(
                f"{label} has no data at all: every cell is marked as missing."
            )
        elif "cells" in grid and grid["nodata"] is None:
            warnings.append(
                f"{label} does not mark missing cells, so they are counted as data. In files "
                "of Earth Engine, missing cells are then 0."
            )
        if "cells" in grid and grid["min"] is not None and grid["min"] == grid["max"]:
            warnings.append(
                f"{label} has the same value, {grid['min']}, in every cell."
            )
    return warnings


def describe(path: Path) -> dict[str, Any]:
    """Describe one file by its suffix.

    Raises:
        FileNotFoundError: If the file does not exist.
        ValueError: If the suffix is not a vector, GeoTIFF, NetCDF or CSV one.
    """
    if not path.exists():
        raise FileNotFoundError(f"file not found: {path}")
    suffix = path.suffix.lower()
    if suffix in VECTOR_SUFFIXES:
        details = describe_vector(path)
    elif suffix in RASTER_SUFFIXES:
        details = describe_raster(path)
    elif suffix in NETCDF_SUFFIXES:
        details = describe_netcdf(path)
    elif suffix in TABLE_SUFFIXES:
        details = describe_table(path)
    else:
        raise ValueError(f"cannot describe a {suffix or 'suffix-less'} file: {path}")
    return {"file": str(path), **details, "warnings": find_warnings(details)}


def main(arguments: list[str]) -> int:
    """Describe each file; print failures to stderr and return 1 if there were any."""
    failed = not arguments
    if failed:
        print("usage: python inspect_file.py FILE [FILE ...]", file=sys.stderr)
    for argument in arguments:
        try:
            print(json.dumps(describe(Path(argument))))
        except Exception as exc:  # noqa: BLE001 - one unreadable file must not hide the rest
            failed = True
            print(f"{argument}: {exc}", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
