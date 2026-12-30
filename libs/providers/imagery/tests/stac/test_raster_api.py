"""Tests for reading STAC assets through an endpoint's raster API.

`FakeTitiler` stands in for the service and mirrors what the live VEDA one does: it
serves windows of a file in the file's own CRS, leaves the no-data marker out of the
GeoTIFF, answers 500 for a body over its size limit, and answers 500 for a box whose
rows run the other way from the file's.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

import numpy as np
import pytest
import requests
from pyproj import CRS
from pyramids.dataset import Dataset, GeoReference

from earthlens.stac import raster_api
from earthlens.stac.backend import STAC
from earthlens.stac.catalog import Catalog
from earthlens.stac.raster_api import MAX_WINDOW_BYTES, RasterApi

from .conftest import _FakeClient, make_item

API = "https://example.test/api/raster"
#: The live service fails between 4.2 MB (served) and 9 MB (refused).
SERVICE_LIMIT_BYTES = 6_000_000
NORTH_UP = (-100.0, 0.1, 0.0, 50.0, 0.0, -0.1)
SOUTH_UP = (-100.0, 0.1, 0.0, 44.0, 0.0, 0.1)
UTM = (300000.0, 10000.0, 0.0, 5500000.0, 0.0, -10000.0)
AOI = (-97.53, 46.21, -95.02, 48.87)


class FakeTitiler:
    """A `requests`-shaped session serving one raster through titiler's item routes."""

    def __init__(self, values, geo, crs, nodata, scratch: Path) -> None:
        self.values = values if values.ndim == 3 else values[None]
        self.geo, self.crs, self.nodata, self.scratch = geo, crs, nodata, scratch
        self.urls: list[str] = []
        self.window_bytes: list[int] = []
        self.window_reply: tuple[int, bytes] | None = None

    def get(self, url, params=None, **kwargs):
        """Answer `/info` with the file's grid and `/bbox/...tif` with its pixels."""
        self.urls.append(url)
        if url.endswith("/info"):
            reply = 200, json.dumps({params["assets"]: self._info()}).encode()
        else:
            reply = self.window_reply or self._window(url, params)
        return _response(url, *reply)

    def _info(self):
        left, x_size, _, top, _, y_size = self.geo
        count, rows, cols = self.values.shape
        info = {
            "bounds": [left, top + rows * y_size, left + cols * x_size, top],
            "crs": self.crs,
            "dtype": str(self.values.dtype),
            "count": count,
            "width": cols,
            "height": rows,
            "nodata_type": "None" if self.nodata is None else "Nodata",
        }
        if self.nodata is not None:
            info["nodata_value"] = None if np.isnan(self.nodata) else self.nodata
        return info

    def _window(self, url, params):
        assert params["coord_crs"] == params["dst_crs"] == self.crs
        assert params["return_mask"] == "false"
        found = re.search(r"/bbox/([^/]+)/(\d+)x(\d+)\.tif$", url)
        x0, y0, x1, y1 = (float(v) for v in found[1].split(","))
        width, height = int(found[2]), int(found[3])
        left, x_size, _, top, _, y_size = self.geo
        size = width * height * self.values.shape[0] * self.values.dtype.itemsize
        self.window_bytes.append(size)
        if (y1 > y0) != (y_size < 0):
            return 500, b'{"detail":"Bounds and transform are inconsistent"}'
        if size > SERVICE_LIMIT_BYTES:
            return 500, b'{"message":"Internal Server Error"}'
        col, row = round((x0 - left) / x_size), round((y1 - top) / y_size)
        assert (x1 - x0) / x_size == pytest.approx(width)
        path = self.scratch / f"served_{len(self.window_bytes)}_{col}_{row}.tif"
        Dataset.from_array(
            self.values[:, row : row + height, col : col + width],
            geo_ref=GeoReference(geo=(x0, x_size, 0, y1, 0, y_size), epsg=self.wkt),
            no_data_value=None,
            path=path,
        ).close()
        return 200, path.read_bytes()

    @property
    def wkt(self) -> str:
        """The CRS as WKT, which pyramids takes for any projection."""
        return CRS.from_user_input(self.crs).to_wkt()

    def expected_at(self, x: float, y: float):
        """Return the stored pixel under a coordinate in the file's CRS."""
        col = int((x - self.geo[0]) / self.geo[1])
        row = int((y - self.geo[3]) / self.geo[5])
        return self.values[:, row, col]


def _response(url: str, status: int, body: bytes) -> requests.Response:
    """Build a real `requests.Response` around `body`."""
    response = requests.Response()
    response.url, response.status_code = url, status
    response.raw = io.BytesIO(body)
    response.headers["Content-Length"] = str(len(body))
    return response


