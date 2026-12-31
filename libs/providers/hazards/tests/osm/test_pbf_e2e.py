"""Live end-to-end test for the OpenStreetMap `pbf` protocol.

Downloads the real (small, ~8.8 MB) Geofabrik **Malta** extract over anonymous
HTTPS and reads its building footprints — no credentials. Gated behind the `e2e`
+ `osm_pbf` markers: the streaming `pyosmium` engine needs the `osm` extra
(`osmium`), while the in-memory `pyrosm` engine needs the opt-in `pyrosm` SDK
(CI injects it with `uv run --with pyrosm`). A default `pytest` run skips it, a
missing engine SDK skips these tests (via `skipif`, not a collection-time
`importorskip`, so a skip is reported per test rather than during collection),
and a transport failure is reported as the server's, not ours. The extract is cached under the
test's `tmp_path` so the run is self-contained.

Run with:

    uv run --with pyrosm pytest -m "osm_pbf and e2e" tests/osm
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from earthlens.earthlens import EarthLens
from earthlens.osm._pbf import download_extract, read_pbf
from earthlens.testing import raise_upstream

# Gate each engine on its own SDK, as a per-test skipif rather than a
# module-level `importorskip` — the latter reports during *collection*, before
# any marker expression applies, so it prints a misleading "needs pip install
# pyrosm" line for every lane that merely collects this file.
#
# One gate per engine, not one for both. `osmium` ships in the `osm` extra
# while `pyrosm` is opt-in and outside `[all]`, so a shared
# `skipif(bool(_MISSING_SDKS))` skipped the pyosmium engine everywhere the
# pyrosm one was unavailable — including the `osm` lane, which has everything
# the pyosmium test needs.
#
# These tests are not deselected by the `osm` lane: the directory auto-tagger
# marks everything under `tests/osm/` with `osm`, so they carry both markers
# and `-m "e2e and osm"` collects all four tests here, not two (verified:
# `4/197 tests collected`). `-m "e2e and osm_pbf"` collects the two below, and
# the dedicated lane injects `pyrosm` so both engines run there.
_PYROSM_MISSING = importlib.util.find_spec("pyrosm") is None
_OSMIUM_MISSING = importlib.util.find_spec("osmium") is None

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.osm_pbf,
]

# A dense bbox over Valletta / Sliema — stable, plentiful building coverage, so
# the clip path returns features without reading the whole island.
_LAT_LIM = [35.88, 35.94]
_LON_LIM = [14.48, 14.54]


@pytest.mark.skipif(
    _PYROSM_MISSING,
    reason="the in-memory pbf engine needs pyrosm (`pip install pyrosm`)",
)
class TestPbfLive:
    """A live Geofabrik download + pyrosm read of the Malta extract."""

    def test_malta_buildings_returns_features(self, tmp_path: Path):
        """bulk:buildings over the Malta extract returns >=1 polygon, EPSG:4326."""
        try:
            # engine="pyrosm" explicitly: the facade default is now the streaming
            # pyosmium engine, so this class must opt into pyrosm to exercise its
            # rich per-layer output (the parsed tag columns asserted below).
            fc = EarthLens(
                data_source="osm",
                variables=["bulk:buildings"],
                region="malta",
                lat_lim=_LAT_LIM,
                lon_lim=_LON_LIM,
                path=str(tmp_path),
                cache_dir=str(tmp_path / "geofabrik"),
                engine="pyrosm",
            ).download(progress_bar=False)
        except Exception as exc:  # noqa: BLE001 - named when the server is at fault
            raise_upstream(exc)
        assert len(fc) >= 1, "expected at least one building footprint"
        assert fc.crs.to_epsg() == 4326
        # the identity column is normalised to `osm_id` (from pyrosm's `id`).
        assert {"osm_id", "osm_type"} <= set(fc.columns)
        # pyrosm parses the layer's OSM tags into columns (unlike pyosmium's slim
        # osm_id/osm_type/geometry schema), so the `building` tag column is present.
        assert "building" in fc.columns


@pytest.mark.skipif(
    _OSMIUM_MISSING,
    reason="the streaming pbf engine needs osmium (ships in the osm extra)",
)
class TestPbfPyosmiumLive:
    """A live Geofabrik download read through the streaming pyosmium engine."""

    def test_malta_area_and_line_stream(self, tmp_path: Path):
        """pyosmium reads the real Malta extract for an area + a line layer."""
        try:
            path = download_extract(
                "europe/malta", tmp_path / "geofabrik", progress=False
            )
        except Exception as exc:  # noqa: BLE001 - named when the server is at fault
            raise_upstream(exc)
        bbox = (_LON_LIM[0], _LAT_LIM[0], _LON_LIM[1], _LAT_LIM[1])
        buildings = read_pbf(
            path, pyrosm_method="get_buildings", bbox=bbox, engine="pyosmium"
        )
        roads = read_pbf(
            path,
            pyrosm_method="get_network",
            network_type="driving",
            bbox=bbox,
            engine="pyosmium",
        )
        assert len(buildings) >= 1
        assert set(buildings.geometry.geom_type) <= {"Polygon", "MultiPolygon"}
        assert len(roads) >= 1
        assert set(roads.geometry.geom_type) == {"LineString"}
