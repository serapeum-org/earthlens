"""Tests for the `earthlens download` command (#1449)."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

import earthlens.cli.download as dl
from earthlens.cli.app import app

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


def _patch(monkeypatch, result=None):
    """Replace the module's facade `download` with a capture and return it."""
    capture = _CaptureDownload(result)
    monkeypatch.setattr(dl, "_download", capture)
    return capture


class TestArgumentMapping:
    """The command parses shell arguments into the facade's keyword call."""

    def test_example_maps_dataset_variables_path(self, monkeypatch, tmp_path):
        """The README example maps to dataset=, variables=[...] and path=."""
        capture = _patch(monkeypatch)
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
        assert outputs and outputs[0].endswith(".geojson"), outputs
        assert (tmp_path / "out").glob("*.geojson"), "a geojson file was written"

    def test_dataframe_written_as_csv(self, monkeypatch, tmp_path):
        """A DataFrame result is written to --out as a .csv file."""
        pd = pytest.importorskip("pandas")
        _patch(monkeypatch, result=pd.DataFrame({"value": [1, 2, 3]}))
        result = runner.invoke(
            app, ["download", "usgs-water", "--json", "--out", str(tmp_path / "out")]
        )
        assert result.exit_code == 0, result.output
        outputs = json.loads(result.output)["outputs"]
        assert outputs and outputs[0].endswith(".csv"), outputs


class TestErrors:
    """Error paths exit with a clean message, not a traceback."""

    def test_unknown_source_exits_2(self, monkeypatch):
        """An unknown source exits 2 with no traceback."""
        _patch(monkeypatch)
        result = runner.invoke(app, ["download", "not-a-backend"])
        assert result.exit_code == 2, result.output
        assert "not-a-backend" in result.output

    def test_ambiguous_source_lists_and_exits_2(self, monkeypatch):
        """A provider id covering several sources lists them and exits 2."""
        _patch(monkeypatch)
        result = runner.invoke(app, ["download", "risk_indicators"])
        assert result.exit_code == 2, result.output
        assert "inform" in result.output and "gfw" in result.output, result.output

    def test_bad_option_exits_2(self, monkeypatch):
        """A malformed --option (no '=') exits 2."""
        _patch(monkeypatch)
        result = runner.invoke(app, ["download", "chc", "--option", "noequals"])
        assert result.exit_code == 2, result.output

    def test_missing_sdk_exits_nonzero_naming_extra(self, monkeypatch):
        """A missing backend SDK exits non-zero and names the pip extra."""

        def _raise(**kwargs):
            raise ModuleNotFoundError("No module named 'cdsapi'", name="cdsapi")

        monkeypatch.setattr(dl, "_download", _raise)
        result = runner.invoke(app, ["download", "ecmwf"])
        assert result.exit_code != 0, result.output
        assert "ecmwf" in result.output, result.output
