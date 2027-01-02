"""Unit tests for the bathymetry backend (faked requests + pyramids)."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest
import requests

from earthlens.bathymetry import backend as backend_module
from earthlens.bathymetry.backend import Bathymetry
from earthlens.bathymetry.catalog import Catalog, Dataset
from earthlens.testing import FakeResponse

pytestmark = pytest.mark.bathymetry

#: A minimal NetCDF-3 header (magic + padding) the magic-byte guard accepts.
_NETCDF_BODY = b"CDF\x01" + b"\x00" * 64


class _FakeBand:
    """Stand-in for a pyramids single-variable NetCDF, writing a stub GeoTIFF."""

    def __init__(self, recorder: dict):
        self._recorder = recorder

    def crop(self, mask=None, touch: bool = True, *, all_touched: bool = False):
        """Record the polygon-mask call and return the (masked) band."""
        self._recorder["masked"] = {"mask": mask, "all_touched": all_touched}
        return self

    def to_file(self, path: str) -> None:
        """Write a tiny stub file and record the destination."""
        Path(path).write_bytes(b"II*\x00stub-geotiff")
        self._recorder.setdefault("written", []).append(path)

    @property
    def io(self):
        """0.83 engine accessor: I/O methods (`to_file`) resolve here."""
        return self

    @property
    def spatial(self):
        """0.83 engine accessor: spatial ops (`crop`) resolve here."""
        return self


class _FakeNetCDFInstance:
    """Stand-in for a multi-variable pyramids NetCDF container."""

    def __init__(self, recorder: dict):
        self._recorder = recorder

    def get_variable(self, name: str) -> _FakeBand:
        """Record the extracted band name and return a writable stub."""
        self._recorder["variable"] = name
        return _FakeBand(self._recorder)


class _FakeNetCDF:
    """Stand-in for `pyramids.netcdf.NetCDF`, recording the read path."""

    recorder: dict = {}

    @classmethod
    def read_file(cls, path: str) -> _FakeNetCDFInstance:
        """Record the read path and return a fake container."""
        cls.recorder["read_file"] = path
        return _FakeNetCDFInstance(cls.recorder)


@pytest.fixture
def fake_pyramids(monkeypatch: pytest.MonkeyPatch) -> type[_FakeNetCDF]:
    """Inject a fake `pyramids.netcdf` module so no real GDAL is touched."""
    _FakeNetCDF.recorder = {}
    module = types.ModuleType("pyramids.netcdf")
    module.NetCDF = _FakeNetCDF
    monkeypatch.setitem(sys.modules, "pyramids.netcdf", module)
    return _FakeNetCDF


@pytest.fixture
def captured_get(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Capture the griddap URL and return a fixture NetCDF body."""
    captured: dict = {}

    def _fake_get(url: str, timeout: float = 0.0, **kwargs) -> FakeResponse:
        captured["url"] = url
        captured["timeout"] = timeout
        return FakeResponse(content=_NETCDF_BODY)

    monkeypatch.setattr(backend_module.requests, "get", _fake_get)
    return captured


def _make(dataset: str, tmp_path: Path, **kwargs) -> Bathymetry:
    """Construct a Bathymetry over a tiny bbox writing under tmp_path."""
    return Bathymetry(
        dataset=dataset,
        lat_lim=[25.0, 26.0],
        lon_lim=[-18.0, -17.0],
        path=tmp_path,
        **kwargs,
    )


def test_gebco_download_builds_url_and_writes_geotiff(
    tmp_path: Path, captured_get: dict, fake_pyramids: type[_FakeNetCDF]
):
    """A GEBCO request builds the griddap URL and returns a .tif path."""
    result = _make("gebco_2020", tmp_path).download()
    assert captured_get["url"] == (
        "https://coastwatch.pfeg.noaa.gov/erddap/griddap/GEBCO_2020.nc?"
        "elevation[(25.0):1:(26.0)][(-18.0):1:(-17.0)]"
    )
    assert result == [tmp_path.absolute() / "gebco_2020.tif"]
    assert result[0].suffix == ".tif"
    assert result[0].exists()
    assert fake_pyramids.recorder["variable"] == "elevation"


def test_etopo_ice_routes_with_z_band(
    tmp_path: Path, captured_get: dict, fake_pyramids: type[_FakeNetCDF]
):
    """ETOPO ice builds the upwell griddap URL with the z band."""
    _make("etopo1_ice", tmp_path).download()
    assert captured_get["url"] == (
        "https://upwell.pfeg.noaa.gov/erddap/griddap/etopo1_ice.nc?"
        "z[(25.0):1:(26.0)][(-18.0):1:(-17.0)]"
    )
    assert fake_pyramids.recorder["variable"] == "z"


