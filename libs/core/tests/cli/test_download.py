"""Tests for the `earthlens download` command (#1449)."""

from __future__ import annotations

import json

import pytest
import requests
from typer.testing import CliRunner

import earthlens.cli.download as dl
from earthlens.base import AuthenticationError
from earthlens.base.spatial import AoiFileNotFoundError
from earthlens.cli.app import app
from earthlens.earthlens import UnknownOptionError

pytestmark = pytest.mark.cli

runner = CliRunner()


class _CaptureDownload:
    """A stand-in for the facade `download`: records kwargs, returns `result`."""

    def __init__(self, result=None):
        self.kwargs: dict | None = None
        self._result = [] if result is None else result

    def __call__(self, **kwargs):
        """Record the call's kwargs and return the preset result."""
        self.kwargs = kwargs
        return self._result


class _RaisingDownload:
    """A stand-in for the facade `download` that raises a preset exception."""

    def __init__(self, exc):
        self._exc = exc

    def __call__(self, **kwargs):
        """Raise the preset exception instead of downloading."""
        raise self._exc


def _patch(monkeypatch, result=None):
    """Replace the module's facade `download` with a capture and return it."""
    capture = _CaptureDownload(result)
    monkeypatch.setattr(dl, "_download", capture)
    return capture


class TestArgumentMapping:
    """The command parses shell arguments into the facade's keyword call."""

    def test_example_maps_dataset_variables_path(self, monkeypatch, tmp_path):
        """The README example maps to dataset=, variables=[...] and path=."""
        capture = _patch(monkeypatch, result=[tmp_path / "out.tif"])
        result = runner.invoke(
            app,
            [
                "download",
                "chc",
                "--dataset",
                "global-daily",
                "--variable",
                "precipitation",
                "--start",
                "2020-01-01",
                "--end",
                "2020-01-02",
                "--aoi",
                "basin.geojson",
                "--out",
                str(tmp_path),
            ],
        )
        assert result.exit_code == 0, f"download failed: {result.output}"
        assert capture.kwargs["data_source"] == "chc"
        assert capture.kwargs["dataset"] == "global-daily"
        assert capture.kwargs["variables"] == ["precipitation"]
        assert str(capture.kwargs["path"]) == str(tmp_path), capture.kwargs["path"]

    def test_bbox_aoi_is_parsed_to_four_floats(self, monkeypatch):
        """--aoi=W,S,E,N becomes a [W, S, E, N] float list."""
        capture = _patch(monkeypatch)
        runner.invoke(app, ["download", "chc", "--aoi=-75,4,-74,5"])
        assert capture.kwargs["aoi"] == [-75.0, 4.0, -74.0, 5.0], capture.kwargs["aoi"]

    def test_point_aoi_with_buffer(self, monkeypatch):
        """--aoi=lon,lat --buffer becomes a (lon, lat) tuple with buffer=."""
        capture = _patch(monkeypatch)
        runner.invoke(app, ["download", "chc", "--aoi=-74.5,4.5", "--buffer", "0.5"])
        assert capture.kwargs["aoi"] == (-74.5, 4.5), capture.kwargs["aoi"]
        assert capture.kwargs["buffer"] == 0.5

    def test_file_or_wkt_aoi_passes_through_as_string(self, monkeypatch):
        """A non-numeric --aoi (file path / WKT) is handed to the facade verbatim."""
        capture = _patch(monkeypatch)
        runner.invoke(app, ["download", "chc", "--aoi", "basin.gpkg"])
        assert capture.kwargs["aoi"] == "basin.gpkg", capture.kwargs["aoi"]

    def test_option_is_read_as_yaml_scalar(self, monkeypatch):
        """--option scale=30 arrives as the integer 30, not the string '30'."""
        capture = _patch(monkeypatch)
        runner.invoke(app, ["download", "gee", "--option", "scale=30"])
        assert capture.kwargs["scale"] == 30, capture.kwargs
        assert isinstance(capture.kwargs["scale"], int)

    def test_provider_id_maps_to_facade_key(self, monkeypatch):
        """`download s3` uses the amazon-s3 facade source."""
        capture = _patch(monkeypatch)
        runner.invoke(app, ["download", "s3"])
        assert capture.kwargs["data_source"] == "amazon-s3", capture.kwargs[
            "data_source"
        ]


