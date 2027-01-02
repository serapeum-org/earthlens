"""Tests for the file inspection script that ships with the Claude Code plugin."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
from pathlib import Path

import numpy as np
import pytest
from pyramids.dataset import Dataset, GeoReference

_PLUGIN = Path(__file__).resolve().parents[1]
_SCRIPT = _PLUGIN / "skills" / "check-files" / "scripts" / "inspect_file.py"
_SAMPLES = _PLUGIN / "evals" / "files"

_spec = importlib.util.spec_from_file_location("plugin_inspect_file", _SCRIPT)
inspect_file = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inspect_file)


def _write_raster(path: Path, values: np.ndarray) -> Path:
    """Write a small lon/lat GeoTIFF whose empty cells are -9999."""
    dataset = Dataset.from_array(
        values,
        no_data_value=-9999.0,
        geo_ref=GeoReference(top_left_corner=(-75.5, 4.7), cell_size=0.1, epsg=4326),
    )
    dataset.io.to_file(str(path))
    return path


def _is_seen(case: str, output: str) -> bool:
    """Return whether an eval case finds the script's output in the record of a session."""
    grader = _PLUGIN / "evals" / case / "graders" / "checked-after-download.md"
    pattern = re.search(r"pattern: '(.+)'", grader.read_text(encoding="utf-8"))
    return re.search(pattern[1], json.dumps({"content": output})) is not None


class _Era5File:
    """A stand-in for a CDS NetCDF file, whose time axis is called valid_time."""

    variable_names = ["t2m"]

    def __init__(self, raster: Path):
        self._raster = raster

    def get_time_variable(self, name: str, time_format: str) -> list[str] | None:
        """Answer only for the name the CDS uses."""
        dates = ["2022-06-01 00:00", "2022-06-01 06:00"]
        return dates if name == "valid_time" else None

    def get_variable(self, name: str) -> Dataset:
        """Return a raster in place of the variable."""
        return Dataset.read_file(self._raster)


class TestDescribe:
    """Each supported file type reports the facts that the skill relies on."""

    def test_projected_shapefile_reports_a_lonlat_box(self):
        """A UTM shapefile gives the same box as the lon/lat original."""
        lonlat = inspect_file.describe(_SAMPLES / "basin.geojson")
        utm = inspect_file.describe(_SAMPLES / "basin_utm.shp")
        assert utm["crs"] == "EPSG:32618"
        assert lonlat["bbox"] == pytest.approx([-75.5, 4.2, -74.9, 4.7])
        assert utm["bbox"] == pytest.approx(lonlat["bbox"], abs=1e-6)

    def test_point_file_reports_its_type(self):
        """A single point is recognisable, because it needs a buffer."""
        report = inspect_file.describe(_SAMPLES / "station.geojson")
        assert report["types"] == ["Point"]
        assert report["features"] == 1

    def test_file_without_a_crs_reports_null(self, tmp_path):
        """A missing CRS is reported, not guessed."""
        for suffix in (".shp", ".shx", ".dbf"):
            shutil.copy(_SAMPLES / f"basin_utm{suffix}", tmp_path)
        assert inspect_file.describe(tmp_path / "basin_utm.shp")["crs"] is None

    def test_raster_counts_only_cells_with_data(self, tmp_path):
        """The nodata value is left out of the count, the minimum and the maximum."""
        values = np.array([[1.0, 2.0], [-9999.0, 4.0]], dtype="float32")
        report = inspect_file.describe(_write_raster(tmp_path / "rain.tif", values))
        assert (report["cells"], report["cells_with_data"]) == (4, 3)
        assert (report["min"], report["max"]) == (1.0, 4.0)
        assert report["nodata"] == -9999.0
        assert report["bbox"] == pytest.approx([-75.5, 4.5, -75.3, 4.7])

    def test_empty_raster_has_no_minimum(self, tmp_path):
        """A file without any data says so instead of failing."""
        values = np.full((2, 2), -9999.0, dtype="float32")
        report = inspect_file.describe(_write_raster(tmp_path / "empty.tif", values))
        assert report["cells_with_data"] == 0
        assert report["min"] is None

    def test_raster_without_nodata_says_so(self, tmp_path):
        """A null nodata warns that missing cells were counted as data."""
        path = tmp_path / "masked.tif"
        dataset = Dataset.from_array(
            np.zeros((2, 2), dtype="float32"),
            no_data_value=None,
            geo_ref=GeoReference(top_left_corner=(0, 1), cell_size=0.5, epsg=4326),
        )
        dataset.io.to_file(str(path))
        report = inspect_file.describe(path)
        assert report["nodata"] is None
        assert report["cells_with_data"] == 4

    def test_features_without_geometry_are_tolerated(self, tmp_path):
        """A missing geometry is left out of the types, and no box gives nulls."""
        feature = {"type": "Feature", "properties": {"id": 1}, "geometry": None}
        path = tmp_path / "no_geometry.geojson"
        path.write_text(
            json.dumps({"type": "FeatureCollection", "features": [feature]})
        )
        report = inspect_file.describe(path)
        assert (report["types"], report["features"]) == ([], 1)
        assert report["bbox"] == [None] * 4

    def test_table_reports_columns_and_rows(self, tmp_path):
        """A CSV result is described by its header and its row count."""
        path = tmp_path / "nao.csv"
        path.write_text("time,value\n2020-01,1.3\n2020-02,1.0\n")
        report = inspect_file.describe(path)
        assert (report["columns"], report["rows"]) == (["time", "value"], 2)

    def test_netcdf_reports_every_time_step(self, tmp_path, monkeypatch):
        """Dates come from whichever time axis the file has."""
        values = np.array([[280.0, 290.0]], dtype="float32")
        raster = _write_raster(tmp_path / "t.tif", values)
        path = tmp_path / "era5.nc"
        path.touch()
        monkeypatch.setattr(
            inspect_file.NetCDF, "read_file", lambda _path: _Era5File(raster)
        )
        report = inspect_file.describe(path)
        assert report["steps"] == 2
        assert (report["first"], report["last"]) == (
            "2022-06-01 00:00",
            "2022-06-01 06:00",
        )
        assert report["variables"]["t2m"]["max"] == 290.0


