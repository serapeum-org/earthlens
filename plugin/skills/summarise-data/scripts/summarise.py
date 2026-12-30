"""Summarise files with many time steps into one GeoTIFF per day, month, season or year.

Run it with the Python that has earthlens installed, on one NetCDF file or on GeoTIFFs with
the date in their names:

    python summarise.py --every month --how sum --out monthly data/chirps/*.tif
    python summarise.py --every day --how mean --out daily era5.nc

It prints one JSON object per period: the file, the first day of the period, how many time
steps it has, and whether they cover the whole period. A sum is left empty in the cells where
a time step is missing. The other summaries use the steps that are there.
"""

from __future__ import annotations

import argparse
import glob
import json
import re
import sys
import warnings
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np
import pandas as pd
from pyramids.dataset import Dataset, GeoReference
from pyramids.netcdf import NetCDF

from earthlens.aggregate import reduce_time_axis, window_groups

#: The pandas name of each period. Seasons are December to February, and so on.
PERIODS = {"day": "1D", "month": "1MS", "season": "QS-DEC", "year": "YS"}
NETCDF_SUFFIXES = {".nc", ".nc4"}

#: Names the time axis goes by in the files earthlens writes.
TIME_NAMES = ("time", "valid_time")

#: A year and a month, then maybe a day, an hour and minutes, as in 2022.06, 20220601 or
#: 2022.06.01.18.
DATE_IN_NAME = re.compile(
    r"(?<!\d)((?:19|20)\d\d)[._-]?(0[1-9]|1[0-2])"
    r"(?:[._-]?(0[1-9]|[12]\d|3[01])(?:[.T-]?([01]\d|2[0-3])(?:([0-5]\d)(?:[0-5]\d)?)?)?)?(?!\d)"
)
#: What GDAL calls the bands of a raster that was saved as NetCDF.
BAND_NAME = re.compile(r"Band\d+")
NODATA = -9999.0


class Series(NamedTuple):
    """The time steps to summarise, which are read only when they are needed."""

    times: pd.DatetimeIndex
    #: The dataset and the band of each step, or no band if the dataset is one step.
    layers: list[tuple[Any, int | None]]
    name: str


def filled(dataset: Any, band: int | None) -> np.ndarray:
    """Return the cells of a dataset or one band of it, with NaN where data is missing."""
    cells = dataset.io.read_array(band=band, masked=True)
    return cells.astype("float64").filled(np.nan)


def grid(dataset: Any) -> tuple[Any, ...]:
    """Return what two datasets must share before their cells can be combined."""
    transform = tuple(round(value, 9) for value in dataset.geotransform)
    return dataset.epsg, dataset.rows, dataset.columns, dataset.band_count, transform


def find_date(name: str) -> re.Match[str] | None:
    """Return where the date is in a file name, or `None`.

    It is the first date with a day. A month alone counts only if there is none, because
    the name of a dataset can have a month too.
    """
    matches = DATE_IN_NAME.finditer(name)
    return max(matches, key=lambda match: match[3] is not None, default=None)


def date_in(name: str) -> pd.Timestamp | None:
    """Return the date in a file name, to the minute if it is given, or `None`.

    A month stands for its first day.

    Raises:
        ValueError: If the month does not have that day, as in 20220231.
    """
    match = find_date(name)
    date = None
    if match:
        year, month, day, hour, minute = match.groups()
        clock = f"{hour or '00'}:{minute or '00'}"
        date = pd.Timestamp(f"{year}-{month}-{day or '01'} {clock}")
    return date


def read_rasters(paths: list[Path]) -> Series:
    """Return dated GeoTIFFs as a series, in the order of their dates.

    Raises:
        ValueError: If a name has no valid date, two files have the same date and time, or
            the files are not on the same grid.
    """
    dated = {}
    for path in paths:
        date = date_in(path.stem)
        if date is None:
            raise ValueError(f"no date in the name of {path}")
        dated[path] = date
    ordered = sorted(dated, key=lambda path: dated[path])
    times = pd.DatetimeIndex([dated[path] for path in ordered])
    if times.has_duplicates:
        day = f"{times[times.duplicated()][0]:%Y-%m-%d}"
        raise ValueError(f"two files for {day}: give the files of one variable only")
    datasets = [Dataset.read_file(path) for path in ordered]
    if len({grid(dataset) for dataset in datasets}) > 1:
        raise ValueError("the files are not on the same grid")
    match = find_date(ordered[0].stem)
    name = ordered[0].stem[: match.start() if match else None].strip("._-") or "summary"
    return Series(times, [(dataset, None) for dataset in datasets], name)