@pytest.fixture
def serve(monkeypatch, tmp_path):
    """Return a factory that routes the raster API's requests to a `FakeTitiler`."""
    scratch = tmp_path / "service"
    scratch.mkdir()

    def _serve(values, geo=NORTH_UP, crs="EPSG:4326", nodata=-9999.0):
        titiler = FakeTitiler(values, geo, crs, nodata, scratch)
        monkeypatch.setattr(raster_api, "thread_local_session", lambda key: titiler)
        return titiler

    return _serve


def _ramp(rows=60, cols=80, dtype="float32"):
    """Return a raster whose every pixel holds a different value."""
    return np.arange(rows * cols, dtype=dtype).reshape(rows, cols)


@pytest.mark.stac
class TestRasterApiFetch:
    """`RasterApi.fetch` returns the file's own pixels as a readable GeoTIFF."""

    @pytest.mark.parametrize(
        ("geo", "crs"),
        [(NORTH_UP, "EPSG:4326"), (SOUTH_UP, "EPSG:4326"), (UTM, "EPSG:32614")],
        ids=["north-up", "south-up", "projected"],
    )
    def test_pixels_match_the_source(self, serve, tmp_path, geo, crs):
        """Every returned pixel is the stored one, whatever way the rows run."""
        titiler = serve(_ramp(), geo, crs)
        path = RasterApi(API).fetch("c", "i", "data", AOI, tmp_path / "out")
        tile = Dataset.read_file(path)
        left, x_size, _, top, _, y_size = tile.geotransform
        values = tile.io.read_array()
        assert y_size < 0
        for row, col in np.ndindex(values.shape):
            x, y = left + (col + 0.5) * x_size, top + (row + 0.5) * y_size
            assert values[row, col] == titiler.expected_at(x, y)[0]

    def test_window_covers_the_aoi(self, serve, tmp_path):
        """The returned tile reaches past every edge of the requested box."""
        serve(_ramp())
        path = RasterApi(API).fetch("c", "i", "data", AOI, tmp_path / "out")
        west, south, east, north = Dataset.read_file(path).total_bounds
        assert west <= AOI[0]
        assert south <= AOI[1]
        assert east >= AOI[2]
        assert north >= AOI[3]

    @pytest.mark.parametrize("nodata", [-9999.0, float("nan"), None])
    def test_nodata_marker_is_restored(self, serve, tmp_path, nodata):
        """The marker the service leaves out of the GeoTIFF is put back."""
        serve(_ramp(), nodata=nodata)
        path = RasterApi(API).fetch("c", "i", "data", AOI, tmp_path / "out")
        marker = Dataset.read_file(path).no_data_value[0]
        assert marker == nodata or (marker != marker and nodata != nodata)

    def test_large_window_is_split_under_the_size_limit(self, serve, tmp_path):
        """An AOI over the limit is fetched in pieces and joined back exactly."""
        titiler = serve(_ramp(1500, 1700, "float64"), (-100, 0.001, 0, 50, 0, -0.001))
        path = RasterApi(API).fetch(
            "c", "i", "data", (-100, 48.5, -98.3, 50), tmp_path / "out"
        )
        assert len(titiler.window_bytes) > 1
        assert max(titiler.window_bytes) <= MAX_WINDOW_BYTES
        assert np.array_equal(
            Dataset.read_file(path).io.read_array(), titiler.values[0]
        )

    def test_aoi_outside_the_file_fetches_nothing(self, serve, tmp_path):
        """No window is requested for a box the file does not reach."""
        titiler = serve(_ramp())
        path = RasterApi(API).fetch("c", "i", "data", (10, 10, 11, 11), tmp_path / "o")
        assert path is None
        assert titiler.window_bytes == []

    def test_ids_are_quoted_into_the_path(self, serve, tmp_path):
        """An item id holding a slash stays one path segment."""
        titiler = serve(_ramp())
        RasterApi(f"{API}/").fetch("c d", "a/b", "data", AOI, tmp_path / "out")
        assert titiler.urls[0] == f"{API}/collections/c%20d/items/a%2Fb/info"

    @pytest.mark.parametrize(
        ("reply", "error"),
        [((404, b"{}"), requests.HTTPError), ((200, b"<html>"), ValueError)],
        ids=["refused", "not-a-tiff"],
    )
    def test_bad_window_reply_raises(self, serve, tmp_path, reply, error):
        """A refused window, or a body that is no GeoTIFF, is an error and not a tile."""
        serve(_ramp()).window_reply = reply
        api = RasterApi(API)
        with pytest.raises(error):
            api.fetch("c", "i", "data", AOI, tmp_path / "out")


