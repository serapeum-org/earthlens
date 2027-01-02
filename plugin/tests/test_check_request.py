"""Tests for the script that checks a request before a download."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import shutil
import subprocess
import sys
import venv
from pathlib import Path

import pytest

from earthlens.core import EarthLens

_PLUGIN = Path(__file__).resolve().parents[1]
_SCRIPT = _PLUGIN / "scripts" / "check_request.py"
_BASIN = _PLUGIN / "evals" / "files" / "basin.geojson"
_SPEC = importlib.util.spec_from_file_location("check_request", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
check = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check)

_LOGIN_NAMES = [
    name
    for login in check.FACTS["logins"].values()
    for group in login["variables"]
    for name in group
]
_NO_ENVIRONMENT = {"kind": "none", "folder": None, "python": None}


@pytest.fixture(autouse=True)
def clean_environment(tmp_path, monkeypatch):
    """Hide the environments, programs and logins of this computer."""
    for name in ("VIRTUAL_ENV", "CONDA_PREFIX", "CONDA_DEFAULT_ENV", *_LOGIN_NAMES):
        monkeypatch.delenv(name, raising=False)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    monkeypatch.setattr(check.shutil, "which", lambda *_, **__: None)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Return an empty project folder that is the working directory."""
    folder = tmp_path / "project"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


def _add_python(folder):
    """Put an empty file where the Python of an environment would be."""
    (folder / "bin").mkdir(parents=True)
    (folder / "bin" / "python").touch()
    return folder


def _request(*arguments):
    """Return the report for some arguments, checked in this Python."""
    request = check.parse(list(arguments))
    return check.collect(check.check_request(request, list(arguments[1:])))


@pytest.mark.parametrize(
    ("files", "kind", "command"),
    [
        (["uv.lock", ".venv"], "uv", "uv add --upgrade-package earthlens earthlens"),
        (["uv.lock"], "uv", "uv add --upgrade-package earthlens earthlens"),
        (["pixi.toml"], "pixi", "pixi add python && pixi add --pypi earthlens"),
        ([".venv"], "venv", "-m pip install --upgrade earthlens"),
        (["venv"], "venv", "-m pip install --upgrade earthlens"),
        ([], "none", "python3 -m venv .venv && "),
    ],
)
def test_the_environment_of_the_project_is_found(project, files, kind, command):
    """The files of a project come before its folders, and decide how earthlens is installed."""
    for name in files:
        _add_python(project / name) if "venv" in name else (project / name).touch()
    found = check.find_environment(project)
    assert found["kind"] == kind
    assert (found["python"] is not None) == any("venv" in name for name in files)
    assert command in check.install_command(found)


def test_a_project_is_found_from_a_folder_below_it(project):
    """The lock file of uv is also found when the work happens in a subfolder."""
    (project / "uv.lock").touch()
    (project / "analysis").mkdir()
    assert check.find_environment(project / "analysis")["kind"] == "uv"


def test_an_active_environment_is_used_but_not_the_base_of_conda(project, monkeypatch):
    """An active environment counts, and the `base` of conda does not."""
    folder = _add_python(project.parent / "conda")
    monkeypatch.setenv("CONDA_PREFIX", str(folder))
    assert check.find_environment(project)["folder"] == folder
    monkeypatch.setenv("CONDA_DEFAULT_ENV", "base")
    assert check.find_environment(project)["kind"] == "none"


def test_the_install_command_names_the_extra_and_uses_uv(project, monkeypatch):
    """With uv on the computer, its command is used, for the folder that was found."""
    monkeypatch.setattr(check.shutil, "which", lambda name, **_: name == "uv" or None)
    _add_python(project / "venv")
    command = check.install_command(check.find_environment(project), "ecmwf")
    folder = (project / "venv").as_posix()
    assert command.startswith(f"uv pip install --python {check.shlex.quote(folder)} ")
    assert command.endswith('"earthlens[ecmwf]"')


@pytest.mark.parametrize(
    ("version", "part", "text"),
    [
        (None, "fix", "not installed"),
        ("0.30.0", "fix", "too old"),
        ("0.36.0", "ask", "older than this plugin"),
        ("99.0.0", None, ""),
    ],
)
def test_the_version_of_earthlens_is_checked(monkeypatch, version, part, text):
    """A missing or very old earthlens has to be solved, and an older one is a question."""
    monkeypatch.setattr(importlib.metadata, "version", lambda _: _version(version))
    found = check.check_earthlens(_NO_ENVIRONMENT)
    assert [name for name in ("fix", "ask") if found[name]] == ([part] if part else [])
    assert not part or text in found[part][0]


