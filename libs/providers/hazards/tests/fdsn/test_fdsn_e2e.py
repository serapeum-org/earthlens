"""Live end-to-end tests for the FDSN seismic-event backend.

Hits the real FDSN event web services. All bundled networks expose
public event services, so these tests are gated only behind the `e2e`
pytest marker plus network availability; a default `pytest` invocation
skips them.

Run with:

    uv run pytest -m e2e libs/providers/hazards/tests/fdsn
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import NoReturn

import pytest

from earthlens.earthlens import EarthLens
from earthlens.fdsn import FDSN, Catalog
from earthlens.fdsn.events import ATTRIBUTE_COLUMNS
from earthlens.testing import skip_live_unavailable, skip_on_upstream

# A historically very active window + box: the 2011 Tohoku sequence off
# the Pacific coast of Japan, which has many M5+ events on record.
_ACTIVE_START = "2011-03-11"
_ACTIVE_END = "2011-03-18"
_JAPAN_LAT = [30.0, 45.0]
_JAPAN_LON = [135.0, 150.0]

#: What obspy raises when a network is down, slow or throttling. `NoService` is
#: how it reports that it could not reach the service to read its options.
_OUTAGE = re.compile(
    r"FDSN(NoService|Timeout|ServiceUnavailable|BadGateway|InternalServer|TooManyRequests)Exception"
)


def _skip_on_outage(exc: Exception) -> NoReturn:
    """Skip when obspy reports an outage, and raise `exc` otherwise."""
    outage = _OUTAGE.search(f"{type(exc).__name__}: {exc}")
    if outage:
        skip_live_unavailable(outage.group(0))
    skip_on_upstream(exc)


@pytest.mark.e2e
@pytest.mark.fdsn
class TestUsgsLiveQuery:
    """Live USGS ComCat queries (public — no credentials needed)."""

    def test_active_window_returns_events(self, tmp_path: Path):
        """A known active window/box returns plausible M5+ events."""
        fc = EarthLens(
            variables=["USGS"],
            data_source="fdsn",
            start=_ACTIVE_START,
            end=_ACTIVE_END,
            lat_lim=_JAPAN_LAT,
            lon_lim=_JAPAN_LON,
            path=str(tmp_path),
            min_magnitude=5.0,
        ).download()

        assert len(fc) > 0, "expected at least one M5+ event in the Tohoku window"
        for column in ATTRIBUTE_COLUMNS:
            assert column in fc.columns, f"missing column {column!r}"
        assert fc.crs.to_epsg() == 4326
        assert (fc["magnitude"].dropna() >= 5.0).all(), "min_magnitude not honoured"
        assert (fc["depth_km"].dropna() >= 0).all(), "negative depth_km"
        assert fc["latitude"].between(_JAPAN_LAT[0], _JAPAN_LAT[1]).all()
        assert fc["longitude"].between(_JAPAN_LON[0], _JAPAN_LON[1]).all()
        assert (tmp_path / "usgs.gpkg").is_file(), "GeoPackage should be written"

    def test_quiet_query_returns_empty_but_valid(self, tmp_path: Path):
        """A deliberately quiet box/time returns an empty, schema-correct FC."""
        fc = FDSN(
            start="2020-01-01",
            end="2020-01-02",
            variables=["USGS"],
            lat_lim=[0.0, 0.5],
            lon_lim=[0.0, 0.5],
            path=str(tmp_path),
            min_magnitude=8.0,
        ).download()

        assert len(fc) == 0, "no M8+ events expected in a half-degree box over 1 day"
        for column in ATTRIBUTE_COLUMNS:
            assert column in fc.columns, f"missing column {column!r}"


@pytest.mark.e2e
@pytest.mark.fdsn
class TestEarthscopeLiveQuery:
    """Live EarthScope query (public event service — no token needed)."""

    def test_active_window_returns_events(self, tmp_path: Path):
        """EarthScope returns plausible events for the active window."""
        try:
            fc = FDSN(
                start=_ACTIVE_START,
                end=_ACTIVE_END,
                variables=["EARTHSCOPE"],
                lat_lim=_JAPAN_LAT,
                lon_lim=_JAPAN_LON,
                path=str(tmp_path),
                min_magnitude=5.0,
            ).download()
        except RuntimeError as exc:
            skip_on_upstream(exc)

        assert len(fc) > 0, "expected at least one M5+ event from EarthScope"
        assert fc.crs.to_epsg() == 4326


@pytest.mark.e2e
@pytest.mark.fdsn
class TestGeonetLiveQuery:
    """Live GeoNet query (public event service)."""

    def test_whole_globe_returns_both_sides_of_zero(self, tmp_path: Path):
        """A whole-globe box returns GeoNet events with negative and positive longitudes."""
        try:
            fc = FDSN(
                start="2023-10-29",
                end="2023-10-29",
                variables=["GEONET"],
                lat_lim=[-90.0, 90.0],
                lon_lim=[-180.0, 180.0],
                path=str(tmp_path),
                min_magnitude=5.0,
            ).download()
        except RuntimeError as exc:
            _skip_on_outage(exc)

        assert (fc["longitude"] < 0).any(), "expected events west of 0 degrees"
        assert (fc["longitude"] > 0).any(), "expected events east of 0 degrees"

    def test_limit_keeps_the_newest_event(self, tmp_path: Path):
        """A GeoNet query with a limit returns that many events, newest first."""
        params = dict(
            start="2023-10-29",
            end="2023-10-29",
            variables=["GEONET"],
            lat_lim=[-90.0, 90.0],
            lon_lim=[-180.0, 180.0],
            path=str(tmp_path),
            min_magnitude=5.0,
        )
        try:
            every = FDSN(**params).download()
            capped = FDSN(**params, limit=1).download()
        except RuntimeError as exc:
            _skip_on_outage(exc)

        assert len(every) > 1, "the day should have more events than the limit"
        assert list(capped["event_id"]) == list(every["event_id"][:1])


@pytest.mark.e2e
@pytest.mark.fdsn
class TestUnsupportedFiltersLive:
    """The `unsupported_filters` in the catalog against the live services."""

    @pytest.mark.parametrize("provider", ["USGS", "EMSC", "INGV", "ISC", "GEONET"])
    def test_catalog_matches_the_service(self, provider: str):
        """The catalog lists exactly the filters the service does not declare."""
        from obspy.clients.fdsn import Client
        from obspy.clients.fdsn.header import FDSNException

        row = Catalog().get_provider(provider)
        try:
            declared = Client(row.fdsn_id).services["event"]
        except FDSNException as exc:
            _skip_on_outage(exc)

        optional = {"eventtype", "limit", "magnitudetype"}
        assert set(row.unsupported_filters) == optional - set(declared)

    @pytest.mark.parametrize(
        "provider, option, wanted",
        [
            ("GEONET", "magnitude_type", "mb"),
            ("EMSC", "event_type", "earthquake"),
            ("INGV", "event_type", "earthquake"),
        ],
    )
    def test_filter_returns_events(
        self, tmp_path: Path, provider: str, option: str, wanted: str
    ):
        """A type filter the service lacks still returns events."""
        try:
            fc = FDSN(
                start="2023-10-28",
                end="2023-10-29",
                variables=[provider],
                lat_lim=[-90.0, 90.0],
                lon_lim=[-180.0, 180.0],
                path=str(tmp_path),
                min_magnitude=4.5,
                limit=2,
                **{option: wanted},
            ).download()
        except RuntimeError as exc:
            _skip_on_outage(exc)

        assert len(fc) == 2, f"expected 2 events, got {len(fc)}"
        types = fc[option].dropna().str.lower()
        assert (types == wanted).all(), f"unexpected types {set(types)}"


@pytest.mark.e2e
@pytest.mark.fdsn
class TestShakemapLiveSideOutput:
    """Live ShakeMap side-output against USGS ComCat."""

    def test_writes_georeferenced_shakemap(self, tmp_path: Path):
        """A large USGS event yields a georeferenced ShakeMap GeoTIFF."""
        from pyramids.dataset import Dataset

        fc = FDSN(
            start="2023-02-06",
            end="2023-02-07",
            variables=["USGS"],
            lat_lim=[35.0, 39.0],
            lon_lim=[35.0, 39.0],
            path=str(tmp_path),
            min_magnitude=7.0,
            with_shakemap=True,
        ).download()

        assert len(fc) > 0, "expected at least one M7+ event in the window"
        rasters = sorted((tmp_path / "shakemap").rglob("mmi_mean.tif"))
        assert rasters, "expected a ShakeMap GeoTIFF per event"

        dataset = Dataset.read_file(rasters[0])
        try:
            assert dataset.driver_type == "geotiff"
            # pyramids resolves the authority code itself, so a CRS that merely
            # carries the digits 4326 somewhere in its WKT does not pass.
            assert dataset.epsg == 4326, "the CRS should carry an EPSG authority code"
            assert dataset.columns > 1, "the grid should have real width"
            assert dataset.rows > 1, "the grid should have real height"
        finally:
            dataset.close()

        # Exact contents, not an allowlist of forbidden suffixes: GDAL drops a
        # `.prj` beside the grid when its CRS is assigned, which a suffix filter
        # would not notice.
        for event_dir in (tmp_path / "shakemap").iterdir():
            assert sorted(p.name for p in event_dir.iterdir()) == [
                ".shakemap.json",
                "mmi_mean.tif",
            ], f"{event_dir.name} should hold only the raster and its manifest"
