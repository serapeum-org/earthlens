"""Shared fixtures for the AWS Open-Data S3 backend tests.

Provides an offline fake `boto3` S3 client (records `download_file`
calls, serves a tiny synthetic COG, can simulate missing objects and
listing pages) and a synthetic Copernicus-DEM-shaped GeoTIFF so the full
search/fetch/crop path runs with no network.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from earthlens.base.s3 import S3Auth
from earthlens.testing import seed_s3


@pytest.fixture(autouse=True)
def _offline_aws_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop botocore's credential chain before it reaches the metadata service.

    A *signed* client resolves credentials eagerly, walking env -> shared
    config -> the EC2 instance metadata service at 169.254.169.254. With no
    credentials configured, three tests here reached that address: silently on
    a developer machine, and visibly once the lane blocked sockets. The result
    was also non-deterministic — the same tests behaved differently depending
    on whether the machine running them happened to have an AWS profile.

    Dummy values stop the chain at the first step. This configures the SDK
    under test; it does not gate anything (`-m` still decides what runs).
    """
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    # Belt and braces: even with credentials present, botocore probes IMDS for
    # the region/role in some code paths.
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")


class FakeS3Client:
    """Minimal stand-in for a `boto3` S3 client used in the backend tests.

    Args:
        listing: Map of bucket to the object keys that bucket "contains",
            used by the paginator for `prefix_listing` datasets.
        fixture: Path to a local file copied to the destination on every
            `download_file` call (the tiny synthetic COG).
        missing: Keys for which `download_file` raises a 404-style
            `ClientError` (to exercise the skip-missing path).
    """

    def __init__(
        self,
        listing=None,
        fixture=None,
        missing=None,
        broken=None,
        denied=None,
        no_bucket=None,
    ):
        self.listing = listing or {}
        self.fixture = fixture
        self.missing = set(missing or [])
        self.broken = set(broken or [])
        self.denied = set(denied or [])
        self.no_bucket = set(no_bucket or [])
        self.downloaded: list[tuple[str, str]] = []
        self.extra_args: list[dict | None] = []

    def download_file(self, bucket: str, key: str, dst: str, ExtraArgs=None) -> None:
        from botocore.exceptions import ClientError

        self.downloaded.append((bucket, key))
        self.extra_args.append(ExtraArgs)
        codes = {
            tuple(self.broken): ("500", "Internal Error"),
            tuple(self.denied): ("AccessDenied", "Access Denied"),
            tuple(self.no_bucket): (
                "NoSuchBucket",
                "The specified bucket does not exist",
            ),
            tuple(self.missing): ("404", "Not Found"),
        }
        for keyset, (code, msg) in codes.items():
            if key in keyset:
                raise ClientError(
                    {"Error": {"Code": code, "Message": msg}}, "GetObject"
                )
        import shutil

        shutil.copyfile(self.fixture, dst)

    def get_paginator(self, _name: str) -> FakePaginator:
        return FakePaginator(self.listing)


class FakePaginator:
    """Paginator over an in-memory `{bucket: [keys]}` table."""

    def __init__(self, listing: dict[str, list[str]]):
        self.listing = listing

    def paginate(self, Bucket: str, Prefix: str = "", Delimiter: str | None = None):
        keys = [k for k in self.listing.get(Bucket, []) if k.startswith(Prefix)]
        if Delimiter:
            prefixes = sorted(
                {
                    Prefix + rest.split("/")[0] + "/"
                    for k in keys
                    if "/" in (rest := k[len(Prefix) :])
                }
            )
            yield {"CommonPrefixes": [{"Prefix": p} for p in prefixes]}
        else:
            yield {"Contents": [{"Key": k, "Size": 10} for k in keys]}


@pytest.fixture
def tiny_cog(tmp_path_factory) -> Path:
    """A 1-degree synthetic GeoTIFF covering [6, 0, 7, 1] in EPSG:4326."""
    from pyramids.dataset import Dataset, GeoReference

    path = tmp_path_factory.mktemp("fixtures") / "tile.tif"
    arr = np.arange(100, dtype="float32").reshape(1, 10, 10)
    ds = Dataset.from_array(
        arr=arr,
        geo_ref=GeoReference(top_left_corner=(6.0, 1.0), cell_size=0.1, epsg=4326),
    )
    ds.io.to_file(str(path))
    return path


