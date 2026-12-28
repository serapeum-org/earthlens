"""Put DWD ICON fields on a regular lat/lon raster.

DWD publishes every ICON model on its native icosahedral grid: a flat list of
triangular cells with no rows or columns, which GDAL cannot open as a raster.
The cell centres come as two more GRIB2 fields (`CLAT` / `CLON`) in the same
order as the values, so each output pixel can take the value of the cell
nearest to it.

"Nearest" is measured on the sphere rather than in degrees. A degree of
longitude shrinks with latitude, so a search in degrees picks the wrong cell
for a good share of European pixels, and it breaks at the dateline.

This search belongs in pyramids, whose `Dataset.from_point_arrays` only measures
in degrees. Replace it once serapeum-org/pyramids-core#2067 is released.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np

from earthlens.nwp._eccodes import ensure_eccodes

if TYPE_CHECKING:
    from pyramids.dataset import Dataset

#: Marks missing cells while a message is decoded. ecCodes' own placeholder is
#: 9999, which is a legal value for several fields.
_MISSING = 1e20

_KELVIN_OFFSET = 273.15

#: How far a pixel may be from its nearest cell, in units of the distance
#: between neighbouring cells. The corner of an ideal triangle is exactly one
#: spacing from its centre; the margin covers ICON's slightly uneven triangles.
_REACH = 1.5

#: Cells sampled to measure the spacing of the grid.
_SPACING_SAMPLE = 1000


class GribField(NamedTuple):
    """One decoded GRIB2 message.

    Attributes:
        values: One value per grid cell, with missing cells as NaN.
        grid_id: The `uuidOfHGrid` naming the horizontal grid.
    """

    values: np.ndarray
    grid_id: str


def read_fields(path: Path | str) -> list[GribField]:
    """Decode every message of a GRIB2 file on an unstructured grid.

    Temperatures are converted from kelvin to degrees Celsius. GDAL does the
    same for the models it can open, so an ICON raster is in the same units as
    a GFS or IFS one.

    Args:
        path: The GRIB2 file.

    Returns:
        list[GribField]: One field per message, in file order.
    """
    ensure_eccodes()
    import eccodes

    fields: list[GribField] = []
    with open(path, "rb") as handle:
        while (message := eccodes.codes_grib_new_from_file(handle)) is not None:
            try:
                fields.append(_decode(eccodes, message))
            finally:
                eccodes.codes_release(message)
    return fields


def _decode(eccodes: Any, message: Any) -> GribField:
    """Read the values and grid id of one open ecCodes message.

    Args:
        eccodes: The imported `eccodes` module.
        message: The ecCodes handle.

    Returns:
        GribField: The decoded field.
    """
    eccodes.codes_set(message, "missingValue", _MISSING)
    values = np.asarray(eccodes.codes_get_values(message), dtype="float64")
    values[values == _MISSING] = np.nan
    if eccodes.codes_get(message, "units") == "K":
        values -= _KELVIN_OFFSET
    return GribField(values, str(eccodes.codes_get(message, "uuidOfHGrid")))


def _unit_vectors(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """Return the `(n, 3)` points on the unit sphere for lat/lon in degrees."""
    phi, theta = np.radians(lat), np.radians(lon)
    return np.column_stack(
        [np.cos(phi) * np.cos(theta), np.cos(phi) * np.sin(theta), np.sin(phi)]
    )


def _pixel_centres(start: float, stop: float, cell_size: float) -> np.ndarray:
    """Return the pixel centres covering `start` to `stop`, at least one.

    Args:
        start: The first edge, in degrees.
        stop: The last edge, in degrees and above `start`.
        cell_size: The pixel size in degrees.

    Returns:
        numpy.ndarray: Ascending centres. The last pixel may reach past `stop`
            when the span is not a whole number of pixels.
    """
    # The tolerance keeps 3 / 0.1 = 30.000000000000004 from adding a pixel.
    count = max(1, int(np.ceil((stop - start) / cell_size - 1e-6)))
    return start + (np.arange(count) + 0.5) * cell_size


def _within(centres: np.ndarray, low: float, high: float) -> tuple[int, np.ndarray]:
    """Keep the pixel centres between two bounds.

    Args:
        centres: Evenly spaced centres, ascending or descending.
        low: The lower bound.
        high: The upper bound.

    Returns:
        tuple[int, numpy.ndarray]: How many centres were cut from the start,
            and the centres kept, which may be none.
    """
    keep = np.flatnonzero((centres >= low) & (centres <= high))
    first = int(keep[0]) if keep.size else 0
    return first, centres[keep]


class IcosahedralRegridder:
    """Nearest-cell lookup from one ICON grid to one lat/lon raster.

    Finding the nearest cells is the slow part and depends only on the grid and
    the bbox, so it is done once here and reused for every step and variable.

    The raster is the part of the bbox the model can cover, on the pixel grid
    that starts at the bbox's north-west corner.

    Attributes:
        shape: The `(rows, columns)` of the output raster.

    Examples:
        - Put four cells on a 2 x 2 raster:
            ```python
            >>> import numpy as np
            >>> from earthlens.nwp._icosahedral import GribField, IcosahedralRegridder
            >>> lat = np.array([1.4, 1.6, 0.4, 0.6])
            >>> lon = np.array([0.6, 1.5, 0.5, 1.4])
            >>> grid = IcosahedralRegridder(
            ...     lat, lon, "grid", bbox=(0, 0, 2, 2), cell_size=1.0
            ... )
            >>> grid.shape
            (2, 2)
            >>> field = GribField(np.array([1.0, 2.0, 3.0, 4.0]), "grid")
            >>> grid.to_dataset([field], ["rain"]).io.read_array().tolist()
            [[1.0, 2.0], [3.0, 4.0]]

            ```
        - A bbox the cells do not reach is an error:
            ```python
            >>> import numpy as np
            >>> from earthlens.nwp._icosahedral import IcosahedralRegridder
            >>> cells = np.array([0.0, 1.0, 2.0])
            >>> try:
            ...     IcosahedralRegridder(
            ...         cells, cells, "grid", bbox=(50, 50, 51, 51), cell_size=1.0
            ...     )
            ... except ValueError as exc:
            ...     print("outside the model's domain" in str(exc))
            True

            ```
    """

    def __init__(
        self,
        lat: np.ndarray,
        lon: np.ndarray,
        grid_id: str,
        *,
        bbox: tuple[float, float, float, float],
        cell_size: float,
    ) -> None:
        """Find the source cell of every output pixel.

        Args:
            lat: Latitude of each cell centre, in degrees.
            lon: Longitude of each cell centre, in degrees.
            grid_id: The `uuidOfHGrid` the centres belong to.
            bbox: The output extent `(west, south, east, north)` in degrees.
            cell_size: The output pixel size in degrees.

        Raises:
            ValueError: When no pixel of `bbox` is covered by the grid.
        """
        from scipy.spatial import cKDTree

        west, south, east, north = bbox
        self._cells = lat.size
        self._grid_id = grid_id
        cells = _unit_vectors(lat, lon)
        tree = cKDTree(cells, balanced_tree=False, compact_nodes=False)
        sample = cells[:: max(1, self._cells // _SPACING_SAMPLE)]
        reach = _REACH * float(np.median(tree.query(sample, k=2)[0][:, 1]))

        # Without this cut, a global bbox on a regional model asks for up to
        # 162 million pixels, nearly all of them outside the domain.
        margin = np.degrees(reach)
        lon_margin = margin / max(np.cos(np.radians(np.abs(lat).max())), 1e-6)
        columns = _pixel_centres(west, east, cell_size)
        rows = north - (_pixel_centres(south, north, cell_size) - south)
        first_column, columns = _within(
            columns, lon.min() - lon_margin, lon.max() + lon_margin
        )
        first_row, rows = _within(rows, lat.min() - margin, lat.max() + margin)
        self.shape = (rows.size, columns.size)
        self._geotransform = (
            west + first_column * cell_size,
            cell_size,
            0.0,
            north - first_row * cell_size,
            0.0,
            -cell_size,
        )

        pixel_lon, pixel_lat = np.meshgrid(columns, rows)
        distance, source = tree.query(
            _unit_vectors(pixel_lat.ravel(), pixel_lon.ravel()),
            distance_upper_bound=reach,
            workers=-1,
        )
        # A pixel with no cell within reach comes back at an infinite distance
        # with an index past the last cell.
        self._uncovered = np.isinf(distance)
        self._source = np.where(self._uncovered, 0, source)
        if self._uncovered.all():
            raise ValueError(
                f"the bounding box {bbox} is outside the model's domain, which "
                f"covers latitudes {lat.min():.1f} to {lat.max():.1f} and "
                f"longitudes {lon.min():.1f} to {lon.max():.1f}."
            )

    def to_dataset(self, fields: list[GribField], names: list[str]) -> Dataset:
        """Write the fields as the bands of one EPSG:4326 raster.

        Args:
            fields: The decoded fields, one per band.
            names: The band names, in the same order.

        Returns:
            pyramids.dataset.Dataset: An in-memory raster whose nodata value is
                NaN. Pixels outside the model's domain, and pixels whose
                nearest cell is missing, are nodata.

        Raises:
            ValueError: When a field is not on the grid of the cell centres, or
                the number of names does not match.
        """
        from pyramids.dataset import Dataset, GeoReference

        if len(fields) != len(names):
            raise ValueError(
                f"the GRIB2 holds {len(fields)} field(s) for the {len(names)} "
                f"requested band(s) {names}."
            )
        bands = np.empty((len(fields), self._source.size))
        for band, field in zip(bands, fields, strict=True):
            if field.values.size != self._cells or field.grid_id != self._grid_id:
                raise ValueError(
                    f"the field has {field.values.size} cells on grid "
                    f"{field.grid_id}, a different grid from the cell centres "
                    f"({self._cells} cells on {self._grid_id})."
                )
            band[:] = field.values[self._source]
        bands[:, self._uncovered] = np.nan
        raster = Dataset.from_array(
            arr=bands.reshape(len(fields), *self.shape),
            geo_ref=GeoReference(geo=self._geotransform, epsg=4326),
            no_data_value=np.nan,
        )
        raster.band_names = names
        return raster
