"""Tests for putting DWD ICON's triangular grid on a regular raster.

The GRIB2 files are built with the real ecCodes on a tiny scattered mesh, and
the rasters are written and read back with the real pyramids, so only the
network is faked.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pytest

from earthlens.aggregate import AggregationConfig
from earthlens.nwp import NWP, Catalog, NWPModel
from earthlens.nwp._icosahedral import IcosahedralRegridder, read_fields

pytestmark = [pytest.mark.nwp, pytest.mark.unit]

#: GRIB2 `(discipline, category, number)` of the fields the fixtures write.
T_2M = (0, 0, 0)
TOT_PREC = (0, 1, 52)
CLAT = (0, 191, 1)
CLON = (0, 191, 2)

GRID_ID = "832c1507fbc73eb384139890094d2c60"


def _message(values, parameter, grid_id=GRID_ID) -> bytes:
    """Encode one unstructured-grid GRIB2 message; NaN becomes a missing cell."""
    from earthlens.nwp._eccodes import ensure_eccodes

    ensure_eccodes()
    import eccodes

    values = np.asarray(values, dtype="float64")
    handle = eccodes.codes_grib_new_from_samples("GRIB2")
    discipline, category, number = parameter
    for key, value in {
        "gridDefinitionTemplateNumber": 101,
        "numberOfDataPoints": values.size,
        "numberOfValues": values.size,
        "uuidOfHGrid": grid_id,
        "discipline": discipline,
        "parameterCategory": category,
        "parameterNumber": number,
        "typeOfFirstFixedSurface": 103,
        "scaleFactorOfFirstFixedSurface": 0,
        "scaledValueOfFirstFixedSurface": 2,
        "bitsPerValue": 24,
        "bitmapPresent": 1,
        "missingValue": 1e20,
    }.items():
        eccodes.codes_set(handle, key, value)
    eccodes.codes_set_values(handle, np.where(np.isnan(values), 1e20, values))
    message = eccodes.codes_get_message(handle)
    eccodes.codes_release(handle)
    return bytes(message)


def _mesh(west=0.0, south=45.0, size=10.0, spacing=0.25):
    """Return the `(lat, lon)` of a staggered mesh, a stand-in for ICON cells."""
    steps = int(size / spacing) + 1
    rows, cols = np.meshgrid(np.arange(steps), np.arange(steps), indexing="ij")
    lat = south + rows * spacing
    lon = west + (cols + 0.5 * (rows % 2)) * spacing
    # Uneven like the real grid, so no pixel is equally far from two cells.
    jitter = np.random.default_rng(0).uniform(-0.02, 0.02, (2, lat.size))
    return lat.ravel() + jitter[0], lon.ravel() + jitter[1]


def _nearest(lat, lon, at_lat, at_lon) -> int:
    """Index of the mesh cell closest to a point, by great-circle distance."""
    phi, theta = np.radians(lat), np.radians(at_lat)
    half = np.sin((phi - theta) / 2) ** 2 + np.cos(phi) * np.cos(theta) * (
        np.sin(np.radians(lon - at_lon) / 2) ** 2
    )
    return int(half.argmin())


class TestReadFields:
    """Tests for decoding the messages of one GRIB2."""

    def test_reads_every_message_in_order(self, tmp_path):
        """Each message becomes one field, in file order."""
        path = tmp_path / "two.grib2"
        path.write_bytes(
            _message([1.0, 2.0, 3.0], TOT_PREC) + _message([4.0, 5.0, 6.0], TOT_PREC)
        )
        fields = read_fields(path)
        assert [f.values.tolist() for f in fields] == [[1, 2, 3], [4, 5, 6]]
        assert {f.grid_id for f in fields} == {GRID_ID}

    def test_kelvin_becomes_celsius(self, tmp_path):
        """Temperatures match the Celsius every other model is read in."""
        path = tmp_path / "t.grib2"
        path.write_bytes(_message([273.15, 283.15], T_2M))
        np.testing.assert_allclose(read_fields(path)[0].values, [0, 10], atol=1e-3)

    def test_missing_cells_are_nan(self, tmp_path):
        """A missing cell is NaN, not ecCodes' 9999 placeholder."""
        path = tmp_path / "gap.grib2"
        path.write_bytes(_message([1.0, np.nan, 3.0], TOT_PREC))
        np.testing.assert_array_equal(read_fields(path)[0].values, [1, np.nan, 3])


