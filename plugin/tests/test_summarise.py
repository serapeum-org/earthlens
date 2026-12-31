"""Tests for the script of the skill that summarises downloaded data."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd
import psutil
import pytest
from pyramids.dataset import Dataset, GeoReference
from pyramids.netcdf import ExtraDimensions, NetCDF

_PLUGIN = Path(__file__).resolve().parents[1]
_SCRIPT = _PLUGIN / "skills" / "summarise-data" / "scripts" / "summarise.py"
_GRID = GeoReference(top_left_corner=(-75.5, 4.7), cell_size=0.1, epsg=4326)
_MISSING = -9999.0

_spec = importlib.util.spec_from_file_location("plugin_summarise", _SCRIPT)
summarise = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(summarise)


def _write_day(folder: Path, day: str, values: list[list[float]], grid=_GRID) -> str:
    """Write one daily GeoTIFF named the way earthlens names them."""
    path = folder / f"rain_{day}.tif"
    array = np.array(values, dtype="float32")
    Dataset.from_array(array, no_data_value=_MISSING, geo_ref=grid).io.to_file(
        str(path)
    )
    return str(path)


def _write_netcdf(
    path: Path, hours: list[int], units: str | None, axis: str = "time"
) -> str:
    """Write a 2 x 2 NetCDF whose step number is its value in every cell."""
    steps = np.arange(len(hours), dtype="float32")[:, None, None] * np.ones((1, 2, 2))
    attrs = {axis: {"units": units, "calendar": "standard"}} if units else None
    cube = NetCDF.from_array(
        steps.astype("float32"),
        geo_ref=_GRID,
        variable_name="t2m",
        no_data_value=_MISSING,
        dims=ExtraDimensions(name=axis, values=hours, attrs=attrs),
    )
    cube.to_file(str(path))
    return str(path)


def _run(capsys, *arguments: str) -> tuple[int, list[dict], str]:
    """Run the script and return its exit code, its rows and its error text."""
    code = summarise.main([str(argument) for argument in arguments])
    captured = capsys.readouterr()
    return code, [json.loads(line) for line in captured.out.splitlines()], captured.err


def _cells(path: str) -> list:
    """Return the cells of a raster, with None where data is missing."""
    return Dataset.read_file(path).io.read_array(masked=True).tolist()


def _steps(first: str, last: str, days: list[int]) -> pd.DatetimeIndex:
    """Return the given days of every month between two months."""
    months = pd.date_range(first, last, freq="MS")
    offsets = [pd.Timedelta(days=day - 1) for day in days]
    return pd.DatetimeIndex([month + offset for month in months for offset in offsets])


def _restarting(length: str) -> pd.DatetimeIndex:
    """Return steps that start again on every 1 January, as the ones of MODIS do."""
    years = [
        pd.date_range(f"{year}-01-01", f"{year}-12-31", freq=length).to_series()
        for year in (2022, 2023, 2024)
    ]
    return pd.DatetimeIndex(pd.concat(years))


_SERIES = {
    "6 hours": pd.date_range("2023-02-01", "2023-03-31 18:00", freq="6h"),
    "1 day": pd.date_range("2023-01-01", "2024-03-31"),
    "5 days": _steps("2022-01", "2024-12", [1, 6, 11, 16, 21, 26]),
    "8 days": _restarting("8D"),
    "10 days": _steps("2022-01", "2024-12", [1, 11, 21]),
    "16 days": _restarting("16D"),
}


class TestCovers:
    """Whether the steps of a period cover all of it."""

    @pytest.mark.parametrize("name", _SERIES)
    def test_every_month_is_complete_until_any_step_is_missing(self, name):
        """Each month of a full series is complete, and no missing step goes unnoticed."""
        times = _SERIES[name]
        months = times.to_period("M").to_timestamp()
        for label in months.unique():
            assert summarise.covers(times, label, "month"), label
        for position, label in enumerate(months):
            kept = times.delete(position)
            assert not summarise.covers(kept, label, "month"), times[position]

    @pytest.mark.parametrize(("length", "every"), [("MS", "month"), ("YS", "year")])
    def test_steps_as_long_as_the_period_prove_nothing(self, length, every):
        """Daily files of one day in each month have the same dates as monthly files."""
        times = pd.date_range("2020-01-01", periods=9, freq=length)
        assert not any(summarise.covers(times, label, every) for label in times)

    @pytest.mark.parametrize(
        ("days", "every"),
        [
            ([1, 11, 21], "month"),
            ([1, 11, 21], "year"),
            ([1, 6, 11, 16, 21, 26], "month"),
            ([1, 6, 11, 16, 21, 26], "year"),
            ([1], "season"),
            ([1], "year"),
        ],
    )
    def test_steps_that_follow_the_calendar_are_complete(self, days, every):
        """Ten-day, five-day and monthly steps are not equally long, and nothing is missing."""
        times = _steps("2021-12", "2023-11", days)
        periods = list(summarise.window_groups(times, summarise.PERIODS[every]))
        full = periods[1:-1] if every == "year" else periods
        assert full
        assert all(summarise.covers(times, label, every) for label, _ in full)

    @pytest.mark.parametrize("days", [[1, 11, 21], [1, 6, 11, 16, 21, 26], [1]])
    @pytest.mark.parametrize("missing", [0, 1, -1])
    def test_a_missing_step_is_noticed(self, days, missing):
        """The first, the second or the last step of a season is missing."""
        times = _steps("2021-12", "2023-11", days)
        for label, chosen in summarise.window_groups(times, "QS-DEC"):
            kept = times.delete(np.flatnonzero(chosen)[missing])
            assert not summarise.covers(kept, label, "season"), label

    @pytest.mark.parametrize("first", ["2022-03", "2022-06", "2022-09", "2022-12"])
    def test_three_months_make_a_season(self, first):
        """A series of only three monthly steps is one complete season."""
        times = pd.date_range(first, periods=3, freq="MS")
        assert summarise.covers(times, times[0], "season")

    def test_steps_at_noon_cover_their_day(self):
        """Daily values can be dated at noon instead of midnight."""
        times = pd.date_range("2022-06-01 12:00", periods=30)
        assert summarise.covers(times, pd.Timestamp("2022-06-01"), "month")

    def test_a_long_break_does_not_hide_a_missing_day(self):
        """Days of only the Junes of two years are still daily steps."""
        junes = [pd.date_range(f"{year}-06-01", periods=30) for year in (2021, 2022)]
        times = junes[0].append(junes[1].delete(14))
        assert summarise.covers(times, junes[0][0], "month")
        assert not summarise.covers(times, junes[1][0], "month")

    def test_one_day_of_each_year_is_not_a_month(self):
        """The names do not say that the files are daily, so one step proves nothing."""
        times = pd.DatetimeIndex(["2021-06-01", "2022-06-01"])
        assert not summarise.covers(times, times[0], "month")
        assert not summarise.covers(times, times[1], "month")

    def test_a_single_step_is_not_enough_to_tell(self):
        """Without a second step, nobody knows how long one step is."""
        times = pd.DatetimeIndex(["2022-06-01"])
        assert not summarise.covers(times, pd.Timestamp("2022-06-01"), "month")


@pytest.mark.parametrize(
    ("name", "date"),
    [
        ("global-daily_precipitation_2022.06.01", "2022-06-01"),
        ("earth-search_sentinel-2-l2a_red_2022-01-18_0", "2022-01-18"),
        ("COPERNICUS_S2_SR_HARMONIZED_B4_20220118", "2022-01-18"),
        ("LC08_L2SP_042011_20220118_20220123_02_T1_SR_B4", "2022-01-18"),
        ("global-monthly_precipitation_2022.01", "2022-01-01"),
        ("speibase-12_202211", "2022-11-01"),
        ("africa-6-hourly_precipitation_2022.06.01.18", "2022-06-01 18:00"),
        ("rain_20220601T1230", "2022-06-01 12:30"),
        ("S2A_MSIL2A_20220118T153611_N0301_20220118T185544", "2022-01-18 15:36"),
        ("JAXA_ALOS_PALSAR-2_StripMap_202401_HH_20240115", "2024-01-15"),
        ("rain_20220601_20220630", "2022-06-01"),
        ("etopo1_2019100m", None),
        ("rain", None),
    ],
)
def test_date_is_read_from_a_name(name, date):
    """Each way in which earthlens writes a date is read, down to the hour."""
    assert summarise.date_in(name) == (date and pd.Timestamp(date))


class TestDatedRasters:
    """Daily GeoTIFFs, one file per time step."""

    def test_monthly_sum_makes_one_file_per_month(self, tmp_path, capsys):
        """Each month adds up its own days, and says how many days it had."""
        days = ["2022.06.29", "2022.06.30", "2022.07.01"]
        files = [_write_day(tmp_path, day, [[1.0, 2.0]]) for day in days]
        code, rows, _ = _run(
            capsys, "--every", "month", "--how", "sum", "--out", tmp_path / "m", *files
        )
        assert code == 0
        assert [(row["period"], row["steps"]) for row in rows] == [
            ("2022-06-01", 2),
            ("2022-07-01", 1),
        ]
        assert _cells(rows[0]["file"]) == [[2.0, 4.0]]

    def test_result_keeps_the_grid(self, tmp_path, capsys):
        """The summary lies on the same cells as the files it was made from."""
        source = _write_day(tmp_path, "20220601", [[1.0, 2.0]])
        _, rows, _ = _run(
            capsys, "--every", "month", "--how", "mean", "--out", tmp_path / "m", source
        )
        before, after = Dataset.read_file(source), Dataset.read_file(rows[0]["file"])
        assert after.geotransform == pytest.approx(before.geotransform)
        assert after.epsg == before.epsg

    @pytest.mark.parametrize(
        ("how", "expected"), [("sum", None), ("mean", 3.0), ("max", 3.0)]
    )
    def test_a_missing_day_only_empties_a_sum(self, tmp_path, capsys, how, expected):
        """A total without one of its days would be too low, so it is left empty."""
        files = [
            _write_day(tmp_path, "20220601", [[3.0, 1.0]]),
            _write_day(tmp_path, "20220602", [[_MISSING, 1.0]]),
        ]
        _, rows, _ = _run(
            capsys, "--every", "month", "--how", how, "--out", tmp_path / "m", *files
        )
        assert _cells(rows[0]["file"])[0][0] == expected

    def test_an_incomplete_month_is_marked(self, tmp_path, capsys):
        """June with 30 days is complete, and July with one day is not."""
        june = [f"202206{day:02d}" for day in range(1, 31)]
        files = [_write_day(tmp_path, day, [[1.0]]) for day in [*june, "20220701"]]
        _, rows, _ = _run(
            capsys, "--every", "month", "--how", "sum", "--out", tmp_path / "m", *files
        )
        assert [row["complete"] for row in rows] == [True, False]
        assert _cells(rows[0]["file"]) == [[30.0]]

    def test_files_can_come_in_any_order(self, tmp_path, capsys):
        """A month is also complete when its last day is given first."""
        june = [f"202206{day:02d}" for day in range(30, 0, -1)]
        files = [_write_day(tmp_path, day, [[1.0]]) for day in june]
        arguments = ["--every", "month", "--how", "sum", "--out", tmp_path / "m"]
        _, rows, _ = _run(capsys, *arguments, *files)
        assert [(row["steps"], row["complete"]) for row in rows] == [(30, True)]

    @pytest.mark.parametrize(
        ("folder", "name"), [("rain", "*.tif"), ("rain [mm]", "rain_20220601.tif")]
    )
    def test_patterns_and_plain_names_are_found(self, tmp_path, capsys, folder, name):
        """A pattern is expanded, and a name with brackets is not taken for one."""
        (tmp_path / folder).mkdir()
        _write_day(tmp_path / folder, "20220601", [[1.0]])
        arguments = ["--every", "month", "--how", "sum", "--out", tmp_path / "m"]
        code, rows, _ = _run(capsys, *arguments, tmp_path / folder / name)
        assert (code, len(rows)) == (0, 1)

    def test_different_grids_are_refused(self, tmp_path, capsys):
        """Files of two areas cannot be added cell by cell."""
        other = GeoReference(top_left_corner=(10, 50), cell_size=0.1, epsg=4326)
        files = [
            _write_day(tmp_path, "20220601", [[1.0]]),
            _write_day(tmp_path, "20220602", [[1.0]], other),
        ]
        code, rows, error = _run(
            capsys, "--every", "month", "--how", "sum", "--out", tmp_path / "m", *files
        )
        assert (code, rows) == (1, [])
        assert "not on the same grid" in error

    def test_two_projections_are_refused(self, tmp_path, capsys):
        """Tiles of two UTM zones can have the same corner, but lie in other places."""
        files = [
            _write_day(
                tmp_path,
                day,
                [[1.0]],
                GeoReference(top_left_corner=(300000, 500040), cell_size=10, epsg=epsg),
            )
            for day, epsg in (("20220601", 32617), ("20220602", 32618))
        ]
        arguments = ["--every", "month", "--how", "mean", "--out", tmp_path / "m"]
        code, rows, error = _run(capsys, *arguments, *files)
        assert (code, rows) == (1, [])
        assert "not on the same grid" in error

    def test_a_name_without_a_date_is_refused(self, tmp_path, capsys):
        """A file whose day is unknown cannot be put in a period."""
        source = Path(_write_day(tmp_path, "20220601", [[1.0]]))
        nameless = str(source.rename(tmp_path / "rain.tif"))
        code, _, error = _run(
            capsys, "--every", "month", "--how", "sum", "--out", tmp_path, nameless
        )
        assert code == 1
        assert "no date in the name" in error

    def test_a_pattern_without_files_says_so(self, tmp_path, capsys):
        """A wrong folder is not reported as a missing date."""
        arguments = ["--every", "month", "--how", "sum", "--out", tmp_path / "m"]
        code, _, error = _run(capsys, *arguments, tmp_path / "chirps" / "*.tif")
        assert code == 1
        assert "no file matches" in error

    def test_a_date_in_the_dataset_name_stays_in_the_result(self, tmp_path, capsys):
        """The month belongs to the dataset, and the day to the file."""
        days = ["StripMap_202401_HH_20240115", "StripMap_202401_HH_20240215"]
        files = [_write_day(tmp_path, day, [[1.0]]) for day in days]
        arguments = ["--every", "month", "--how", "mean", "--out", tmp_path / "m"]
        _, rows, _ = _run(capsys, *arguments, *files)
        assert [Path(row["file"]).name for row in rows] == [
            "rain_StripMap_202401_HH_mean_month_20240101.tif",
            "rain_StripMap_202401_HH_mean_month_20240201.tif",
        ]

    def test_files_do_not_stay_open(self, tmp_path):
        """Years of daily files are more than a process may have open on Linux."""
        days = pd.date_range("2022-06-01", periods=60)
        files = [Path(_write_day(tmp_path, f"{d:%Y%m%d}", [[1.0]])) for d in days]
        process = psutil.Process()
        before = process.num_handles() if psutil.WINDOWS else process.num_fds()
        series = summarise.read_rasters(files)
        cells = [summarise.filled(*layer) for layer in series.layers]
        after = process.num_handles() if psutil.WINDOWS else process.num_fds()
        assert len(cells) == 60
        assert after - before < 30

    def test_two_files_of_one_day_are_refused(self, tmp_path, capsys):
        """Files of two variables would otherwise be added to each other."""
        rain = _write_day(tmp_path, "20220601", [[1.0]])
        (tmp_path / "warm").mkdir()
        warm = _write_day(tmp_path / "warm", "20220601", [[290.0]])
        arguments = ["--every", "month", "--how", "sum", "--out", tmp_path / "m"]
        code, rows, error = _run(capsys, *arguments, rain, warm)
        assert (code, rows) == (1, [])
        assert "two files for 2022-06-01" in error

    def test_a_grid_without_a_code_keeps_its_projection(self, tmp_path, capsys):
        """A projection that has no EPSG code is carried over as its full text."""
        projection = "+proj=laea +lat_0=7.3 +lon_0=33.1 +datum=WGS84 +units=m"
        own = GeoReference(top_left_corner=(0, 0), cell_size=1000, epsg=projection)
        source = _write_day(tmp_path, "20220601", [[1.0, 2.0]], own)
        arguments = ["--every", "month", "--how", "mean", "--out", tmp_path / "m"]
        _, rows, _ = _run(capsys, *arguments, source)
        assert Dataset.read_file(source).epsg is None
        assert "Lambert_Azimuthal" in Dataset.read_file(rows[0]["file"]).crs


class TestNetcdf:
    """One NetCDF file with a time axis."""

    @pytest.mark.parametrize("axis", ["time", "valid_time"])
    def test_daily_mean_uses_the_dates_of_the_file(self, tmp_path, capsys, axis):
        """Four steps a day become one value a day, also with the time axis of ERA5."""
        hours = [0, 6, 12, 18, 24, 30, 36, 42]
        units = "hours since 2022-06-01"
        source = _write_netcdf(tmp_path / "t.nc", hours, units, axis)
        _, rows, _ = _run(
            capsys, "--every", "day", "--how", "mean", "--out", tmp_path / "d", source
        )
        assert [(row["period"], row["complete"]) for row in rows] == [
            ("2022-06-01", True),
            ("2022-06-02", True),
        ]
        assert _cells(rows[1]["file"]) == [[5.5, 5.5], [5.5, 5.5]]

    def test_lost_dates_can_be_given(self, tmp_path, capsys):
        """A file without readable dates needs its first date and its time step."""
        source = _write_netcdf(tmp_path / "t.nc", [0, 1, 2, 3], None)
        arguments = ["--every", "day", "--how", "max", "--out", tmp_path / "d", source]
        code, _, error = _run(capsys, *arguments)
        assert code == 1
        assert "--start" in error
        code, rows, _ = _run(
            capsys, "--start", "2022-06-01", "--step", "12h", *arguments
        )
        assert code == 0
        assert [row["period"] for row in rows] == ["2022-06-01", "2022-06-02"]

    def test_unknown_variable_names_the_real_ones(self, tmp_path, capsys):
        """A wrong variable is answered with the names in the file."""
        source = _write_netcdf(tmp_path / "t.nc", [0, 6], "hours since 2022-06-01")
        code, _, error = _run(
            capsys,
            *("--every", "day", "--how", "mean", "--variable", "tp"),
            *("--out", tmp_path / "d", source),
        )
        assert code == 1
        assert "t2m" in error

    def test_a_depth_dimension_is_refused(self, tmp_path, capsys):
        """Layers of several depths are not time steps, so they are not combined."""
        cube = NetCDF.from_array(
            np.ones((2, 3, 2, 2), dtype="float32"),
            geo_ref=_GRID,
            variable_name="so",
            dims=ExtraDimensions(
                dims=[("time", [0, 6]), ("depth", [1.0, 5.0, 10.0])],
                attrs={"time": {"units": "hours since 2022-06-01"}},
            ),
        )
        cube.to_file(str(tmp_path / "so.nc"))
        arguments = ["--every", "day", "--how", "mean", "--out", tmp_path / "d"]
        code, _, error = _run(capsys, *arguments, tmp_path / "so.nc")
        assert code == 1
        assert "such as depth" in error

    def test_only_one_netcdf_file_is_accepted(self, tmp_path, capsys):
        """Several NetCDF files are refused, also when their names have dates."""
        units = "hours since 2022-06-01"
        files = [
            _write_netcdf(tmp_path / f"t_2022060{day}.nc", [0, 6], units)
            for day in (1, 2)
        ]
        arguments = ["--every", "day", "--how", "mean", "--out", tmp_path / "d"]
        code, rows, error = _run(capsys, *arguments, *files)
        assert (code, rows) == (1, [])
        assert "one NetCDF file at a time" in error

    def test_steps_stored_as_variables_need_their_dates(self, tmp_path, capsys):
        """A `cmip6` file has one variable per month, called Band1, Band2 and so on."""
        months = Dataset.from_array(
            np.arange(1.0, 25.0, dtype="float32")[:, None, None] * np.ones((1, 2, 2)),
            geo_ref=_GRID,
            no_data_value=_MISSING,
        )
        months.io.to_file(str(tmp_path / "tas.nc"))
        arguments = ["--every", "year", "--how", "mean", "--out", tmp_path / "y"]
        code, _, error = _run(capsys, *arguments, tmp_path / "tas.nc")
        assert code == 1
        assert "--start" in error
        dates = ["--start", "2050-01-01", "--step", "MS"]
        _, rows, _ = _run(capsys, *arguments, *dates, tmp_path / "tas.nc")
        assert [(row["steps"], row["complete"]) for row in rows] == [(12, True)] * 2
        assert [_cells(row["file"])[0][0] for row in rows] == [6.5, 18.5]
        assert Path(rows[0]["file"]).name == "tas_mean_year_20500101.tif"

    def test_a_start_in_the_month_does_not_skip_it(self, tmp_path, capsys):
        """Monthly climate data is often dated in the middle of the month."""
        source = _write_netcdf(tmp_path / "t.nc", [0, 1, 2], None)
        arguments = ["--every", "month", "--how", "mean", "--out", tmp_path / "m"]
        dates = ["--start", "2050-01-16", "--step", "MS"]
        _, rows, _ = _run(capsys, *arguments, *dates, source)
        assert [row["period"] for row in rows] == [
            "2050-01-01",
            "2050-02-01",
            "2050-03-01",
        ]

    def test_a_file_with_one_unnamed_step_keeps_its_name(self, tmp_path, capsys):
        """Two such files would otherwise write the same result."""
        source = _write_day(tmp_path, "20500101", [[1.0]])
        Dataset.read_file(source).io.to_file(str(tmp_path / "tas.nc"))
        arguments = ["--every", "month", "--how", "mean", "--out", tmp_path / "m"]
        dates = ["--start", "2050-01", "--step", "MS"]
        _, rows, _ = _run(capsys, *arguments, *dates, tmp_path / "tas.nc")
        assert Path(rows[0]["file"]).name == "tas_mean_month_20500101.tif"

    def test_a_step_that_does_not_start_there_is_refused(self, tmp_path, capsys):
        """Weeks begin on Sunday for pandas, which would move the dates silently."""
        source = _write_netcdf(tmp_path / "t.nc", [0, 1, 2], None)
        arguments = ["--every", "month", "--how", "mean", "--out", tmp_path / "m"]
        dates = ["--start", "2022-06-01", "--step", "W"]
        code, rows, error = _run(capsys, *arguments, *dates, source)
        assert (code, rows) == (1, [])
        assert "such as 7D" in error