def test_an_old_python_is_reported(monkeypatch):
    """A Python that earthlens does not support has to be replaced, unless uv brings a new one."""
    monkeypatch.setattr(check.sys, "version_info", (3, 9, 6))
    found = check.check_earthlens(_NO_ENVIRONMENT)
    assert "needs 3.11.5 or newer" in found["fix"][0]
    monkeypatch.setattr(check.shutil, "which", lambda name, **_: name == "uv" or None)
    monkeypatch.setattr(importlib.metadata, "version", lambda _: _version(None))
    found = check.check_earthlens(_NO_ENVIRONMENT)
    assert "uv venv --python 3.12" in found["fix"][0]


def _version(version):
    """Return a version, or fail the way Python does for a missing package."""
    if version is None:
        raise importlib.metadata.PackageNotFoundError("earthlens")
    return version


def test_every_source_has_a_name_that_works_in_python():
    """The script knows every source, and gives a name that the Python function accepts."""
    sources = check.load_sources()
    assert len(sources) >= 60
    for source in sources:
        found = check.check_source(source, _NO_ENVIRONMENT)
        assert found["python_name"] in EarthLens.DataSources, source


def test_a_wrong_source_gets_close_names():
    """A typing error in a source is answered with the names that are close."""
    report = _request("ecmfw")
    assert not report["ready"]
    assert "Close names: ecmwf" in report["fix"][0]


def test_a_missing_extra_is_found(monkeypatch):
    """When a package of the extra is not installed, the fix has the command for it."""
    installed = importlib.metadata.version
    monkeypatch.setattr(
        importlib.metadata,
        "version",
        lambda name: _version(None if name == "cdsapi" else installed(name)),
    )
    found = check.check_source("ecmwf", _NO_ENVIRONMENT)
    assert found["extra"] == {"name": "ecmwf", "installed": False}
    assert "(cdsapi)" in found["fix"][0]
    assert '"earthlens[ecmwf]"' in found["fix"][0]


@pytest.mark.parametrize(
    ("source", "dataset", "needed"),
    [
        ("chc", "global-daily", False),
        ("ecmwf", "reanalysis-era5-land", True),
        ("emdat", "gdis:points", True),
        ("emdat", "emdat:events", False),
        ("emdat", "", "only for gdis:*"),
        ("stac", "earth-search/sentinel-2-l2a", False),
        ("stac", "cdse/sentinel-2-l2a", True),
    ],
)
def test_who_needs_a_login(source, dataset, needed):
    """Some sources need a login always, and some only for a few of their datasets."""
    assert check.check_login(source, dataset)["needed"] == needed


def test_a_login_is_found_without_showing_it(tmp_path, monkeypatch):
    """A login counts as a file or as variables, and its value is never in the report."""
    missing = check.check_login("ecmwf", "")
    assert missing["found"] is False
    assert "examples/authentication" in missing["fix"][0]
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / ".cdsapirc").write_text("key: secret-1", encoding="utf-8")
    monkeypatch.setenv("FIRMS_MAP_KEY", "secret-2")
    found = [check.check_login(name, "") for name in ("ecmwf", "firms")]
    assert [login["found"] for login in found] == [True, True]
    assert "secret" not in json.dumps(found)


def test_a_login_with_several_ways_is_a_warning():
    """When the login of a source cannot be checked, the user is told, and can go on."""
    login = check.check_login("openeo", "")
    assert (login["found"], login["fix"]) == (None, [])
    assert "more than one way" in login["warnings"][0]


def test_the_record_of_a_large_dataset_is_short():
    """Of the 262 variables of ERA5, only the ones with the word are shown, and not all of them."""
    report = _request(
        "ecmwf", "-d", "reanalysis-era5-single-levels", "-v", "temperature"
    )
    assert report["fix"][0].startswith("The login for ecmwf is missing")
    record = check.check_dataset(
        "ecmwf", "reanalysis-era5-single-levels", ["temperature"]
    )
    assert record["variables"]["2m-temperature"] == "K"
    assert len(record["variables"]) == check.MANY
    assert record["variables_in_total"] > 200
    assert len(json.dumps(record)) < 2500