class TestIcosahedralRegridder:
    """Tests for the nearest-cell raster."""

    def _regridder(self, lat, lon, bbox, cell_size=0.1):
        """Build a regridder for the fixture grid."""
        return IcosahedralRegridder(lat, lon, GRID_ID, bbox=bbox, cell_size=cell_size)

    def _field(self, tmp_path, values, **kwargs):
        """Round-trip `values` through GRIB2 and return the decoded fields."""
        path = tmp_path / "f.grib2"
        path.write_bytes(_message(values, TOT_PREC, **kwargs))
        return read_fields(path)

    def test_every_cell_takes_the_nearest_source_cell(self, tmp_path):
        """Nearest means distance on the ground, not in degrees."""
        lat, lon = _mesh(south=60.0)
        values = np.arange(lat.size, dtype="float64")
        raster = self._regridder(lat, lon, (2, 62, 5, 64)).to_dataset(
            self._field(tmp_path, values), ["precipitation_acc"]
        )
        array = raster.io.read_array()
        west, dx, _, north, _, dy = raster.geotransform
        expected = [
            [
                _nearest(lat, lon, north + (r + 0.5) * dy, west + (c + 0.5) * dx)
                for c in range(array.shape[1])
            ]
            for r in range(array.shape[0])
        ]
        np.testing.assert_allclose(array, expected, atol=0.01)

    def test_raster_covers_the_bbox(self, tmp_path):
        """The raster is the bbox at the requested cell size, in EPSG:4326."""
        lat, lon = _mesh()
        raster = self._regridder(lat, lon, (2, 47, 5, 49)).to_dataset(
            self._field(tmp_path, np.zeros(lat.size)), ["precipitation_acc"]
        )
        assert (raster.rows, raster.columns, raster.epsg) == (20, 30, 4326)
        assert raster.geotransform == (2.0, 0.1, 0.0, 49.0, 0.0, -0.1)
        assert raster.band_names == ["precipitation_acc"]

    def test_pixels_outside_the_domain_are_nodata(self, tmp_path):
        """The domain edge is not smeared outwards."""
        lat, lon = _mesh()
        corner = (lat > 50) & (lon > 5)
        lat, lon = lat[~corner], lon[~corner]
        raster = self._regridder(lat, lon, (3, 48, 7, 52)).to_dataset(
            self._field(tmp_path, np.ones(lat.size)), ["precipitation_acc"]
        )
        array = raster.io.read_array()
        assert np.isnan(raster.no_data_value[0])
        assert np.isnan(array[:15, 25:]).all(), "inside the missing corner"
        assert (array[20:] == 1).all(), "south of the missing corner"
        assert (array[:, :20] == 1).all(), "west of the missing corner"

    @pytest.mark.parametrize("cell_size", [0.1, 0.3])
    def test_a_global_bbox_is_cut_to_the_domain(self, tmp_path, cell_size):
        """A regional model is not searched, or written, over the whole globe."""
        lat, lon = _mesh()
        values = np.arange(lat.size, dtype="float64")
        fields = self._field(tmp_path, values)
        cut = self._regridder(lat, lon, (-180, -90, 180, 90), cell_size)
        raster = cut.to_dataset(fields, ["precipitation_acc"])
        west, dx, _, north, _, dy = raster.geotransform
        assert max(cut.shape) * cell_size < 12, "about the 10 degree domain"
        assert (west + 180) / dx == pytest.approx(round((west + 180) / dx))

        array = raster.io.read_array()
        row, col = int((north - 50.02) / -dy), int((5.02 - west) / dx)
        nearest = _nearest(lat, lon, north + (row + 0.5) * dy, west + (col + 0.5) * dx)
        assert array[row, col] == pytest.approx(values[nearest], abs=0.01)

    def test_a_missing_source_cell_is_nodata(self, tmp_path):
        """A missing cell stays a gap instead of borrowing a neighbour."""
        lat, lon = _mesh()
        values = np.ones(lat.size)
        hole = _nearest(lat, lon, 48.05, 3.05)
        values[hole] = np.nan
        raster = self._regridder(lat, lon, (3, 48, 3.1, 48.1)).to_dataset(
            self._field(tmp_path, values), ["precipitation_acc"]
        )
        assert np.isnan(raster.io.read_array()).all()

    def test_works_across_the_dateline(self, tmp_path):
        """A cell just west of 180 may take its value from just east of it."""
        lat = np.array([0.0, 0.0, 0.2, 0.2])
        lon = np.array([179.8, -179.99, 179.8, -179.99])
        raster = self._regridder(lat, lon, (179.9, 0, 180, 0.1)).to_dataset(
            self._field(tmp_path, [1.0, 2.0, 3.0, 4.0]), ["precipitation_acc"]
        )
        assert raster.io.read_array().ravel() == pytest.approx([2.0], abs=1e-3)

    def test_bbox_outside_the_domain_raises(self):
        """A bbox the model never covers fails instead of writing an empty raster."""
        lat, lon = _mesh()
        with pytest.raises(ValueError, match="outside the model"):
            self._regridder(lat, lon, (100, 0, 101, 1))

    @pytest.mark.parametrize(
        ("size", "grid_id"), [(7, GRID_ID), (None, "0" * 32)], ids=["size", "uuid"]
    )
    def test_field_on_another_grid_raises(self, tmp_path, size, grid_id):
        """Values are only matched to the cell centres they belong to."""
        lat, lon = _mesh()
        fields = self._field(tmp_path, np.ones(size or lat.size), grid_id=grid_id)
        regridder = self._regridder(lat, lon, (2, 47, 3, 48))
        with pytest.raises(ValueError, match="different grid"):
            regridder.to_dataset(fields, ["p"])

    def test_a_missing_field_raises(self, tmp_path):
        """A GRIB2 holding fewer fields than requested bands is refused."""
        lat, lon = _mesh()
        fields = self._field(tmp_path, np.ones(lat.size))
        regridder = self._regridder(lat, lon, (2, 47, 3, 48))
        with pytest.raises(ValueError, match=r"1 field\(s\) for the 2"):
            regridder.to_dataset(fields, ["a", "b"])