class TestMain:
    """The command line prints JSON lines and reports failures by exit code."""

    def test_one_bad_file_does_not_hide_the_others(self, capsys, tmp_path):
        """A good file is still reported, and the exit code is 1."""
        table = tmp_path / "table.xlsx"
        table.touch()
        good = str(_SAMPLES / "basin.geojson")
        assert inspect_file.main(["missing.tif", str(table), good]) == 1
        captured = capsys.readouterr()
        assert json.loads(captured.out)["file"] == good
        assert "file not found: missing.tif" in captured.err
        assert "cannot describe a .xlsx file" in captured.err

    def test_success_and_missing_arguments(self, capsys):
        """A readable file exits 0, and no file at all exits 1 with the usage."""
        assert inspect_file.main([str(_SAMPLES / "station.geojson")]) == 0
        assert inspect_file.main([]) == 1
        assert "usage:" in capsys.readouterr().err


class TestEvalChecks:
    """The eval cases recognise what the script prints for a downloaded file."""

    @pytest.mark.parametrize(
        "case", ["elevation-polygon", "gee-sentinel2", "sentinel2-no-login"]
    )
    @pytest.mark.parametrize(("value", "seen"), [(7.0, True), (-9999.0, False)])
    def test_raster_needs_data(self, case, value, seen, tmp_path, capsys):
        """A GeoTIFF counts as checked only when it holds data."""
        values = np.full((2, 2), value, dtype="float32")
        inspect_file.main([str(_write_raster(tmp_path / "tile.tif", values))])
        assert _is_seen(case, capsys.readouterr().out) is seen

    def test_netcdf(self, tmp_path, monkeypatch, capsys):
        """The counts of a NetCDF file sit one level deeper, and are still found."""
        raster = _write_raster(tmp_path / "t.tif", np.ones((2, 2), dtype="float32"))
        path = tmp_path / "era5.nc"
        path.touch()
        monkeypatch.setattr(
            inspect_file.NetCDF, "read_file", lambda _path: _Era5File(raster)
        )
        inspect_file.main([str(path)])
        assert _is_seen("era5-temperature", capsys.readouterr().out)

    def test_vector_and_guide(self, capsys):
        """Features are found, and the words of the guide alone are not enough."""
        inspect_file.main([str(_SAMPLES / "station.geojson")])
        assert _is_seen("earthquakes-japan", capsys.readouterr().out)
        guide = _SCRIPT.parents[1] / "SKILL.md"
        assert not _is_seen("elevation-polygon", guide.read_text(encoding="utf-8"))


_GRID = {"cells": 4, "cells_with_data": 4, "nodata": -9999.0, "min": 1.0, "max": 2.0}


@pytest.mark.parametrize(
    ("details", "expected"),
    [
        (_GRID, []),
        ({**_GRID, "cells_with_data": 0, "min": None}, ["no data at all"]),
        ({**_GRID, "nodata": None}, ["does not mark missing cells"]),
        ({**_GRID, "max": 1.0}, ["the same value, 1.0"]),
        (
            {"variables": {"t2m": {**_GRID, "nodata": None, "min": 0.0, "max": 0.0}}},
            ["`t2m` does not mark", "`t2m` has the same value"],
        ),
        ({"crs": None, "types": ["Polygon"], "features": 1}, ["names no CRS"]),
        ({"crs": "EPSG:4326", "types": [], "features": 0}, ["is empty"]),
        ({"columns": ["a"], "rows": 0}, ["is empty"]),
        ({"columns": ["a"], "rows": 3}, []),
    ],
)
def test_what_looks_wrong_is_a_warning(details, expected):
    """An empty file, missing cells that are not marked and a missing CRS each give a warning."""
    found = inspect_file.find_warnings(details)
    assert len(found) == len(expected)
    assert all(part in text for part, text in zip(expected, found, strict=True))


def test_the_warnings_are_in_the_output(tmp_path):
    """A raster without any data is reported as such by the script."""
    path = _write_raster(tmp_path / "empty.tif", np.full((3, 3), -9999.0))
    assert "no data at all" in inspect_file.describe(path)["warnings"][0]


def test_the_unit_of_a_file_is_shown():
    """The unit that a NetCDF file names is in the output, so nobody has to guess it."""
    details = inspect_file.describe(_SAMPLES / "daily_rain.nc")
    assert details["variables"]["precipitation"]["unit"] == "mm day-1"
    assert details["warnings"] == []