def test_it_says_how_to_read_the_values():
    """The scale of an image and the classes of a map are shown for the band that was named."""
    image = check.check_dataset("gee", "COPERNICUS/S2_SR_HARMONIZED", ["B4"])
    assert image["how_to_read"]["B4"]["scale"] == 0.0001
    cover = check.check_dataset("gee", "MODIS/061/MCD12Q1", ["LC_Type1"])
    assert cover["how_to_read"]["LC_Type1"]["classes"]["12"] == "Croplands"
    assert len(json.dumps(cover)) < 3000


def test_a_wrong_dataset_gets_a_suggestion():
    """The answer of earthlens to a typing error is passed on."""
    report = _request("chc", "-d", "globl-daily")
    assert "Did you mean 'global-daily'" in report["fix"][0]


def test_a_complete_request_is_ready(project):
    """A good request has its area, size and warnings, and the command that downloads it."""
    shutil.copy(_BASIN, project)
    period = ["--start", "2022-06-01", "--end", "2022-06-30"]
    where = ["--aoi", "basin.geojson", "--out", "data/rain"]
    report = _request(
        "chc", "-d", "global-daily", "-v", "precipitation", *period, *where
    )
    assert (report["ready"], report["fix"], report["ask"]) == (True, [], [])
    assert report["area"]["crs"] == "EPSG:4326"
    assert report["size"]["bytes"] == 90_000_000
    assert report["command"].startswith("earthlens download chc -d global-daily")
    assert report["command"].endswith("--out data/rain --json")
    assert len(json.dumps(report)) < 4000
    assert not (project / "data").exists()


def test_a_request_outside_the_dataset_is_a_question():
    """Dates and latitudes that the dataset does not have are both asked about."""
    report = _request(
        "chc",
        *("-d", "global-daily", "-v", "precipitation", "--aoi=5,50,8,56"),
        *("--start", "1975-06-01", "--end", "1975-06-30"),
    )
    assert not report["ready"]
    assert not report["size"]["large"]
    assert "covers 1981-01-01 to now" in report["ask"][0]
    assert "-50.0 to 50.0 degrees latitude" in report["ask"][1]


def test_a_large_download_is_a_question():
    """Above 1 GB the user has to agree."""
    small, large = ({"bytes": size, "basis": "x"} for size in (None, 14_244_000_000))
    assert check.ask_about_size(small) == []
    assert "about 14.2 GB" in check.ask_about_size(large)[0]


@pytest.mark.parametrize(
    ("dataset", "steps"),
    [
        ("reanalysis-era5-land", 120),
        ("derived-era5-land-daily-statistics", 30),
        ("reanalysis-era5-land-monthly-means", 1),
    ],
)
def test_the_size_of_era5_follows_from_its_time_step(dataset, steps):
    """A month has 120, 30 or 1 steps, and each cell of a step takes 4 bytes."""
    request = check.parse(
        ["ecmwf", "-d", dataset, "--start", "2022-06-01", "--end", "2022-06-30"]
    )
    size = check.check_size(request, "ecmwf", {"spatial_resolution": 0.5}, [0, 0, 1, 1])
    assert size["bytes"] == 9 * steps * 4


@pytest.mark.parametrize(
    ("aoi", "expected"),
    [
        ("5,50,8,56", {"kind": "box", "bbox": [5.0, 50.0, 8.0, 56.0]}),
        ("5,50", {"kind": "point"}),
        (str(_BASIN), {"kind": "polygon", "crs": "EPSG:4326"}),
        ("nope.geojson", {"fix": ["The location file nope.geojson does not exist."]}),
    ],
)
def test_an_area_is_described(aoi, expected):
    """A box, a point and a file are told apart, and a missing file is a problem."""
    found = check.check_area(aoi)
    assert {key: found[key] for key in expected} == expected