def test_etopo_bedrock_uses_second_id(
    tmp_path: Path, captured_get: dict, fake_pyramids: type[_FakeNetCDF]
):
    """ETOPO bedrock routes through the distinct bedrock coverage id."""
    _make("etopo1_bedrock", tmp_path).download()
    assert "/griddap/etopo1_bedrock.nc?" in captured_get["url"]


def test_bbox_only_request_does_not_mask(
    tmp_path: Path, captured_get: dict, fake_pyramids: type[_FakeNetCDF]
):
    """A plain bbox request trusts the server subset — no client-side mask."""
    _make("gebco_2020", tmp_path).download()
    assert "masked" not in fake_pyramids.recorder
    assert fake_pyramids.recorder["written"], "the band was still written"


def test_polygon_aoi_masks_band_before_write(
    tmp_path: Path, captured_get: dict, fake_pyramids: type[_FakeNetCDF]
):
    """A polygon aoi= is honoured client-side via crop(mask=) before the write."""
    wkt = "POLYGON ((-18 25, -17 25, -17 26, -18 26, -18 25))"
    result = Bathymetry(dataset="gebco_2020", aoi=wkt, path=tmp_path).download()
    masked = fake_pyramids.recorder.get("masked")
    assert masked is not None, "crop(mask=) should be applied for a polygon aoi"
    assert masked["mask"] is not None and masked["all_touched"] is True
    assert result[0].exists()


def test_polygon_aoi_writes_a_masked_geotiff_from_a_real_file(tmp_path: Path):
    """Masking a real NetCDF band to a triangle writes a GeoTIFF with cells removed."""
    np = pytest.importorskip("numpy")
    from pyramids.dataset import Dataset as Raster
    from pyramids.dataset import GeoReference
    from pyramids.netcdf import NetCDF

    nc_path = tmp_path / "gebco.nc"
    NetCDF.from_array(
        np.full((20, 20), -100.0, dtype="float32"),
        geo_ref=GeoReference(geo=(-18.0, 0.05, 0.0, 26.0, 0.0, -0.05), epsg=4326),
        variable_name="elevation",
        no_data_value=-9999.0,
    ).to_file(str(nc_path))
    wkt = "POLYGON ((-18 25, -17 25, -17 26, -18 25))"
    backend = Bathymetry(dataset="gebco_2020", aoi=wkt, path=tmp_path)
    target = tmp_path / "gebco.tif"

    backend._to_geotiff(nc_path, "elevation", target)

    kept = Raster.read_file(target).io.read_array(masked=True).count()
    assert 0 < kept < 400, kept


def test_download_rejects_aggregate(tmp_path: Path):
    """A non-None aggregate is rejected for the static DEM."""
    backend = _make("gebco_2020", tmp_path)
    with pytest.raises(NotImplementedError, match="static"):
        backend.download(aggregate=object())


def test_oversize_non_netcdf_body_raises_valueerror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_pyramids: type[_FakeNetCDF]
):
    """A non-NetCDF (HTML error) body surfaces as a clear ValueError."""
    monkeypatch.setattr(
        backend_module.requests,
        "get",
        lambda url, timeout=0.0, **kwargs: FakeResponse(content=b"<html>error</html>"),
    )
    with pytest.raises(ValueError, match="non-NetCDF"):
        _make("gebco_2020", tmp_path).download()


def test_http_error_raises_valueerror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_pyramids: type[_FakeNetCDF]
):
    """An HTTP error during download surfaces as a clear ValueError."""
    monkeypatch.setattr(
        backend_module.requests,
        "get",
        lambda url, timeout=0.0, **kwargs: FakeResponse(status_code=413),
    )
    with pytest.raises(ValueError, match="coverage|too large"):
        _make("gebco_2020", tmp_path).download()


def test_missing_dataset_raises():
    """Omitting dataset= raises a clear ValueError."""
    with pytest.raises(ValueError, match="dataset="):
        Bathymetry(lat_lim=[0.0, 1.0], lon_lim=[0.0, 1.0])


def test_missing_bbox_raises():
    """Omitting the bounding box raises a clear ValueError."""
    with pytest.raises(ValueError, match="bounding box"):
        Bathymetry(dataset="gebco_2020")


def test_unknown_dataset_did_you_mean():
    """An unknown dataset id raises with a did-you-mean naming a real id."""
    with pytest.raises(ValueError, match="gebco_2020"):
        Bathymetry(dataset="gebco2020", lat_lim=[0.0, 1.0], lon_lim=[0.0, 1.0])


def test_unexpected_variable_rejected():
    """A variable that is not the row's band raises with a did-you-mean."""
    with pytest.raises(ValueError, match="elevation"):
        Bathymetry(
            dataset="gebco_2020",
            variables=["temperature"],
            lat_lim=[0.0, 1.0],
            lon_lim=[0.0, 1.0],
        )


def test_variables_mapping_rejected():
    """Passing a mapping for variables raises a TypeError."""
    with pytest.raises(TypeError, match="mapping"):
        Bathymetry(
            dataset="gebco_2020",
            variables={"gebco_2020": ["elevation"]},
            lat_lim=[0.0, 1.0],
            lon_lim=[0.0, 1.0],
        )