V1 = "https://x/{var}/r/{cycle:%Y-%m-%dT%H}%3A00/s/PT{step:03d}H00M.grib2"


class _FakeDWD:
    """Serves the fixture mesh for any DWD address and records the requests."""

    def __init__(self) -> None:
        self.urls: list[str] = []
        self.lat, self.lon = _mesh()

    def get(self, url, **kwargs):
        """Return the GRIB2 for the variable named in the address."""
        self.urls.append(url)
        step = int(url.rsplit("PT", 1)[1][:3])
        member = int(url.split("/e/")[1][:2]) if "/e/" in url else 0
        body = {
            "CLAT": lambda: _message(self.lat, CLAT),
            "CLON": lambda: _message(self.lon, CLON),
            "T_2M": lambda: _message(self.lat + 273.15 + step + 10 * member, T_2M),
            "TOT_PREC": lambda: _message(self.lon + 1.0, TOT_PREC),
        }[url.split("/")[3]]()
        return _Response(body)


class _Response:
    """The streamed-response surface the DWD centre reads."""

    status_code = 200

    def __init__(self, body: bytes) -> None:
        self._body = body

    def raise_for_status(self) -> None:
        """A 200 needs no action."""

    def iter_content(self, chunk_size=None):
        """Yield the body in small blocks."""
        for start in range(0, len(self._body), 1000):
            yield self._body[start : start + 1000]

    def close(self) -> None:
        """Nothing to release."""


@pytest.fixture
def dwd(monkeypatch) -> _FakeDWD:
    """Replace `requests` with the fake DWD server."""
    import sys
    import types

    server = _FakeDWD()
    module = types.ModuleType("requests")
    module.get = server.get
    monkeypatch.setitem(sys.modules, "requests", module)
    return server


def _icon(tmp_path, **kwargs) -> NWP:
    """Build a request on an icosahedral model for one day of 00Z cycles."""
    model = NWPModel(
        provider="dwd-opendata",
        model_family="icon-eu",
        backend="direct-https",
        cycles_utc=[0],
        horizon_h=48,
        idx=False,
        url_template=V1,
        bands={"temperature_2m": "T_2M", "precipitation_acc": "TOT_PREC"},
        grid_kind="icosahedral",
        cell_size=0.1,
    )
    request = {
        "start": "2026-12-27",
        "end": "2026-12-27",
        "variables": {"icon-eu": ["temperature_2m", "precipitation_acc"]},
        "lat_lim": [47, 49],
        "lon_lim": [2, 5],
        "path": tmp_path,
        "catalog": Catalog(datasets={"icon-eu": model}),
    }
    return NWP(**{**request, **kwargs})