def _veda(monkeypatch, tmp_path, items, **kwargs):
    """Build a VEDA NLDAS-3 request whose search returns `items`."""
    client = _FakeClient({"nldas3": items})
    monkeypatch.setattr("pyramids.stac.open_client", lambda *a, **k: client)
    return STAC(
        start="2021-01-01",
        end="2021-12-31",
        variables={"veda/nldas3": ["cog_default"]},
        lat_lim=[AOI[1], AOI[3]],
        lon_lim=[AOI[0], AOI[2]],
        path=str(tmp_path / "out"),
        endpoint="veda",
        **kwargs,
    )


def _monthly(item_id, start):
    """Build an item dated by a range, with a null `datetime`, as NLDAS-3's are."""
    href = "s3://veda-data-store/x.tif"
    item = make_item(item_id, "2021-01-01", {"cog_default": href})
    item.datetime = None
    item.properties = {"datetime": None, "start_datetime": f"{start}T00:00:00Z"}
    return item


@pytest.mark.stac
class TestStacThroughRasterApi:
    """The STAC backend reads a raster-API endpoint end to end on real pyramids."""

    def test_veda_download_never_opens_the_private_bucket(
        self, serve, monkeypatch, tmp_path
    ):
        """A VEDA download is built from the API's windows and masks its no-data."""
        values = _ramp()
        values[20:22, 30:32] = -9999.0
        titiler = serve(values)
        (path,) = _veda(
            monkeypatch, tmp_path, [_monthly("dec", "2021-12-01")]
        ).download()
        cog = Dataset.read_file(path)
        left, x_size, _, top, _, y_size = cog.geotransform
        result = cog.io.read_array()
        row, col = result.shape[0] // 2, result.shape[1] // 2
        x, y = left + (col + 0.5) * x_size, top + (row + 0.5) * y_size
        assert result[row, col] == titiler.expected_at(x, y)[0]
        assert cog.no_data_value[0] == -9999.0
        assert (result == -9999.0).sum() == 4
        assert all(
            u.startswith(Catalog().endpoints["veda"].raster_api) for u in titiler.urls
        )
        assert [p.name for p in (tmp_path / "out").iterdir()] == [path.name]

    def test_months_dated_by_a_range_stay_separate(self, serve, monkeypatch, tmp_path):
        """Items with only a start date write one COG each instead of merging."""
        serve(_ramp())
        items = [_monthly("nov", "2021-11-01"), _monthly("dec", "2021-12-01")]
        paths = _veda(monkeypatch, tmp_path, items).download()
        assert sorted(p.name for p in paths) == [
            "veda_nldas3_2021-11-01.tif",
            "veda_nldas3_2021-12-01.tif",
        ]

    def test_multiband_asset_keeps_every_band(self, serve, monkeypatch, tmp_path):
        """A three-band picture is written as three bands, in order."""
        rgb = np.stack([_ramp(dtype="uint8") + n for n in range(3)])
        serve(rgb, nodata=None)
        (path,) = _veda(
            monkeypatch, tmp_path, [_monthly("rgb", "2021-12-01")]
        ).download()
        cog = Dataset.read_file(path)
        assert cog.shape[0] == 3
        first, second, third = cog.io.read_array()[:, 5, 5]
        assert (second - first, third - second) == (1, 1)

    def test_splitting_does_not_change_a_reprojected_output(
        self, serve, monkeypatch, tmp_path
    ):
        """A reprojected COG is the same whether its file came in one piece or many."""
        titiler = serve(_ramp() + 1)
        items = [_monthly("dec", "2021-12-01")]
        (whole,) = _veda(monkeypatch, tmp_path / "a", items, epsg=3857).download()
        monkeypatch.setattr(raster_api, "MAX_WINDOW_BYTES", 400)
        (split,) = _veda(monkeypatch, tmp_path / "b", items, epsg=3857).download()
        assert len(titiler.window_bytes) > 4
        assert np.array_equal(
            Dataset.read_file(split).io.read_array(),
            Dataset.read_file(whole).io.read_array(),
        )

    def test_item_without_pixels_in_the_aoi_is_reported(
        self, serve, monkeypatch, tmp_path
    ):
        """A matched item whose file misses the AOI raises instead of writing nothing."""
        serve(_ramp(), geo=(10.0, 0.1, 0.0, 20.0, 0.0, -0.1))
        stac = _veda(monkeypatch, tmp_path, [_monthly("dec", "2021-12-01")])
        with pytest.raises(ValueError, match="no pixels"):
            stac.download()