class TestResolveSource:
    """`_resolve_source` maps an id or alias to a facade `data_source` key (#1451 M1)."""

    @pytest.mark.parametrize(
        "source, expected",
        [
            ("amazon-s3", "amazon-s3"),
            ("s3", "amazon-s3"),
            ("usgs_water", "usgs-water"),
            ("sentinel_hub", "sentinel-hub"),
            ("risk_indicators", "risk-indicators"),
            ("solar_wind_atlas", "solar-wind-atlas"),
        ],
    )
    def test_resolves_to_canonical_key(self, source, expected):
        """A facade key is used as-is; a provider id maps to its canonical key."""
        assert dl._resolve_source(source) == expected, source

    def test_unknown_source_raises(self):
        """An id matching no backend raises typer.BadParameter."""
        with pytest.raises(dl.typer.BadParameter):
            dl._resolve_source("not-a-backend")


class TestOutput:
    """Result handling: JSON on stdout, in-memory results written to files."""

    def test_json_output_parses_and_is_pipe_clean(self, monkeypatch, tmp_path):
        """--json prints a single JSON object with source and outputs, nothing else."""
        _patch(monkeypatch, result=[tmp_path / "a.tif", tmp_path / "b.tif"])
        result = runner.invoke(
            app, ["download", "chc", "--json", "--out", str(tmp_path)]
        )
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["source"] == "chc"
        assert len(payload["outputs"]) == 2

    def test_feature_collection_written_as_geojson(self, monkeypatch, tmp_path):
        """A FeatureCollection result is written to --out as a .geojson file."""
        shapely = pytest.importorskip("shapely")
        gpd = pytest.importorskip("geopandas")
        from pyramids.feature import FeatureCollection

        src = tmp_path / "src.geojson"
        gpd.GeoDataFrame(
            geometry=[shapely.geometry.box(-75, 4, -74, 5)], crs="EPSG:4326"
        ).to_file(src)
        fc = FeatureCollection.read_file(src)
        _patch(monkeypatch, result=fc)
        result = runner.invoke(
            app, ["download", "gdacs", "--json", "--out", str(tmp_path / "out")]
        )
        assert result.exit_code == 0, result.output
        outputs = json.loads(result.output)["outputs"]
        assert outputs, outputs
        assert outputs[0].endswith(".geojson"), outputs
        assert list((tmp_path / "out").glob("*.geojson")), "a geojson file was written"

    def test_dataframe_written_as_csv(self, monkeypatch, tmp_path):
        """A DataFrame result is written to --out as a .csv file."""
        pd = pytest.importorskip("pandas")
        _patch(monkeypatch, result=pd.DataFrame({"value": [1, 2, 3]}))
        result = runner.invoke(
            app, ["download", "usgs-water", "--json", "--out", str(tmp_path / "out")]
        )
        assert result.exit_code == 0, result.output
        outputs = json.loads(result.output)["outputs"]
        assert outputs, outputs
        assert outputs[0].endswith(".csv"), outputs