class TestIcosahedralDownload:
    """Tests for a whole download of an icosahedral model."""

    def test_writes_a_croppable_raster(self, tmp_path, dwd):
        """Every requested band lands in one EPSG:4326 raster over the bbox."""
        from pyramids.dataset import Dataset

        (path,) = _icon(tmp_path).download(progress_bar=False, errors="raise")
        raster = Dataset.read_file(path)
        array = raster.io.read_array()
        assert (raster.epsg, array.shape) == (4326, (2, 20, 30))
        assert raster.band_names == ["temperature_2m", "precipitation_acc"]
        source = _nearest(dwd.lat, dwd.lon, 48.95, 2.05)
        assert array[0, 0, 0] == pytest.approx(dwd.lat[source], abs=1e-3)
        assert array[1, 0, 0] == pytest.approx(dwd.lon[source] + 1, abs=1e-3)

    def test_cell_centres_are_fetched_once(self, tmp_path, dwd):
        """The grid is shared by every step instead of downloaded per step."""
        paths = _icon(tmp_path, steps=[0, 1, 2]).download(progress_bar=False)
        assert len(paths) == 3
        assert sum("CLAT" in url for url in dwd.urls) == 1
        assert sum("CLON" in url for url in dwd.urls) == 1

    def test_polygon_aoi_masks_the_raster(self, tmp_path, dwd):
        """Cells outside a polygon AOI are nodata in the written file."""
        from pyramids.dataset import Dataset

        nwp = _over_triangle(_icon(tmp_path))
        (path,) = nwp.download(progress_bar=False, errors="raise")
        raster = Dataset.read_file(path)
        covered = np.isfinite(raster.io.read_array()[0]).mean()
        assert 0.3 < covered < 0.8, "a triangle covers about half its bbox"
        assert raster.band_names == ["temperature_2m", "precipitation_acc"]

    def test_aggregate_reduces_the_steps(self, tmp_path, dwd):
        """The regridded steps share one grid, so they can be averaged."""
        from pyramids.dataset import Dataset

        nwp = _icon(tmp_path, steps=[0, 2], variables={"icon-eu": ["temperature_2m"]})
        (path,) = nwp.download(
            progress_bar=False,
            errors="raise",
            aggregate=AggregationConfig(freq="1D", op="mean", out_dir=tmp_path / "d"),
        )
        source = _nearest(dwd.lat, dwd.lon, 48.95, 2.05)
        mean = np.squeeze(Dataset.read_file(path).io.read_array())[0, 0]
        assert mean == pytest.approx(dwd.lat[source] + 1, abs=1e-3)

    @pytest.mark.parametrize("op", ["mean", "sum", "min", "max", "std"])
    def test_aggregate_keeps_the_gaps(self, tmp_path, dwd, op):
        """A pixel with no data in any step stays nodata, not a real 0."""
        from pyramids.dataset import Dataset

        nwp = _over_triangle(
            _icon(tmp_path, steps=[0, 2], variables={"icon-eu": ["temperature_2m"]})
        )
        (path,) = nwp.download(
            progress_bar=False,
            errors="raise",
            aggregate=AggregationConfig(freq="1D", op=op, out_dir=tmp_path / "d"),
        )
        reduced = Dataset.read_file(path)
        step = Dataset.read_file(next(tmp_path.glob("icon-eu_*_f000.tif")))
        gaps = np.isnan(np.squeeze(step.io.read_array()))
        assert gaps.any()
        assert np.isnan(reduced.no_data_value[0])
        np.testing.assert_array_equal(
            np.isnan(np.squeeze(reduced.io.read_array())), gaps
        )

    def test_aggregate_keeps_ensemble_members_apart(self, tmp_path, dwd):
        """Each member gets its own time mean instead of one blended file."""
        from pyramids.dataset import Dataset

        nwp = _icon(
            tmp_path,
            steps=[0, 2],
            members=["1", "2"],
            variables={"icon-eu": ["temperature_2m"]},
        )
        key, model, params = nwp._requests[0]
        ensemble = {
            "members": ["1", "2"],
            "url_template": V1.replace("/s/", "/e/{member:02d}/s/"),
        }
        nwp._requests = [(key, model.model_copy(update=ensemble), params)]
        paths = nwp.download(
            progress_bar=False,
            errors="raise",
            aggregate=AggregationConfig(freq="1D", op="mean", out_dir=tmp_path / "d"),
        )
        assert [p.name for p in paths] == [
            "icon-eu_mean_1D_2026122700_m1.tif",
            "icon-eu_mean_1D_2026122700_m2.tif",
        ]
        source = _nearest(dwd.lat, dwd.lon, 48.95, 2.05)
        means = [np.squeeze(Dataset.read_file(p).io.read_array())[0, 0] for p in paths]
        expected = dwd.lat[source] + 1 + np.array([10, 20])
        np.testing.assert_allclose(means, expected, atol=1e-3)


