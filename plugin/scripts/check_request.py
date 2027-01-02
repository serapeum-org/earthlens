"""Check a request for data before anything is downloaded, and print one JSON object.

It takes the same arguments as `earthlens download`, and finds the Python of the project by itself:

    python check_request.py                                     only earthlens
    python check_request.py ecmwf                               also the extra and the login of a source
    python check_request.py ecmwf -d reanalysis-era5-land -v temperature        also the dataset
    python check_request.py chc -d global-daily -v precipitation \
        --start 2022-06-01 --end 2022-06-30 --aoi basin.geojson --out data/rain   the whole request

`fix` has to be solved first, `ask` needs an answer of the user, and `warnings` are for the user.
When `ready` is true, `command` is the download. Nothing is downloaded, and the value of a login is
never read: only whether its file or variable exists.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from datetime import date
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

PLUGIN = Path(__file__).resolve().parents[1]
FACTS = json.loads(Path(__file__).with_name("facts.json").read_text(encoding="utf-8"))

#: The oldest Python that earthlens runs on.
FIRST_PYTHON = (3, 11, 5)

#: The first earthlens with the `download` command.
FIRST_VERSION = (0, 36, 0)

#: A download above this size needs a yes from the user.
LARGE = 1_000_000_000

#: How many variables of a dataset are listed.
MANY = 12

#: For how many variables their scale and classes are shown as well.
FEW = 3

#: The fields of a catalog record that help to choose a dataset or to read its values.
USEFUL = frozenset(
    "title long_name display_name description cadence temporal_resolution spatial_resolution "
    "resolution resolution_m native_resolution start_date end_date extent temporal "
    "lat_boundaries lon_boundaries coverage data_period unit units scale_factor mapped_units "
    "depths default_reducer license license_note licence terms_note monthly retention_days".split()
)


def version_tuple(text: str) -> tuple[int, ...]:
    """Return the numbers at the start of a version, such as `(0, 38, 0)`."""
    return tuple(int(part) for part in re.findall(r"\d+", text)[:3])


def python_of(environment: Path) -> Path | None:
    """Return the Python in the folder of an environment, or `None` without one."""
    places = ("bin/python", "Scripts/python.exe", "python.exe")
    return next((environment / p for p in places if (environment / p).exists()), None)


def is_pixi(folder: Path) -> bool:
    """Return whether a folder is a pixi project."""
    project = folder / "pyproject.toml"
    text = project.read_text(encoding="utf-8") if project.is_file() else ""
    return (folder / "pixi.toml").is_file() or "[tool.pixi" in text


def find_environment(folder: Path) -> dict[str, Any]:
    """Return the environment that a project uses, without creating one.

    A `.venv` beside `uv.lock` belongs to uv, which removes what was installed into it
    directly. So the files of the project are looked at before its folders.

    Returns:
        `kind` is `uv`, `pixi`, `venv`, `active`, `path` or `none`. `python` is its Python, or
        `None` when the environment does not exist yet.
    """
    folders = [folder, *folder.parents]
    uv = next((f for f in folders if (f / "uv.lock").is_file()), None)
    pixi = next((f for f in folders if is_pixi(f)), None)
    conda = os.environ.get("CONDA_PREFIX", "")
    if os.environ.get("CONDA_DEFAULT_ENV") == "base":
        conda = ""
    active = [Path(p) for p in (os.environ.get("VIRTUAL_ENV", ""), conda) if p]
    program = shutil.which("earthlens")
    if uv:
        kind, places = "uv", [uv / ".venv", *active]
    elif pixi:
        kind, places = "pixi", [pixi / ".pixi" / "envs" / "default", *active]
    elif python_of(folder / ".venv") or python_of(folder / "venv"):
        kind, places = "venv", [folder / ".venv", folder / "venv"]
    elif active:
        kind, places = "active", active
    elif program:
        kind, places = "path", [Path(program).parent.parent, Path(program).parent]
    else:
        kind, places = "none", []
    found = next((p for p in places if python_of(p)), None)
    python = python_of(found) if found else None
    if python is None and program:
        beside = Path(program).parent
        python = next(
            (p for n in ("python", "python.exe") if (p := beside / n).exists()), None
        )
    return {"kind": kind, "folder": found, "python": python}


def install_command(environment: dict[str, Any], extra: str = "") -> str:
    """Return the command that installs or upgrades earthlens in an environment."""
    package = f'"earthlens[{extra}]"' if extra else "earthlens"
    kind, folder = environment["kind"], environment["folder"]
    target = folder.as_posix() if folder else ".venv"
    has_uv = shutil.which("uv") is not None
    if kind == "uv":
        active = "" if folder is None or folder.name == ".venv" else "--active "
        command = f"uv add {active}--upgrade-package earthlens {package}"
    elif kind == "pixi":
        command = f"pixi add --pypi {package}"
        if folder is None:
            command = f"pixi add python && {command}"
    elif folder is not None and has_uv:
        command = f"uv pip install --python {shlex.quote(target)} --upgrade {package}"
    elif environment["python"] is not None:
        python = shlex.quote(environment["python"].as_posix())
        command = f"{python} -m pip install --upgrade {package}"
    elif has_uv:
        command = f"uv venv --python 3.12 && uv pip install --python .venv --upgrade {package}"
    else:
        command = f"python3 -m venv .venv && .venv/bin/python -m pip install --upgrade {package}"
    return command


def check_earthlens(environment: dict[str, Any]) -> dict[str, Any]:
    """Return the version of earthlens in this Python, and what is wrong with it."""
    from importlib.metadata import PackageNotFoundError, version

    manifest = PLUGIN / ".claude-plugin" / "plugin.json"
    plugin = json.loads(manifest.read_text(encoding="utf-8"))["version"]
    try:
        installed: str | None = version("earthlens-core")
    except PackageNotFoundError:
        installed = None
        # Before it was split into packages, earthlens was one distribution.
        try:
            installed = version("earthlens")
        except PackageNotFoundError:
            pass
    result: dict[str, Any] = {
        "version": installed,
        "plugin": plugin,
        "fix": [],
        "ask": [],
    }
    command = install_command(environment)
    uv_brings_one = environment["python"] is None and shutil.which("uv") is not None
    if sys.version_info < FIRST_PYTHON and not uv_brings_one:
        result["fix"].append(
            f"This is Python {sys.version.split()[0]}, and earthlens needs "
            f"{'.'.join(map(str, FIRST_PYTHON))} or newer. Ask the user for a new "
            "environment. If they have no newer Python, uv brings its own: "
            "https://docs.astral.sh/uv/getting-started/installation/"
        )
    elif installed is None:
        result["fix"].append(
            f"earthlens is not installed here. Ask the user, then install it with: {command}"
        )
    elif version_tuple(installed) < FIRST_VERSION:
        result["fix"].append(
            f"earthlens {installed} is too old: it has no download command. "
            f"Ask the user, then upgrade it with: {command}"
        )
    elif version_tuple(installed) < version_tuple(plugin):
        result["ask"].append(
            f"earthlens {installed} is older than this plugin, {plugin}, so its guides may not "
            f"fit. Upgrade it with {command}, or go on?"
        )
    return result


def load_sources() -> dict[str, dict[str, Any]]:
    """Return every source by its name, without loading earthlens itself."""
    from importlib.metadata import entry_points

    sources: dict[str, dict[str, Any]] = {}
    for theme in entry_points(group="earthlens.backends"):
        for key, (module, _, extra, _) in theme.load().items():
            name = module.rsplit(".", 1)[-1]
            source = sources.setdefault(
                name, {"extra": "", "keys": [], "package": theme.dist.name}
            )
            source["keys"].append(key)
            source["extra"] = source["extra"] or extra
    return sources


def missing_packages(package: str, extra: str) -> list[str]:
    """Return the packages of an extra that are not installed."""
    from importlib.metadata import PackageNotFoundError, requires, version

    from packaging.requirements import Requirement

    missing: list[str] = []
    for requirement in map(Requirement, requires(package) or []):
        marker = requirement.marker
        if marker is None or marker.evaluate({"extra": ""}):
            continue
        if not marker.evaluate({"extra": extra}):
            continue
        try:
            version(requirement.name)
        except PackageNotFoundError:
            missing.append(requirement.name)
        else:
            for nested in requirement.extras:
                missing += missing_packages(requirement.name, nested)
    return missing


def check_source(name: str, environment: dict[str, Any]) -> dict[str, Any]:
    """Return the name of a source in Python, and whether its extra is installed."""
    from difflib import get_close_matches

    sources = load_sources()
    wanted = name.replace("-", "_")
    source = next(
        (s for s, d in sources.items() if wanted == s or name in d["keys"]), None
    )
    result: dict[str, Any] = {"name": source or name, "fix": []}
    if source is None:
        near = get_close_matches(wanted, sources, n=3, cutoff=0.5)
        hint = f" Close names: {', '.join(near)}." if near else ""
        result["fix"].append(f"earthlens has no source '{name}'.{hint}")
    else:
        details = sources[source]
        hyphens = source.replace("_", "-")
        keys = sorted(details["keys"])
        result["python_name"] = hyphens if hyphens in keys else keys[0]
        extra = details["extra"]
        missing = missing_packages(details["package"], extra) if extra else []
        if extra:
            result["extra"] = {"name": extra, "installed": not missing}
        if missing:
            result["fix"].append(
                f"The extra '{extra}' is not installed ({', '.join(missing[:3])}). Ask the "
                f"user, then install it with: {install_command(environment, extra)}"
            )
    return result


def check_login(source: str, dataset: str) -> dict[str, Any]:
    """Return whether a source needs a login, and whether one exists. Its value is not read."""
    facts = FACTS["logins"].get(source)
    only = facts.get("datasets") if facts else None
    result: dict[str, Any] = {"needed": False, "fix": [], "warnings": []}
    if facts and only and not dataset:
        result["needed"] = f"only for {', '.join(only)}"
    elif facts and (not only or any(fnmatch(dataset, pattern) for pattern in only)):
        groups = facts["variables"]
        files = [name for name in facts["files"] if Path(name).expanduser().exists()]
        set_variables = [g for g in groups if all(os.environ.get(v) for v in g)]
        result.update(needed=True, found=bool(files or set_variables))
        every = facts["files"] + [" and ".join(group) for group in groups]
        there = files + [" and ".join(group) for group in set_variables]
        result["where"] = there or every
        result.update({key: facts[key] for key in ("setup", "note") if key in facts})
        if not result["found"] and facts.get("other_ways"):
            result["found"] = None
            result["warnings"].append(
                f"{source} needs an account and has more than one way to log in, so the login "
                f"was not checked. The setup is here: {facts['setup']}"
            )
        elif not result["found"]:
            result["fix"].append(
                f"The login for {source} is missing. Only the user can set it up: "
                f"{facts['setup']}. Do not ask for the key."
            )
    return result


def run_earthlens(*arguments: str) -> tuple[int, str, str]:
    """Run an `earthlens` command in this process, and return its exit code and output."""
    import contextlib
    import io

    from loguru import logger

    from earthlens.cli.app import app

    logger.remove()
    output, errors = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        try:
            app(list(arguments), standalone_mode=True)
        except SystemExit as stop:
            code = int(stop.code or 0)
        except Exception as error:  # noqa: BLE001 - the report has room for one line, not a traceback
            code = 1
            print(f"{type(error).__name__}: {error}", file=sys.stderr)
    return code, output.getvalue(), errors.getvalue()


def last_line(text: str) -> str:
    """Return the last line of an error message, without the frame around it."""
    lines = [line.strip(" │|") for line in text.splitlines()]
    return next((line for line in reversed(lines) if re.search(r"\w", line)), "")[:400]


def shorten(record: dict[str, Any], words: list[str]) -> dict[str, Any]:
    """Return the useful fields of a catalog record, and only the variables that match a word.

    The record of an ERA5 dataset has 262 variables and 139,000 characters. Claude needs the
    name of one of them.
    """
    short: dict[str, Any] = {}
    for key, value in record.items():
        if value in (None, "", [], {}):
            continue
        if key in ("variables", "bands", "assets") and isinstance(value, (dict, list)):
            names = list(value)
            found = [
                n for n in names if any(w.lower() in str(n).lower() for w in words)
            ]
            listed = (found or names)[:MANY]
            details = value if isinstance(value, dict) else {}
            short[key] = {str(n): unit_of(details.get(n)) for n in listed}
            if len(names) > len(listed):
                short[f"{key}_in_total"] = len(names)
            meaning = {str(n): meaning_of(details.get(n)) for n in found[:FEW]}
            if len(found) <= FEW and any(meaning.values()):
                short["how_to_read"] = meaning
        elif key in USEFUL:
            short[key] = value[:200] if isinstance(value, str) else value
    return short


def unit_of(details: Any) -> str | None:
    """Return the unit in the record of a variable, or `None` without one."""
    return details.get("units") if isinstance(details, dict) else None


def meaning_of(details: Any) -> dict[str, Any]:
    """Return the scale, the offset and the classes of a variable, which say what its values mean."""
    found = details if isinstance(details, dict) else {}
    names = ("scale", "offset", "scale_factor", "add_offset")
    meaning = {name: found[name] for name in names if found.get(name) is not None}
    if isinstance(found.get("classes"), dict):
        meaning["classes"] = {
            code: str(text).split(":")[0][:50]
            for code, text in found["classes"].items()
        }
    return meaning


def check_coverage(
    request: argparse.Namespace, dataset: dict[str, Any], bbox: list[float] | None
) -> list[str]:
    """Return a question for each part of a request that the dataset does not cover."""
    extent = {**dataset, **dataset.get("extent", {})}
    times = dataset.get("temporal")
    times = times if isinstance(times, dict) else {}
    first = str(extent.get("start_date") or times.get("start") or "")[:10]
    last = str(extent.get("end_date") or times.get("end") or "")[:10]
    ask = []
    early = first and request.start and request.start[:10] < first
    late = last and request.end and request.end[:10] > last
    if early or late:
        ask.append(
            f"{request.dataset} covers {first or 'an unknown start'} to {last or 'now'}, and "
            f"the request is for {request.start} to {request.end}. Which dates, or another "
            "dataset?"
        )
    south, north = dataset.get("lat_boundaries") or (-90, 90)
    if extent.get("bbox"):
        _, south, _, north = extent["bbox"]
    if bbox and (bbox[1] < south or bbox[3] > north):
        ask.append(
            f"{request.dataset} covers {south} to {north} degrees latitude, and the area "
            f"reaches from {bbox[1]} to {bbox[3]}. Go on with the covered part, or take another "
            "dataset?"
        )
    return ask


def check_dataset(source: str, dataset: str, words: list[str]) -> dict[str, Any]:
    """Return the short record of a dataset, or why there is none."""
    code, output, errors = run_earthlens("datasets", "show", source, dataset, "--json")
    result: dict[str, Any] = {"fix": []}
    if code:
        result["fix"].append(last_line(errors or output))
    else:
        result.update(shorten(json.loads(output), words))
    return result


def check_area(aoi: str) -> dict[str, Any]:
    """Return the box, the CRS and the kind of an area: a polygon file, a box or a point."""
    result: dict[str, Any] = {"fix": [], "ask": []}
    path = Path(aoi)
    try:
        numbers = [float(part) for part in aoi.split(",")]
    except ValueError:
        numbers = []
    if numbers:
        result.update(kind="box" if len(numbers) == 4 else "point")
        if len(numbers) == 4:
            result["bbox"] = numbers
    elif not path.suffix:
        result["kind"] = "text"
    elif not path.is_file():
        result["fix"].append(f"The location file {aoi} does not exist.")
    else:
        sys.path.insert(0, str(PLUGIN / "skills" / "check-files" / "scripts"))
        from inspect_file import describe_vector

        try:
            found = describe_vector(path)
        except Exception as error:  # noqa: BLE001 - any unreadable file is the same problem
            result["fix"].append(
                f"The location file cannot be read: {last_line(str(error))}"
            )
        else:
            polygon = any("Polygon" in kind for kind in found["types"])
            result.update(kind="polygon" if polygon else "box", bbox=found["bbox"])
            result["crs"] = found["crs"]
            if found["crs"] is None:
                result["ask"].append(
                    "The location file names no CRS. Which one does it use?"
                )
    return result


def count_days(start: str | None, end: str | None) -> int:
    """Return the number of days of a request, or 0 when its dates are not complete."""
    try:
        first, last = (
            date.fromisoformat(str(start)[:10]),
            date.fromisoformat(str(end)[:10]),
        )
        days = (last - first).days + 1
    except ValueError:
        days = 0
    return days


def check_size(
    request: argparse.Namespace,
    source: str,
    dataset: dict[str, Any],
    bbox: list[float] | None,
) -> dict[str, Any]:
    """Return the size of a request in bytes, and where the number comes from.

    The source reports it, or it is worked out from the facts, or from the grid of ERA5.
    `bytes` is `None` when nobody can say.
    """
    facts = FACTS["sizes"].get(source, {})
    patterns = facts.get("datasets", ["*"])
    known = facts and any(
        fnmatch(request.dataset or "", pattern) for pattern in patterns
    )
    days = count_days(request.start, request.end)
    resolution = dataset.get("spatial_resolution")
    size: float | None = None
    basis = "unknown. For many time steps, download one first, look at its size and multiply"
    if known:
        size = facts.get("bytes") or days * facts["bytes_per_day"] or None
        basis = facts["basis"]
    elif source == "ecmwf" and bbox and days and isinstance(resolution, float):
        west, south, east, north = bbox
        cells = ((east - west) / resolution + 1) * ((north - south) / resolution + 1)
        steps = days * 4.0
        if "monthly" in request.dataset:
            steps = days / 30
        elif "daily" in request.dataset:
            steps = days
        size = cells * steps * 4 * max(1, len(request.variable))
        basis = "worked out: cells x time steps x 4 bytes"
    result: dict[str, Any] = {
        "bytes": int(size) if size else None,
        "basis": basis,
        "ask": [],
    }
    return result


def ask_about_size(size: dict[str, Any]) -> list[str]:
    """Return the question for a large download, or nothing for a small or unknown one."""
    large = (size["bytes"] or 0) > LARGE
    text = (
        f"This is about {(size['bytes'] or 0) / 1e9:.1f} GB ({size['basis']}). Go on, or take a "
        "shorter period, a smaller area or monthly data?"
    )
    return [text] if large else []


def find_warnings(
    request: argparse.Namespace, source: str, area: dict[str, Any]
) -> list[str]:
    """Return the text of every warning that fits the source, dataset, variable and area."""
    names = [request.dataset or "", *request.variable]
    west = (area.get("bbox") or [0])[0]
    options = {option.partition("=")[0] for option in request.option}
    return [
        warning["text"]
        for warning in FACTS["warnings"]
        if source in warning.get("sources", [source])
        and source not in warning.get("not_sources", [])
        and matches(names, warning.get("datasets"))
        and matches(request.variable, warning.get("variables"))
        and warning.get("unless_option") not in options
        and not (warning.get("box") and area.get("kind") != "box")
        and not (warning.get("polygon") and area.get("kind") != "polygon")
        and not (warning.get("west_of_zero") and west >= 0)
    ]


def matches(names: list[str], patterns: list[str] | None) -> bool:
    """Return whether a name fits one of the patterns. Without patterns, everything fits."""
    return not patterns or any(fnmatch(n, p) for n in names for p in patterns)


def dataset_flag(request: argparse.Namespace, source: str) -> list[str]:
    """Return how to name the dataset, when `-d` is the wrong place for this source."""
    places = FACTS["dataset_goes_in"]
    advice = []
    if request.dataset and source in places["variable"]:
        advice.append(
            f"{source} takes the dataset in -v: use -v {request.dataset}, without -d."
        )
    if request.dataset and source in places["option"]:
        advice.append(
            f"{source} takes the dataset in --option. Its guide has an example."
        )
    return advice


def program_name() -> str:
    """Return how to call `earthlens`: by its name when the shell finds the right one."""
    beside = shutil.which("earthlens", path=str(Path(sys.executable).parent))
    same = beside and shutil.which("earthlens") == beside
    return "earthlens" if same or not beside else Path(beside).as_posix()


def build_command(program: str, source: str, arguments: list[str]) -> str:
    """Return the download command, ready to run."""
    return shlex.join([program, "download", source, *arguments, "--json"])


def dry_run(source: str, arguments: list[str]) -> dict[str, Any]:
    """Return the report of `--dry-run`, or the problem that it found."""
    code, output, errors = run_earthlens(
        "download", source, *arguments, "--dry-run", "--json"
    )
    result: dict[str, Any] = {"fix": []}
    if code:
        result["fix"].append(last_line(errors or output))
    else:
        result.update(json.loads(output))
    return result


def parse(arguments: list[str]) -> argparse.Namespace:
    """Read the arguments, which are those of `earthlens download`.

    An option that is not known here stays in the command, and the dry run checks it.
    """
    parser = argparse.ArgumentParser(
        description="Check a request for data before anything is downloaded."
    )
    parser.add_argument("source", nargs="?", help="a source, such as chc or ecmwf")
    parser.add_argument("-d", "--dataset")
    parser.add_argument("-v", "--variable", action="append", default=[])
    parser.add_argument("-o", "--out")
    for name in ("--start", "--end", "--aoi", "--buffer", "--cadence"):
        parser.add_argument(name)
    parser.add_argument("--option", action="append", default=[], help="key=value")
    parser.add_argument("--in-environment", help=argparse.SUPPRESS)
    return parser.parse_known_args(arguments)[0]


def check_request(request: argparse.Namespace, arguments: list[str]) -> dict[str, Any]:
    """Check everything that the arguments name, in the Python that runs this.

    A later check is left out when an earlier one found something to fix, because its result
    would only be a second message about the same problem.
    """
    environment = find_environment(Path.cwd())
    report: dict[str, Any] = {"earthlens": check_earthlens(environment)}
    report["earthlens"]["program"] = program_name()
    report["earthlens"]["python"] = Path(sys.executable).as_posix()
    fix = report["earthlens"]["fix"]
    warnings: list[str] = []
    if request.source and not fix:
        report["source"] = check_source(request.source, environment)
        source = report["source"]["name"]
        if "python_name" in report["source"]:
            named = request.dataset or next(iter(request.variable), "")
            report["login"] = check_login(source, named)
            warnings += report["login"].pop("warnings")
            report["source"]["fix"] += dataset_flag(request, source)
        if request.aoi:
            report["area"] = check_area(request.aoi)
        ready = not any(part["fix"] for part in report.values())
        if ready and request.dataset:
            dataset = check_dataset(source, request.dataset, request.variable)
            box = report.get("area", {}).get("bbox")
            dataset["ask"] = check_coverage(request, dataset, box)
            report["dataset"] = dataset
            ready = not dataset["fix"]
        elif (
            ready
            and request.variable
            and source in FACTS["dataset_goes_in"]["variable"]
        ):
            # It can also be something that the catalog does not list, such as a species.
            found = check_dataset(source, request.variable[0], [])
            if not found.pop("fix"):
                report["dataset"] = found
        if ready and (request.start or request.aoi):
            plan = dry_run(source, arguments)
            area = report.setdefault("area", {"fix": [], "ask": []})
            area.setdefault("bbox", plan.get("bbox"))
            size = check_size(request, source, report.get("dataset", {}), area["bbox"])
            if plan.get("size_bytes") and source != "gee":
                size.update(bytes=plan["size_bytes"], basis="reported by the source")
            size["ask"] = ask_about_size(size)
            size["large"] = bool(size["ask"])
            report["size"] = {**size, "fix": plan["fix"]}
            if plan.get("products"):
                report["size"]["products"] = plan["products"]
            report["command"] = build_command(program_name(), source, arguments)
        warnings += find_warnings(request, source, report.get("area", {}))
    return {**report, "warnings": warnings}


def collect(report: dict[str, Any]) -> dict[str, Any]:
    """Move every problem and question to the top, where Claude sees them first."""
    parts = [part for part in report.values() if isinstance(part, dict)]
    fix = [text for part in parts for text in part.pop("fix", [])]
    ask = [text for part in parts for text in part.pop("ask", [])]
    ready = not fix and not ask
    if fix:
        report.pop("command", None)
    return {"ready": ready, "fix": fix, "ask": ask, **report}


def main(arguments: list[str]) -> int:
    """Start again in the Python of the project if this is another one, then check."""
    request = parse(arguments)
    python = find_environment(Path.cwd())["python"]
    if (
        request.in_environment is None
        and python
        and not python.samefile(sys.executable)
    ):
        command = [str(python), __file__, "--in-environment", "yes", *arguments]
        code = subprocess.run(command, check=False).returncode
    else:
        rest = arguments[2:] if request.in_environment else arguments[:]
        rest = [word for word in rest if word not in ("--json", "--dry-run")]
        if request.source:
            rest.remove(request.source)
        print(json.dumps(collect(check_request(request, rest)), ensure_ascii=False))
        code = 0
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
