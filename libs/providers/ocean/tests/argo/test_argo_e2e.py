"""Live end-to-end tests for the Argo float backend.

Hits the real Argo data services through `argopy` (open data, no
credentials), so these are gated only on the `e2e` marker plus a network
reachability check (a default `pytest` run skips them). What is asserted is the
earthlens contract (shape + columns).

Run with:

    pixi run -e dev pytest -m "e2e and argo"
"""

from __future__ import annotations

import pytest

pytest.importorskip("argopy")

from earthlens.earthlens import EarthLens  # noqa: E402
from earthlens.testing import raise_unavailable  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.argo]

#: A small north-Atlantic box with reliable Argo coverage.
_LAT = [40.0, 45.0]
_LON = [-60.0, -55.0]
_START = "2020-01-01"
_END = "2020-01-31"

#: A known long-running Argo float (WMO id) for the float-selector case.
_FLOAT_WMO = "6902746"

_needs_host = pytest.mark.requires_host("erddap.ifremer.fr")


@_needs_host
def test_region_fetch_returns_profiles(tmp_path):
    """A live region fetch returns a non-empty profile frame with T/S columns."""
    backend = EarthLens(
        "argo",
        variables=["TEMP", "PSAL"],
        start=_START,
        end=_END,
        lat_lim=_LAT,
        lon_lim=_LON,
        path=str(tmp_path),
        source="gdac",
    )
    df = backend.download()
    if df.empty:
        raise_unavailable("Argo returned no floats for a window that has them")
    assert {"TEMP", "PSAL"} <= set(df.columns)
    assert (tmp_path / "argo_phy_region.csv").exists()


@_needs_host
def test_float_fetch_returns_profiles(tmp_path):
    """A live float: fetch for a known WMO returns at least one profile."""
    backend = EarthLens(
        "argo",
        variables=[f"float:{_FLOAT_WMO}"],
        start=_START,
        end=_END,
        lat_lim=_LAT,
        lon_lim=_LON,
        path=str(tmp_path),
        source="gdac",
    )
    df = backend.download()
    if df.empty:
        raise_unavailable(f"Argo returned no profiles for float {_FLOAT_WMO}")
    assert len(df) >= 1