@pytest.mark.parametrize(
    ("arguments", "kind", "west", "expected"),
    [
        ("ecmwf -d reanalysis-era5-land -v 2m-temperature", "box", 5, ["four-steps"]),
        (
            "ecmwf -d reanalysis-era5-land -v total-precipitation",
            "box",
            5,
            ["four-steps", "no-totals"],
        ),
        (
            "ecmwf -d reanalysis-era5-land-monthly-means -v total-precipitation",
            "box",
            5,
            ["monthly-is-per-day"],
        ),
        ("gee -d A -v B4", "box", 5, ["missing-cells-are-zero"]),
        ("gee -d A -v B4 --option nodata=-9999", "box", 5, []),
        ("cmip6 -v tas", "box", 5, []),
        ("cmip6 -v tas", "box", -5, ["west-of-zero"]),
        ("worldpop -d A", "box", 5, ["worldpop-box"]),
        ("worldpop -d A", "polygon", 5, []),
        ("osm -v roads", "polygon", 5, ["box-of-the-polygon"]),
        ("chc -d global-daily", "polygon", 5, []),
    ],
)
def test_only_the_fitting_warnings_are_shown(arguments, kind, west, expected):
    """A warning depends on the source, dataset, variable, option and area of the request."""
    request = check.parse(arguments.split())
    area = {"kind": kind, "bbox": [west, 0, 9, 1]}
    shown = check.find_warnings(request, request.source, area)
    ids = {warning["text"]: warning["id"] for warning in check.FACTS["warnings"]}
    found = [ids[text] for text in shown]
    assert len(found) == len(expected)
    assert all(name.endswith(end) for name, end in zip(found, expected, strict=True))


def test_a_dataset_in_the_wrong_place_is_found():
    """Some sources take the dataset as a variable or an option, and the fix says so."""
    assert "use -v clay, without -d" in _request("soilgrids", "-d", "clay")["fix"][0]
    assert "in --option" in _request("aqueduct", "-d", "riverine")["fix"][0]


def test_every_setup_page_exists():
    """The page that explains a login is a page of the documentation."""
    docs = _PLUGIN.parent / "docs"
    for source, login in check.FACTS["logins"].items():
        page = login["setup"].split("/latest/")[1].rstrip("/")
        assert (docs / f"{page}.md").is_file() or (docs / page).is_dir(), source


def test_a_dataset_in_the_variable_is_looked_up():
    """For a source that takes its dataset as the variable, the record is shown if there is one."""
    report = _request("climate_indices", "-v", "oni")
    assert report["fix"] == []
    assert "Oceanic" in json.dumps(report["dataset"])
    assert "dataset" not in _request("obis", "-v", "species:Mola mola")


def test_an_error_of_earthlens_is_one_line(monkeypatch):
    """When earthlens stops with an error of Python, the report has its message and no traceback."""
    monkeypatch.setattr(check, "dataset_flag", lambda *_: [])
    report = _request(
        "climate_indices", "-d", "oni", "-v", "oni", "--start", "2023-01-01"
    )
    assert report["fix"][0].startswith(
        "TypeError: ClimateIndices `variables` must be a list"
    )
    assert len(json.dumps(report)) < 2000


def test_the_facts_name_real_sources():
    """Every source and every dataset pattern in the facts exists."""
    facts, sources = check.FACTS, set(check.load_sources())
    named = {
        *facts["logins"],
        *facts["sizes"],
        *facts["cut_to_shape"],
        *facts["not_cut"],
    }
    for warning in facts["warnings"]:
        named.update(warning.get("sources", []), warning.get("not_sources", []))
    for group in facts["dataset_goes_in"].values():
        named.update(group)
    assert named <= sources
    ids = [warning["id"] for warning in facts["warnings"]]
    assert len(ids) == len(set(ids))


def test_the_flags_of_a_download_are_accepted(monkeypatch, capsys):
    """A download command can be checked as it is, and its flags are not written twice."""
    monkeypatch.setattr(check, "find_environment", lambda _: _NO_ENVIRONMENT)
    day = ["--start", "2022-06-01", "--end", "2022-06-01", "--aoi=5,40,6,41"]
    words = ["chc", "-d", "global-daily", "-v", "precipitation", *day, "--json"]
    assert check.main(words) == 0
    command = json.loads(capsys.readouterr().out)["command"]
    assert command.count("--json") == 1
    assert check.main([*words, "--nope"]) == 0
    assert "--nope" in json.loads(capsys.readouterr().out)["fix"][0]


def test_it_starts_again_in_the_python_of_the_project(project):
    """Started with any Python, it checks the one of the project, which has no earthlens here."""
    venv.create(project / ".venv", with_pip=False)
    run = subprocess.run(
        [sys.executable, str(_SCRIPT), "chc", "-d", "global-daily"],
        capture_output=True,
        text=True,
        check=True,
    )
    report = json.loads(run.stdout)
    assert report["earthlens"]["version"] is None
    assert ".venv" in report["earthlens"]["python"]
    assert report["fix"][0].startswith("earthlens is not installed here.")