def read_netcdf(
    path: Path, variable: str | None, start: str | None, step: str | None
) -> Series:
    """Return a variable of a NetCDF file as a series.

    If each time step is a variable of its own, called Band1, Band2 and so on, the series
    has all of them, and `variable` is not used.

    Raises:
        ValueError: If the variable or the dates cannot be found, or the variable has
            another dimension besides time, such as depth.
    """
    container = NetCDF.read_file(path)
    names = list(container.variable_names)
    if names and all(BAND_NAME.fullmatch(name) for name in names):
        # Each time step is a variable of its own, as in the files of `cmip6`.
        name = path.stem
        bands = sorted(names, key=lambda band: int(band.removeprefix("Band")))
        layers = [(container.get_variable(band), None) for band in bands]
    else:
        name = variable or (names[0] if len(names) == 1 else None)
        if name not in names:
            raise ValueError(f"choose --variable from: {', '.join(names)}")
        dataset = container.get_variable(name)
        layers = [(dataset, band) for band in range(dataset.band_count)]
    if start and step:
        # Steps of a month start on its first day, also when `start` is in the middle.
        first = pd.tseries.frequencies.to_offset(step).rollback(pd.Timestamp(start))
        times = pd.date_range(first, periods=len(layers), freq=step)
    else:
        texts: list[str] = []
        for axis in TIME_NAMES:
            texts = (
                texts or container.get_time_variable(axis, "%Y-%m-%d %H:%M:%S") or []
            )
        times = pd.DatetimeIndex(texts)
    if times.empty:
        raise ValueError("the file has no readable dates: give --start and --step")
    if len(times) != len(layers):
        raise ValueError(
            f"{name} has {len(layers)} layers for {len(times)} dates, "
            "so it has another dimension, such as depth"
        )
    return Series(times, layers, name)


def covers(times: pd.DatetimeIndex, label: pd.Timestamp, every: str) -> bool:
    """Return whether the steps of a period cover all of it, without a gap.

    Steps that follow the calendar are not equally long: the third ten days of a month have 8
    to 11 days. So the steps are not counted. The first one has to be near the start of the
    period, and no distance up to its end may be much longer than usual. A single step
    proves nothing, because its length is not known.
    """
    end = label + pd.tseries.frequencies.to_offset(PERIODS[every])
    steps = times[(times >= label) & (times < end)]
    usual = pd.Series(times).diff().median()
    known = pd.notna(usual) and len(steps) > 1
    distances = pd.Series([*steps, end]).diff().dropna()
    return bool(
        known and steps[0] - label < 0.75 * usual and distances.max() < 1.5 * usual
    )


def summarise(arguments: argparse.Namespace) -> list[dict[str, Any]]:
    """Write one GeoTIFF per period and return what is in each.

    Raises:
        ValueError: If a pattern matches no file, or the files cannot be read as one
            series of time steps.
    """
    paths: list[Path] = []
    for text in arguments.files:
        found = [text] if Path(text).exists() else glob.glob(text)
        if not found:
            raise ValueError(f"no file matches {text}")
        paths += [Path(name) for name in found]
    netcdf = any(path.suffix.lower() in NETCDF_SUFFIXES for path in paths)
    if netcdf and len(paths) > 1:
        raise ValueError("give one NetCDF file at a time")
    if netcdf:
        series = read_netcdf(
            paths[0], arguments.variable, arguments.start, arguments.step
        )
    else:
        series = read_rasters(paths)
    sample = series.layers[0][0]
    arguments.out.mkdir(parents=True, exist_ok=True)
    rows = []
    for label, chosen in window_groups(series.times, PERIODS[arguments.every]):
        cells = np.stack([filled(*series.layers[i]) for i in np.flatnonzero(chosen)])
        steps = len(cells)
        needed = steps if arguments.how == "sum" else None
        values = reduce_time_axis(cells, arguments.how, True, needed)
        name = f"{series.name}_{arguments.how}_{arguments.every}_{label:%Y%m%d}.tif"
        target = arguments.out / name
        Dataset.from_array(
            np.where(np.isnan(values), NODATA, values).astype("float32"),
            no_data_value=NODATA,
            geo_ref=GeoReference(
                geo=sample.geotransform, epsg=sample.epsg or sample.crs
            ),
        ).io.to_file(str(target))
        rows.append(
            {
                "file": str(target),
                "period": f"{label:%Y-%m-%d}",
                "steps": steps,
                "complete": covers(series.times, label, arguments.every),
            }
        )
    return rows


def main(arguments: list[str]) -> int:
    """Summarise the files; print a failure to stderr and return 1 if there was one."""
    parser = argparse.ArgumentParser(
        description="Summarise files with many time steps."
    )
    parser.add_argument("files", nargs="+", help="one NetCDF file, or dated GeoTIFFs")
    parser.add_argument("--every", required=True, choices=PERIODS)
    parser.add_argument("--how", required=True, choices=["sum", "mean", "min", "max"])
    parser.add_argument(
        "--out", required=True, type=Path, help="folder for the results"
    )
    parser.add_argument(
        "--variable", help="needed when a NetCDF file has more than one"
    )
    parser.add_argument("--start", help="first date, for a NetCDF file without dates")
    parser.add_argument("--step", help="time between two steps, such as 6h or 1D")
    failed = False
    try:
        with warnings.catch_warnings():
            # Cells without any data, such as the sea, are expected.
            warnings.simplefilter("ignore", RuntimeWarning)
            rows = summarise(parser.parse_args(arguments))
        for row in rows:
            print(json.dumps(row))
    except (ValueError, RuntimeError, OSError) as exc:
        failed = True
        print(f"cannot summarise: {exc}", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