@pytest.fixture
def tiny_era5_nc(tmp_path_factory) -> Path:
    """A synthetic ERA5-shaped NetCDF: global 0-360 lon, an Italy lat band, 2 times."""
    import xarray as xr

    path = tmp_path_factory.mktemp("ncfix") / "era5.nc"
    lon = np.arange(0, 360, 0.25)
    lat = np.arange(42, 39.75, -0.25)
    arr = np.random.RandomState(0).rand(2, lat.size, lon.size).astype("float32")
    xr.Dataset(
        {"VAR_2T": (("time", "latitude", "longitude"), arr)},
        coords={"time": np.array([0.0, 1.0]), "latitude": lat, "longitude": lon},
    ).to_netcdf(path)
    return path


@pytest.fixture
def tiny_goes_nc(tmp_path_factory) -> Path:
    """A synthetic GOES-shaped geostationary NetCDF (CF goes_imager_projection)."""
    import xarray as xr

    path = tmp_path_factory.mktemp("goesfix") / "goes.nc"
    n = 64
    x = np.linspace(-0.05, 0.05, n)
    y = np.linspace(0.14, 0.10, n)  # scan-angle radians, y descending
    # Monotonic north->south value gradient (row 0 = northernmost scan angle,
    # value 0; row n-1 = southernmost, value n-1) so a y-orientation regression
    # is detectable after the warp — see
    # test_goes_geostationary_preserves_north_south_orientation.
    arr = np.tile(np.arange(n, dtype="float32").reshape(n, 1), (1, n))
    ds = xr.Dataset(
        {"CMI": (("y", "x"), arr, {"grid_mapping": "goes_imager_projection"})},
        coords={
            "y": ("y", y, {"units": "rad", "standard_name": "projection_y_coordinate"}),
            "x": ("x", x, {"units": "rad", "standard_name": "projection_x_coordinate"}),
        },
    )
    ds["goes_imager_projection"] = xr.DataArray(
        0,
        attrs={
            "grid_mapping_name": "geostationary",
            "perspective_point_height": 35786023.0,
            "semi_major_axis": 6378137.0,
            "semi_minor_axis": 6356752.31414,
            "longitude_of_projection_origin": -75.0,
            "sweep_angle_axis": "x",
        },
    )
    ds.to_netcdf(path)
    return path


@pytest.fixture
def fake_client_factory(tiny_cog):
    """Return a builder for a `FakeS3Client` backed by the synthetic COG."""

    def _build(
        listing=None, missing=None, broken=None, denied=None, no_bucket=None
    ) -> FakeS3Client:
        return FakeS3Client(
            listing=listing,
            fixture=tiny_cog,
            missing=missing,
            broken=broken,
            denied=denied,
            no_bucket=no_bucket,
        )

    return _build


@pytest.fixture
def patch_auth(monkeypatch):
    """Patch `S3Auth.client` to return a supplied fake client."""

    def _apply(client) -> None:
        monkeypatch.setattr(S3Auth, "client", lambda self: client)

    return _apply


#: The bucket and key the DEM tests read; the backend resolves both from the
#: catalog, so they are stated once here and imported by the test module.
DEM_BUCKET = "copernicus-dem-30m"
DEM_KEY = (
    "Copernicus_DSM_COG_10_N00_00_E006_00_DEM/"
    "Copernicus_DSM_COG_10_N00_00_E006_00_DEM.tif"
)


@pytest.fixture
def seed_buckets(s3_emulator, tiny_cog):
    """Publish objects on an in-process S3 instead of faking the client.

    Takes the same keywords `fake_client_factory` did, so a call site moves
    across unchanged in shape. What differs is who answers: `missing`,
    `denied` and `no_bucket` are no longer hand-built `ClientError`s but
    whatever S3 itself returns for an absent key, an unsigned read of a
    private object, and an absent bucket. Those three shapes are the ones a
    double is least likely to get right, and the backend branches on them.

    `FakeS3Client` stays for the handful of tests that assert what the SDK
    was *called with* (`downloaded`, `extra_args`) rather than what S3 did —
    a call log is the double's job, and the emulator keeps none.
    """
    cog = tiny_cog.read_bytes()

    def _seed(listing=None, *, missing=(), denied=(), broken=(), no_bucket=()):
        gone, private, corrupt, absent = (
            set(missing),
            set(denied),
            set(broken),
            set(no_bucket),
        )
        plan = listing if listing is not None else {DEM_BUCKET: [DEM_KEY]}
        for bucket, keys in plan.items():
            if any(key in absent for key in keys):
                continue  # the bucket itself is never created
            bodies = {
                key: (b"not a cog" if key in corrupt else cog)
                for key in keys
                if key not in gone
            }
            public = {k: v for k, v in bodies.items() if k not in private}
            hidden = {k: v for k, v in bodies.items() if k in private}
            seed_s3(s3_emulator, bucket, public)
            if hidden:
                seed_s3(s3_emulator, bucket, hidden, public=False)
        return s3_emulator

    return _seed