class TestErrors:
    """Error paths exit with a clean message, not a traceback."""

    def test_unknown_source_exits_2(self, monkeypatch):
        """An unknown source exits 2 with no traceback."""
        _patch(monkeypatch)
        result = runner.invoke(app, ["download", "not-a-backend"])
        assert result.exit_code == 2, result.output
        assert "not-a-backend" in result.output

    def test_multi_alias_provider_id_resolves(self, monkeypatch):
        """A provider id that fronts one source under several aliases resolves (#1451 M1)."""
        capture = _patch(monkeypatch, result=["out.geojson"])
        result = runner.invoke(app, ["download", "risk_indicators"])
        assert result.exit_code == 0, result.output
        assert capture.kwargs["data_source"] == "risk-indicators", capture.kwargs

    def test_bad_option_exits_2(self, monkeypatch):
        """A malformed --option (no '=') exits 2."""
        _patch(monkeypatch)
        result = runner.invoke(app, ["download", "chc", "--option", "noequals"])
        assert result.exit_code == 2, result.output

    def test_option_colliding_with_request_kwarg_exits_2(self, monkeypatch):
        """A --option key that shadows a request argument exits 2, not a traceback (#1451 L1)."""
        _patch(monkeypatch)
        result = runner.invoke(app, ["download", "chc", "--option", "aoi=foo"])
        assert result.exit_code == 2, result.output
        assert "aoi" in result.output, result.output

    def test_missing_sdk_exits_nonzero_naming_extra(self, monkeypatch):
        """A missing backend SDK exits non-zero and names the pip extra."""

        exc = ModuleNotFoundError("No module named 'cdsapi'", name="cdsapi")
        monkeypatch.setattr(dl, "_download", _RaisingDownload(exc))
        result = runner.invoke(app, ["download", "ecmwf"])
        assert result.exit_code != 0, result.output
        assert "earthlens[ecmwf]" in result.output, result.output


class _FakeInstance:
    """A stand-in EarthLens: search() returns preset products or raises."""

    def __init__(self, products=None, raise_search=False):
        self._products = [] if products is None else products
        self._raise = raise_search

    def search(self):
        """Return the preset products, or raise NotImplementedError."""
        if self._raise:
            raise NotImplementedError("this backend has no searchable product list")
        return self._products


def _patch_instance(monkeypatch, instance):
    """Make the dry-run path build `instance` instead of a real EarthLens."""
    monkeypatch.setattr(dl, "_build_instance", lambda *a, **k: instance)


def _products(*sizes):
    """Build RemoteProducts carrying the given size_bytes (None = unknown)."""
    from earthlens.base import RemoteProduct

    return [
        RemoteProduct(id=f"p{i}", metadata={} if s is None else {"size_bytes": s})
        for i, s in enumerate(sizes)
    ]


class TestDryRun:
    """`--dry-run` reports a plan and fetches nothing (#1450)."""

    def test_sums_sizes_when_every_product_has_one(self, monkeypatch):
        """Two products of 100 and 200 bytes report products=2, size_bytes=300."""
        _patch_instance(monkeypatch, _FakeInstance(products=_products(100, 200)))
        result = runner.invoke(app, ["download", "amazon-s3", "--dry-run", "--json"])
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["products"] == 2, payload
        assert payload["size_bytes"] == 300, payload

    def test_size_is_null_when_any_product_lacks_one(self, monkeypatch):
        """If one product has no size, size_bytes is null (never a partial total)."""
        _patch_instance(monkeypatch, _FakeInstance(products=_products(100, None)))
        payload = json.loads(
            runner.invoke(app, ["download", "amazon-s3", "--dry-run", "--json"]).output
        )
        assert payload["products"] == 2, payload
        assert payload["size_bytes"] is None, payload

    def test_null_when_backend_has_no_product_list(self, monkeypatch):
        """A chc-style backend (no product list) exits 0 with products/size null."""
        _patch_instance(monkeypatch, _FakeInstance(raise_search=True))
        result = runner.invoke(app, ["download", "chc", "--dry-run", "--json"])
        assert result.exit_code == 0, result.output
        payload = json.loads(result.output)
        assert payload["products"] is None, payload
        assert payload["size_bytes"] is None, payload

    def test_dry_run_does_not_download(self, monkeypatch):
        """A dry run never calls the backend's download()."""

        exc = AssertionError("download() must not be called on a dry run")
        monkeypatch.setattr(dl, "_download", _RaisingDownload(exc))
        _patch_instance(monkeypatch, _FakeInstance(products=_products(100)))
        result = runner.invoke(app, ["download", "amazon-s3", "--dry-run", "--json"])
        assert result.exit_code == 0, result.output

    def test_bbox_is_echoed(self, monkeypatch):
        """The reported bbox is the W,S,E,N the request resolved to."""
        _patch_instance(monkeypatch, _FakeInstance(products=_products(100)))
        payload = json.loads(
            runner.invoke(
                app,
                ["download", "amazon-s3", "--aoi=-75,4,-74,5", "--dry-run", "--json"],
            ).output
        )
        assert payload["bbox"] == [-75.0, 4.0, -74.0, 5.0], payload

    def test_table_prints_unknown_for_null(self, monkeypatch):
        """Without --json, a null size renders as 'unknown', not 'None'."""
        _patch_instance(monkeypatch, _FakeInstance(raise_search=True))
        result = runner.invoke(app, ["download", "chc", "--dry-run"])
        assert result.exit_code == 0, result.output
        assert "unknown" in result.output.lower(), result.output


