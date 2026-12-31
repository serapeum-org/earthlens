"""Live end-to-end tests for the NWP backend.

Hits the real open buckets (no credentials — NOAA NODD via Herbie, DWD
Open Data over HTTPS). Gated behind the `e2e` marker, so a default
`pytest` run does not select them; they skip only when the per-centre SDK is
not installed.

Run with:

    pixi run -e dev pytest -m "e2e and nwp" tests/nwp
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io

import pytest

from earthlens.earthlens import EarthLens
from earthlens.nwp import NWP, Catalog
from earthlens.nwp.centres.dwd import DWDCentre
from earthlens.nwp.centres.noaa import NOAACentre
from earthlens.testing import raise_upstream

pytestmark = [pytest.mark.nwp, pytest.mark.e2e]


def _herbie_available() -> bool:
    """Return whether `herbie` (and its eccodes stack) imports cleanly."""
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            import herbie  # noqa: F401
    except Exception:
        return False
    return True


def _recent_cycle(hours_ago: int = 36) -> dt.datetime:
    """A 00/06/12/18 cycle roughly `hours_ago` in the past (data still online)."""
    moment = dt.datetime.now(dt.UTC).replace(tzinfo=None) - dt.timedelta(
        hours=hours_ago
    )
    return moment.replace(
        hour=(moment.hour // 6) * 6, minute=0, second=0, microsecond=0
    )


class TestGFSLive:
    """Live GFS analysis-step fetch through the facade."""

    @pytest.mark.skipif(not _herbie_available(), reason="herbie/eccodes not installed")
    def test_gfs_subset_to_cog(self, tmp_path):
        """A one-variable GFS f000 request writes a bbox-cropped COG."""
        cycle = _recent_cycle()
        try:
            lens = EarthLens(
                data_source="nwp",
                variables={"gfs": ["temperature_2m"]},
                start=cycle.strftime("%Y-%m-%d"),
                end=cycle.strftime("%Y-%m-%d"),
                lat_lim=[40, 45],
                lon_lim=[-80, -75],
                path=str(tmp_path),
                steps=[0],
            )
            paths = lens.download(progress_bar=False, errors="raise")
        except Exception as exc:  # noqa: BLE001 - named when the server is at fault
            raise_upstream(exc)
        assert paths, "expected at least one COG"
        assert all(p.exists() and p.stat().st_size > 0 for p in paths)


class TestIFSLive:
    """Live ECMWF IFS HRES fetch through the full facade pipeline.

    Needs no eccodes binary (ecmwf-opendata downloads GRIB without
    decoding), so this exercises fetch -> open_grib -> crop -> write_cog
    on a regular 0.25° grid end to end.
    """

    # ECMWF throttles this feed: 10 minutes is normal, one run in ten needs 30.
    @pytest.mark.timeout(1800)
    def test_ifs_subset_to_cog(self, tmp_path):
        """A one-variable IFS f000 request writes a bbox-cropped COG."""
        # A day fully in the past so every cycle of that day is published.
        day = (_recent_cycle(hours_ago=48)).strftime("%Y-%m-%d")
        try:
            lens = EarthLens(
                data_source="nwp",
                variables={"ifs-hres": ["temperature_2m"]},
                start=day,
                end=day,
                lat_lim=[40, 50],
                lon_lim=[0, 10],
                path=str(tmp_path),
                steps=[0],
                mirror="aws",
            )
            paths = lens.download(progress_bar=False, errors="raise")
        except Exception as exc:  # noqa: BLE001 - named when the server is at fault
            raise_upstream(exc)
        assert paths, "expected at least one COG"
        assert all(p.exists() and p.stat().st_size > 0 for p in paths)


class TestICONLive:
    """Live DWD ICON fetches from the v1 open-data layout."""

    @pytest.mark.parametrize(
        "key",
        ["icon-global", "icon-eu", "icon-d2", "icon-eps", "icon-eu-eps", "icon-d2-eps"],
    )
    def test_icon_file_downloads(self, tmp_path, key):
        """One ICON variable downloads as GRIB2 for every model."""
        # DWD keeps only ~the last day online; use a fresh cycle (~8 h old).
        cycle = _recent_cycle(hours_ago=8)
        try:
            out = DWDCentre(tmp_path).fetch_one(
                Catalog().get_model(key), cycle, 0, ["temperature_2m"], "auto"
            )
        except Exception as exc:  # noqa: BLE001 - named when the server is at fault
            raise_upstream(exc)
        assert out.read_bytes()[:4] == b"GRIB"

    @pytest.mark.parametrize("key", ["icon-global", "icon-eu", "icon-d2"])
    def test_icon_regrids_to_the_nearest_cell(self, tmp_path, key):
        """The Berlin pixel of a downloaded raster holds the nearest cell's value."""
        import numpy as np
        from pyramids.dataset import Dataset

        from earthlens.nwp._icosahedral import read_fields

        cycle = _recent_cycle(hours_ago=8)
        nwp = NWP(
            start=f"{cycle:%Y-%m-%d}",
            end=f"{cycle:%Y-%m-%d}",
            variables={key: ["temperature_2m"]},
            lat_lim=[50, 55],
            lon_lim=[10, 15],
            path=tmp_path,
        )
        nwp._requests = [
            (k, m.model_copy(update={"cycles_utc": [cycle.hour]}), p)
            for k, m, p in nwp._requests
        ]
        try:
            (path,) = nwp.download(progress_bar=False, errors="raise")
        except Exception as exc:  # noqa: BLE001 - named when the server is at fault
            raise_upstream(exc)
        raster = Dataset.read_file(path)
        west, dx, _, north, _, dy = raster.geotransform
        row, col = int((52.5 - north) / dy), int((13.4 - west) / dx)
        at_lat, at_lon = north + (row + 0.5) * dy, west + (col + 0.5) * dx

        (grid,) = tmp_path.glob("*_grid_*.grib2")
        (field,) = (p for p in tmp_path.glob("*.grib2") if p != grid)
        lat, lon = (f.values for f in read_fields(grid))
        phi, theta = np.radians(lat), np.radians(at_lat)
        half = np.sin((phi - theta) / 2) ** 2 + np.cos(phi) * np.cos(theta) * (
            np.sin(np.radians(lon - at_lon) / 2) ** 2
        )
        nearest = read_fields(field)[0].values[half.argmin()]
        assert raster.epsg == 4326
        assert raster.io.read_array()[row, col] == pytest.approx(nearest)


class TestModeLive:
    """Live proof that mode='whole' downloads more than mode='subset'."""

    @pytest.mark.skipif(not _herbie_available(), reason="herbie/eccodes not installed")
    def test_whole_is_larger_than_subset(self, tmp_path):
        """A whole GFS file is larger than the one-variable .idx subset."""
        model = Catalog().get_model("gfs")
        cycle = _recent_cycle()
        subset_dir = tmp_path / "subset"
        whole_dir = tmp_path / "whole"
        subset_dir.mkdir()
        whole_dir.mkdir()
        try:
            subset = NOAACentre(subset_dir).fetch_one(
                model, cycle, 0, ["temperature_2m"], "auto"
            )
            whole = NOAACentre(whole_dir).fetch_one(
                model, cycle, 0, ["temperature_2m"], "auto", whole=True
            )
        except Exception as exc:  # noqa: BLE001 - named when the server is at fault
            raise_upstream(exc)
        assert subset.exists() and subset.stat().st_size > 0
        assert whole.exists() and whole.stat().st_size > 0
        # The whole GFS field carries every variable/level; the subset is one
        # band via the .idx byte-range — so whole must be substantially larger.
        assert whole.stat().st_size > subset.stat().st_size
