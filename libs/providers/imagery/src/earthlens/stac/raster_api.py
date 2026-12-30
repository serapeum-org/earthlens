"""Read a STAC asset through its endpoint's raster API instead of opening the file.

Some catalogues keep their files in private storage and publish the pixels through a
titiler raster API. NASA VEDA is one: the `s3://veda-data-store` hrefs on its items deny
anonymous reads, while `https://openveda.cloud/api/raster` serves any window of the same
files as a GeoTIFF. `RasterApi.fetch` requests the windows covering an AOI and joins them
into one local GeoTIFF, which the backend then mosaics like any other tile.

Windows are requested in the file's own CRS and on its own pixel grid, so the service has
nothing to resample and the values are the stored ones.
"""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from math import ceil, floor, isqrt
from pathlib import Path
from typing import Any
from urllib.parse import quote

import numpy as np
from pyproj import CRS, Transformer

from earthlens.base.http import HttpClient, thread_local_session
from earthlens.base.raster import close_quietly

__all__ = ["MAX_WINDOW_BYTES", "AssetGrid", "RasterApi"]

#: Largest window to request, as uncompressed pixel bytes. The service answers with an
#: uncompressed GeoTIFF and has a fixed reply limit: measured on VEDA, 4.2 MB is served
#: and 9 MB is a 500 every time.
MAX_WINDOW_BYTES = 4 * 1024 * 1024

#: Windows of one file requested at the same time.
_WORKERS = 4

#: Retries for a failed request. Kept low because the service also answers 500 for a
#: request it can never serve.
_MAX_RETRIES = 3

#: First bytes of a TIFF: little-endian, big-endian, and BigTIFF.
_TIFF_MAGIC = (b"II*\x00", b"MM\x00*", b"II+\x00")

#: `(first column, first row, end column, end row)`, the ends exclusive.
Window = tuple[int, int, int, int]


@dataclass(frozen=True)
class AssetGrid:
    """The pixel grid of one raster file, as the API's `/info` route describes it.

    Attributes:
        left: X coordinate of the first column's outer edge.
        top: Y coordinate of the first row's outer edge.
        x_size: Pixel width.
        y_size: Pixel height, signed: negative when the first row is the northernmost,
            positive for a file stored bottom row first.
        width: Number of columns.
        height: Number of rows.
        crs: The file's CRS as the API spells it (an EPSG URI or WKT).
        pixel_bytes: Bytes one pixel takes across all bands.
        nodata: The no-data marker, or `None` when the file declares none.
    """

    left: float
    top: float
    x_size: float
    y_size: float
    width: int
    height: int
    crs: str
    pixel_bytes: int
    nodata: float | None

    @classmethod
    def from_info(cls, info: dict[str, Any]) -> AssetGrid:
        """Build the grid from one asset's `/info` entry.

        Args:
            info: The asset's entry. `bounds` lists the first column, last row, last
                column and first row edges, so its two y values swap places for a file
                stored bottom row first.

        Returns:
            The grid.

        Examples:
            - A file stored bottom row first has a positive pixel height:
                ```python
                >>> from earthlens.stac.raster_api import AssetGrid
                >>> grid = AssetGrid.from_info({
                ...     "bounds": [-126.0, 51.0, -104.0, 30.0], "width": 88, "height": 84,
                ...     "crs": "EPSG:4326", "dtype": "float32", "count": 1,
                ...     "nodata_type": "Nodata", "nodata_value": -9999.0,
                ... })
                >>> grid.top, grid.y_size, grid.pixel_bytes
                (30.0, 0.25, 4)

                ```
        """
        left, last_row, right, first_row = info["bounds"]
        nodata = None
        if info.get("nodata_type") == "Nodata":
            # JSON has no NaN, so a NaN marker arrives as null.
            value = info.get("nodata_value")
            nodata = float("nan") if value is None else float(value)
        return cls(
            left=left,
            top=first_row,
            x_size=(right - left) / info["width"],
            y_size=(last_row - first_row) / info["height"],
            width=info["width"],
            height=info["height"],
            crs=info["crs"],
            pixel_bytes=np.dtype(info["dtype"]).itemsize * info["count"],
            nodata=nodata,
        )

    def window(self, bbox: tuple[float, float, float, float]) -> Window | None:
        """Return the window of whole pixels covering a lon/lat box.

        Args:
            bbox: `(west, south, east, north)` in EPSG:4326.

        Returns:
            The window, one pixel wider on each side than the box needs and clipped to
            the file, or `None` when the box misses the file.
        """
        to_file = Transformer.from_crs(
            4326, CRS.from_user_input(self.crs), always_xy=True
        )
        west, south, east, north = to_file.transform_bounds(*bbox)
        cols = sorted((x - self.left) / self.x_size for x in (west, east))
        rows = sorted((y - self.top) / self.y_size for y in (south, north))
        first_col, end_col = (
            max(0, floor(cols[0]) - 1),
            min(self.width, ceil(cols[1]) + 1),
        )
        first_row, end_row = (
            max(0, floor(rows[0]) - 1),
            min(self.height, ceil(rows[1]) + 1),
        )
        misses = first_col >= end_col or first_row >= end_row
        return None if misses else (first_col, first_row, end_col, end_row)

    def split(self, window: Window) -> Iterator[Window]:
        """Yield `window` in pieces that each fit in `MAX_WINDOW_BYTES`.

        Args:
            window: The window to split.

        Yields:
            Non-overlapping windows that together cover it.
        """
        side = isqrt(MAX_WINDOW_BYTES // self.pixel_bytes)
        first_col, first_row, end_col, end_row = window
        for row in range(first_row, end_row, side):
            for col in range(first_col, end_col, side):
                yield col, row, min(col + side, end_col), min(row + side, end_row)

    def route(self, window: Window) -> str:
        """Return the API path segment asking for `window` at the file's resolution.

        Args:
            window: The window to request.

        Returns:
            `bbox/<x>,<y>,<x>,<y>/<columns>x<rows>.tif`, the y values in the file's own
            row order, which is the only order the API accepts.
        """
        first_col, first_row, end_col, end_row = window
        edges = (
            self.left + first_col * self.x_size,
            self.top + end_row * self.y_size,
            self.left + end_col * self.x_size,
            self.top + first_row * self.y_size,
        )
        box = ",".join(repr(edge) for edge in edges)
        return f"bbox/{box}/{end_col - first_col}x{end_row - first_row}.tif"


class RasterApi:
    """Client for a titiler raster API serving the assets of a STAC catalogue.

    Args:
        url: Root of the API, e.g. `"https://openveda.cloud/api/raster"`.
    """

    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")

    def fetch(
        self,
        collection: str,
        item_id: str,
        asset: str,
        bbox: tuple[float, float, float, float],
        out_dir: Path,
    ) -> Path | None:
        """Save the part of one asset that covers a lon/lat box.

        Args:
            collection: The collection id at the endpoint.
            item_id: The STAC item id.
            asset: The asset key on the item.
            bbox: `(west, south, east, north)` in EPSG:4326.
            out_dir: Directory the GeoTIFF is written to. Created when needed.

        Returns:
            A north-up GeoTIFF on the file's own grid, or `None` when the box misses the
            file.

        Raises:
            requests.HTTPError: When the API refuses a request.
            ValueError: When a window's reply is not a GeoTIFF.
        """
        item = f"{self.url}/collections/{quote(collection, safe='')}/items/{quote(item_id, safe='')}"
        info = _client().get_json(f"{item}/info", params={"assets": asset})
        grid = AssetGrid.from_info(info[asset])
        window = grid.window(bbox)
        windows = [] if window is None else list(grid.split(window))
        out_dir.mkdir(parents=True, exist_ok=True)
        params = {
            "assets": asset,
            "coord_crs": grid.crs,
            "dst_crs": grid.crs,
            # The mask would come back as an extra band.
            "return_mask": "false",
        }
        with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
            pending = [
                pool.submit(
                    _download,
                    f"{item}/{grid.route(part)}",
                    params,
                    out_dir / f"{n}.part.tif",
                )
                for n, part in enumerate(windows)
            ]
            try:
                served = [job.result() for job in pending]
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)
                raise
        parts = [
            _normalise(path, out_dir / f"{n}.tif", grid.nodata)
            for n, path in enumerate(served)
        ]
        return _join(parts, out_dir / "joined.tif") if parts else None