class TestSearchDocstring:
    """The EarthLens.search docstring no longer lists S3 as un-searchable (#1450)."""

    def test_search_docstring_drops_s3(self):
        """S3 implements _search, so it is not in the NotImplementedError list."""
        from earthlens.core import EarthLens

        doc = EarthLens.search.__doc__ or ""
        assert ", S3," not in doc, (
            "S3 should no longer be listed among _api-only backends"
        )


class _FakeEstimate:
    """A stand-in for GEE's estimate_cost() result."""

    def __init__(self, size):
        self.total_size_bytes = size


class _EstimateInstance(_FakeInstance):
    """A no-product-list instance that offers estimate_cost() (GEE-style)."""

    def __init__(self, size=None, fail=False):
        super().__init__(raise_search=True)
        self._size = size
        self._fail = fail

    def estimate_cost(self):
        """Return a fake cost, or raise to mimic a missing eedai extra."""
        if self._fail:
            raise RuntimeError("estimate needs the eedai extra")
        return _FakeEstimate(self._size)


class TestDryRunEstimateCost:
    """GEE has no product list; size comes from estimate_cost() (#1450)."""

    def test_estimate_used_when_no_product_list(self, monkeypatch):
        """A backend with estimate_cost() reports its total_size_bytes, products null."""
        _patch_instance(monkeypatch, _EstimateInstance(size=4096))
        payload = json.loads(
            runner.invoke(app, ["download", "gee", "--dry-run", "--json"]).output
        )
        assert payload["products"] is None, payload
        assert payload["size_bytes"] == 4096, payload

    def test_estimate_failure_leaves_size_null(self, monkeypatch):
        """If estimate_cost() raises (no eedai / no auth), size_bytes is null."""
        _patch_instance(monkeypatch, _EstimateInstance(fail=True))
        payload = json.loads(
            runner.invoke(app, ["download", "gee", "--dry-run", "--json"]).output
        )
        assert payload["size_bytes"] is None, payload


class TestWriteGeoDataFrame:
    """A GeoDataFrame result is written as GeoJSON (#1449)."""

    def test_geodataframe_written_as_geojson(self, monkeypatch, tmp_path):
        """A GeoDataFrame (not a FeatureCollection) is written to --out as .geojson."""
        shapely = pytest.importorskip("shapely")
        gpd = pytest.importorskip("geopandas")
        gdf = gpd.GeoDataFrame(
            geometry=[shapely.geometry.box(-75, 4, -74, 5)], crs="EPSG:4326"
        )
        _patch(monkeypatch, result=gdf)
        result = runner.invoke(
            app, ["download", "gdacs", "--json", "--out", str(tmp_path / "out")]
        )
        assert result.exit_code == 0, result.output
        outputs = json.loads(result.output)["outputs"]
        assert outputs, outputs
        assert outputs[0].endswith(".geojson"), outputs


class TestFacadeError:
    """A facade error (bad request shape) exits 2 with its message, not a traceback."""

    def test_facade_value_error_exits_2(self, monkeypatch):
        """A ValueError from the facade download becomes a clean exit 2."""

        exc = ValueError("start must be before end")
        monkeypatch.setattr(dl, "_download", _RaisingDownload(exc))
        result = runner.invoke(app, ["download", "chc"])
        assert result.exit_code == 2, result.output
        assert "start must be before end" in result.output, result.output