def test_static_temporal_extent_has_no_dates(tmp_path: Path):
    """The DEM backend builds a timeless temporal extent."""
    backend = _make("gebco_2020", tmp_path)
    assert backend.time.start_date is None
    assert backend.time.end_date is None
    assert len(backend.time.dates) == 0


def test_output_kind_is_raster(tmp_path: Path):
    """The backend declares raster output (so the facade gates aggregate)."""
    assert _make("gebco_2020", tmp_path).OUTPUT_KIND == "raster"


def test_near_miss_variable_offers_did_you_mean():
    """A near-miss band name surfaces a did-you-mean hint."""
    with pytest.raises(ValueError, match="Did you mean 'elevation'"):
        Bathymetry(
            dataset="gebco_2020",
            variables=["elevaton"],
            lat_lim=[0.0, 1.0],
            lon_lim=[0.0, 1.0],
        )


def test_large_subset_warns(
    tmp_path: Path,
    captured_get: dict,
    fake_pyramids: type[_FakeNetCDF],
    monkeypatch: pytest.MonkeyPatch,
):
    """A near-global 15-arc-second request warns about its size."""
    seen: list[str] = []
    monkeypatch.setattr(backend_module.logger, "warning", seen.append)
    Bathymetry(
        dataset="gebco_2020",
        lat_lim=[-90.0, 90.0],
        lon_lim=[-180.0, 180.0],
        path=tmp_path,
    ).download()
    assert any("large subset" in message for message in seen)


def test_unparseable_resolution_skips_size_log(
    tmp_path: Path, captured_get: dict, fake_pyramids: type[_FakeNetCDF]
):
    """A row with no parseable resolution still downloads (no size estimate)."""
    catalog = Catalog(
        datasets={
            "custom": Dataset(
                id="custom",
                endpoint="https://coastwatch.pfeg.noaa.gov/erddap",
                dataset_id="CUSTOM",
                variable="z",
                native_resolution="",
            )
        },
        available_datasets=["custom"],
    )
    result = Bathymetry(
        dataset="custom",
        catalog=catalog,
        lat_lim=[0.0, 1.0],
        lon_lim=[0.0, 1.0],
        path=tmp_path,
    ).download()
    assert result[0].name == "custom.tif"


class _NoBufferResponse:
    """Streams its body, and fails loudly if anything reads `.content`."""

    def __init__(self, body: bytes = _NETCDF_BODY):
        self._body = body
        self.status_code = 200
        self.headers: dict[str, str] = {}
        self.closed = False

    @property
    def content(self) -> bytes:
        raise AssertionError("the body must be streamed, not buffered via .content")

    def raise_for_status(self) -> None:
        """A 200 needs no action."""

    def iter_content(self, chunk_size=None):
        """Yield the body in small blocks, as a streamed response does."""
        for start in range(0, len(self._body), 8):
            yield self._body[start : start + 8]

    def close(self) -> None:
        """Record release of the response."""
        self.closed = True


class TestBathymetryStreams:
    """The DEM subset reaches disk without being buffered in memory."""

    def test_download_never_touches_response_content(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_pyramids
    ):
        """A regression to `response.content` fails this test."""
        responses: list[_NoBufferResponse] = []

        def _fake_get(url: str, timeout: float = 0.0, **kwargs):
            response = _NoBufferResponse()
            responses.append(response)
            return response

        monkeypatch.setattr(backend_module.requests, "get", _fake_get)
        result = _make("gebco_2020", tmp_path).download()
        assert result, "download should return the written GeoTIFF"
        assert responses[0].closed, "the streamed response must be released"

    def test_download_requests_a_streaming_get(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_pyramids
    ):
        """The GET is issued with stream=True so blocks arrive incrementally."""
        seen: list[dict] = []

        def _fake_get(url: str, timeout: float = 0.0, **kwargs):
            seen.append(kwargs)
            return _NoBufferResponse()

        monkeypatch.setattr(backend_module.requests, "get", _fake_get)
        _make("gebco_2020", tmp_path).download()
        assert seen[0].get("stream") is True, f"got {seen[0]}"

    def test_non_netcdf_body_is_rejected_and_not_written(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """An HTML error page served with a 200 raises and leaves no .nc."""

        def _fake_get(url: str, timeout: float = 0.0, **kwargs):
            return _NoBufferResponse(b"<html>server busy</html>")

        monkeypatch.setattr(backend_module.requests, "get", _fake_get)
        backend = _make("gebco_2020", tmp_path)
        with pytest.raises(ValueError, match="non-NetCDF body"):
            backend.download()
        assert list(tmp_path.glob("*.nc")) == [], "an error page must not be written"
        assert list(tmp_path.glob("*.part")) == [], "no temp may be left behind"