def _client() -> HttpClient:
    """Return a client on the calling thread's own pooled session."""
    return HttpClient(
        session=thread_local_session("stac-raster-api"), max_retries=_MAX_RETRIES
    )


def _download(url: str, params: dict[str, str], path: Path) -> Path:
    """Save one window's GeoTIFF reply to `path`."""
    return _client().download(
        url, path, params=params, progress=False, expect_magic=_TIFF_MAGIC
    )


def _join(parts: list[Path], path: Path) -> Path:
    """Join the windows of one file into a single raster on the file's own grid.

    This has to happen before any reprojection: warping the windows one by one leaves
    no-data cells along the lines where they meet.

    Args:
        parts: The windows, one or more, covering a rectangle without overlap.
        path: Where to write the joined raster.

    Returns:
        `path`, or the window itself when there is only one.
    """
    from pyramids.dataset.merge import merge_rasters

    joined = parts[0]
    if len(parts) > 1:
        merge_rasters([str(part) for part in parts], str(path), method="last")
        joined = path
    return joined


def _normalise(served: Path, path: Path, nodata: float | None) -> Path:
    """Rewrite a served window north-up with its no-data marker declared.

    The service leaves the marker out of the GeoTIFF, so fill cells would pass for data,
    and a file stored bottom row first comes back that way, which `merge_rasters` refuses.

    Args:
        served: The GeoTIFF as downloaded. Deleted once rewritten.
        path: Where to write the result.
        nodata: The marker the source file declares, or `None`.

    Returns:
        `path`.
    """
    from pyramids.dataset import Dataset, GeoReference

    source = Dataset.read_file(served)
    values = source.io.read_array()
    left, x_size, x_skew, top, y_skew, y_size = source.geotransform
    crs = source.crs
    close_quietly(source)
    if y_size > 0:
        top, y_size = top + values.shape[-2] * y_size, -y_size
        values = values[..., ::-1, :]
    written = Dataset.from_array(
        values,
        geo_ref=GeoReference(geo=(left, x_size, x_skew, top, y_skew, y_size), epsg=crs),
        no_data_value=nodata,
        path=path,
    )
    close_quietly(written)
    served.unlink(missing_ok=True)
    return path