class TestNativeAoiFilePath:
    """A file-path aoi reaches a native-aoi backend as a FeatureCollection (#1451 M1)."""

    def test_worldpop_receives_feature_collection_from_file(self, tmp_path):
        """download('worldpop', aoi=<gpkg>) captures the file as a polygon mask, not a path string."""
        gpd = pytest.importorskip("geopandas")
        shapely = pytest.importorskip("shapely")
        from pyramids.feature import FeatureCollection

        from earthlens.earthlens import EarthLens

        path = tmp_path / "basin.gpkg"
        gpd.GeoDataFrame(
            geometry=[shapely.geometry.box(-75, 4, -74, 5)], crs="EPSG:4326"
        ).to_file(path)
        el = EarthLens(
            "worldpop",
            aoi=path,
            dataset="population",
            variables=["population"],
            start="2020",
            end="2020",
        )
        mask = el.datasource.space.geometry
        assert isinstance(mask, FeatureCollection), type(mask)
        assert len(mask) == 1, len(mask)


class TestErrorReporting:
    """Failures exit non-zero with a clean message, never a traceback (#1454)."""

    def test_empty_result_exits_1(self, monkeypatch):
        """A run that writes nothing exits 1 and says so, instead of a silent 0."""
        _patch(monkeypatch, result=[])
        result = runner.invoke(app, ["download", "chc"])
        assert result.exit_code == 1, result.output
        assert "no files were written" in result.output, result.output

    def test_empty_result_still_prints_json_object_then_exits_1(self, monkeypatch):
        """With --json the report object is printed first, then the run exits 1."""
        _patch(monkeypatch, result=[])
        result = runner.invoke(app, ["download", "ecmwf", "--json"])
        assert result.exit_code == 1, result.output
        assert json.loads(result.stdout)["outputs"] == [], result.stdout
        assert "no files were written" in result.stderr, result.stderr

    def test_authentication_error_exits_1_without_traceback(self, monkeypatch):
        """A backend auth failure shows its message and exits 1, no traceback."""
        exc = AuthenticationError("no CDS login: set up ~/.cdsapirc")
        monkeypatch.setattr(dl, "_download", _RaisingDownload(exc))
        result = runner.invoke(app, ["download", "ecmwf"])
        assert result.exit_code == 1, result.output
        assert "no CDS login" in result.output, result.output
        assert isinstance(result.exception, SystemExit), repr(result.exception)

    def test_bare_import_error_exits_1(self, monkeypatch):
        """A non-ModuleNotFound ImportError still exits 1 with its message."""
        monkeypatch.setattr(dl, "_download", _RaisingDownload(ImportError("ee broke")))
        result = runner.invoke(app, ["download", "gee"])
        assert result.exit_code == 1, result.output
        assert "ee broke" in result.output, result.output
        assert isinstance(result.exception, SystemExit), repr(result.exception)

    def test_missing_sdk_names_the_bracketed_extra(self, monkeypatch):
        """The hint keeps its `[s3]` extra — Rich must not read it as markup."""
        exc = ModuleNotFoundError("No module named 'utm'", name="utm")
        monkeypatch.setattr(dl, "_download", _RaisingDownload(exc))
        result = runner.invoke(app, ["download", "s3"])
        assert result.exit_code == 1, result.output
        assert "earthlens[s3]" in result.output, result.output

    def test_missing_sdk_without_a_module_name(self, monkeypatch):
        """An import error that carries no module name does not print `(None)`."""
        exc = ModuleNotFoundError("isimip-client is not installed")
        monkeypatch.setattr(dl, "_download", _RaisingDownload(exc))
        result = runner.invoke(app, ["download", "isimip"])
        assert "None" not in result.output, result.output
        assert "earthlens[isimip]" in result.output, result.output

    def test_missing_file_exits_2_naming_the_file(self, monkeypatch):
        """A missing aoi file exits 2 with the path, not a FileNotFoundError traceback."""
        exc = AoiFileNotFoundError("aoi file not found: missing.geojson")
        monkeypatch.setattr(dl, "_download", _RaisingDownload(exc))
        result = runner.invoke(app, ["download", "chc"])
        assert result.exit_code == 2, result.output
        assert "missing.geojson" in result.output, result.output
        assert isinstance(result.exception, SystemExit), repr(result.exception)

    def test_unknown_option_exits_2_without_traceback(self, monkeypatch):
        """An unknown backend option exits 2 with the facade's message, no traceback."""
        exc = UnknownOptionError(
            "the 'chc' backend got an unexpected keyword argument 'foo'."
        )
        monkeypatch.setattr(dl, "_download", _RaisingDownload(exc))
        result = runner.invoke(app, ["download", "chc"])
        assert result.exit_code == 2, result.output
        assert "unexpected keyword argument 'foo'" in result.output, result.output
        assert isinstance(result.exception, SystemExit), repr(result.exception)

    def test_value_error_message_keeps_both_quotes(self, monkeypatch):
        """A message that starts with a quoted name keeps its opening quote."""
        exc = ValueError("'nope' is not a curated CHIRPS dataset")
        monkeypatch.setattr(dl, "_download", _RaisingDownload(exc))
        result = runner.invoke(app, ["download", "chc"])
        assert result.exit_code == 2, result.output
        assert "'nope' is not a curated CHIRPS dataset" in result.output, result.output

    def test_key_error_shows_message_without_repr_quotes(self, monkeypatch):
        """A KeyError prints its message, not Python's repr-quoted form."""
        exc = KeyError("'nope' is not a curated CHIRPS dataset")
        monkeypatch.setattr(dl, "_download", _RaisingDownload(exc))
        result = runner.invoke(app, ["download", "chc"])
        assert result.exit_code == 2, result.output
        assert "'nope' is not a curated CHIRPS dataset" in result.output, result.output
        assert "\"'nope'" not in result.output, result.output

    def test_long_message_is_not_wrapped(self, monkeypatch):
        """A long path stays on one line when stderr is captured."""
        path = "inputs/" + "upper_magdalena_basin_" * 8 + ".geojson"
        exc = AoiFileNotFoundError(f"aoi file not found: {path}")
        monkeypatch.setattr(dl, "_download", _RaisingDownload(exc))
        result = runner.invoke(app, ["download", "chc"])
        assert path in result.output, result.output

    @pytest.mark.parametrize(
        ("exc", "code"),
        [
            (RuntimeError("none of the 1 planned object(s) exist"), 1),
            (requests.ConnectionError("connection refused"), 1),
            (requests.exceptions.JSONDecodeError("not JSON", "", 0), 1),
            (PermissionError("403 for s3://bucket/key"), 1),
            (FileNotFoundError("cannot find the path: Q:/data"), 1),
            (NotImplementedError("pass allow_large_archive=True"), 2),
        ],
        ids=[
            "not-served",
            "network",
            "bad-json",
            "forbidden",
            "no-path",
            "unsupported",
        ],
    )
    def test_provider_errors_exit_without_traceback(self, monkeypatch, exc, code):
        """An unserved request exits 1 and an unsupported one 2, each with its message."""
        monkeypatch.setattr(dl, "_download", _RaisingDownload(exc))
        result = runner.invoke(app, ["download", "chc"])
        assert result.exit_code == code, result.output
        assert str(exc) in result.output, result.output
        assert isinstance(result.exception, SystemExit), repr(result.exception)

    def test_unwritable_out_exits_1(self, monkeypatch, tmp_path):
        """An --out that is already a file exits 1 with a message naming it."""
        import pandas as pd

        out = tmp_path / "taken"
        out.write_text("", encoding="utf-8")
        _patch(monkeypatch, result=pd.DataFrame({"value": [1]}))
        result = runner.invoke(app, ["download", "openaq", "--out", str(out)])
        assert result.exit_code == 1, result.output
        assert "taken" in result.output, result.output
        assert isinstance(result.exception, SystemExit), repr(result.exception)