def _over_triangle(nwp: NWP) -> NWP:
    """Give a request a triangular AOI covering about half its bbox."""
    import geopandas as gpd
    from shapely.geometry import Polygon

    triangle = Polygon([(2.2, 47.2), (4.8, 47.2), (3.5, 48.8)])
    frame = gpd.GeoDataFrame(geometry=[triangle], crs=4326)
    nwp.space = nwp.space.model_copy(update={"geometry": frame})
    return nwp


class TestBundledICONRows:
    """Tests for the six DWD rows of the bundled catalog."""

    KEYS = (
        "icon-global",
        "icon-eu",
        "icon-d2",
        "icon-eps",
        "icon-eu-eps",
        "icon-d2-eps",
    )
    CYCLE = dt.datetime(2026, 12, 27, 6)

    @pytest.mark.parametrize("key", KEYS)
    def test_rows_use_the_v1_layout(self, key):
        """Every row builds a v1 address with an upper-case variable."""
        from earthlens.nwp.centres.dwd import DWDCentre

        model = Catalog().get_model(key)
        folder = {"icon-global": "icon"}.get(key, key)
        member = "e/01/" if key.endswith("eps") else ""
        assert DWDCentre._band_url(model, "temperature_2m", self.CYCLE, 3) == (
            f"https://opendata.dwd.de/weather/nwp/v1/m/{folder}/p/T_2M/"
            f"r/2026-12-27T06%3A00/{member}s/PT003H00M.grib2"
        )
        assert model.grid_kind == "icosahedral"
        assert model.cell_size

    @pytest.mark.parametrize("key", KEYS[:3])
    def test_pressure_levels_are_in_pascal(self, key):
        """850 hPa is requested as 85000 Pa."""
        from earthlens.nwp.centres.dwd import DWDCentre

        url = DWDCentre._band_url(
            Catalog().get_model(key), "temperature_850hPa", self.CYCLE, 0
        )
        assert "/p/T/lvt1/100/lv1/85000/r/2026-12-27T06%3A00/s/PT000H00M" in url

    def test_no_row_points_at_the_retired_layout(self):
        """The shut-down folders and `.bz2` files are gone from the catalog."""
        import earthlens.nwp.catalog as catalog_mod

        text = Path(catalog_mod.CATALOG_PATH).read_text(encoding="utf-8")
        dwd_lines = [line for line in text.splitlines() if "opendata.dwd.de" in line]
        assert dwd_lines
        assert not [ln for ln in dwd_lines if "/grib/{cycle:%H}/" in ln or "bz2" in ln]

    def test_bands_dwd_does_not_publish_are_dropped(self):
        """Bands with no folder in the v1 layout are not offered."""
        cat = Catalog()
        assert not {"dewpoint_2m", "relative_humidity_2m"} & set(
            cat.get_model("icon-eu-eps").bands
        )
        levels = {
            b.split("@")[1] for b in cat.get_model("icon-d2").bands.values() if "@" in b
        }
        assert levels == {
            "1000",
            "850",
            "700",
            "600",
            "500",
            "400",
            "300",
            "250",
            "200",
        }

    def test_icosahedral_row_needs_a_cell_size(self):
        """A row that must be regridded has to say how finely."""
        with pytest.raises(ValueError, match="cell_size"):
            NWPModel(provider="dwd-opendata", grid_kind="icosahedral")
