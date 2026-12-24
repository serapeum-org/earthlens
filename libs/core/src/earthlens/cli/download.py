"""The `earthlens download` command — fetch one provider's data from the shell.

The companion to the read-only catalog commands: it parses the request,
resolves the source id, calls `earthlens.core.download`, writes any in-memory
(vector / tabular) result to `--out` as GeoJSON or CSV, and prints the written
paths. It holds no request logic of its own — every fetch decision stays in the
facade and the backends.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import typer
import yaml

from earthlens.cli.adapter import list_backends
from earthlens.cli.render import err_console
from earthlens.core import download as _download
from earthlens.earthlens import EarthLens


def _resolve_source(source: str) -> str:
    """Map a `providers list` id or alias to a facade `data_source` key.

    The `providers list` table prints each backend's subpackage id (`s3`,
    `usgs_water`), but several of those are not themselves facade keys — `s3`
    downloads as `amazon-s3`. A bare key or alias is used as-is; a provider id
    is mapped to its single facade key; a provider id that fronts several
    distinct sources (`risk_indicators` → `gfw` / `inform` / `thinkhazard`) is
    rejected so the caller picks one.

    Args:
        source: The id or alias typed on the command line.

    Returns:
        A key accepted by `EarthLens` / `earthlens.core.download`.

    Raises:
        typer.BadParameter: If `source` is unknown, or is a provider id that
            covers several sources (exit code 2, no traceback).
    """
    data_sources = EarthLens.DataSources
    if source in data_sources:
        return source
    backend = next((b for b in list_backends() if b.provider == source), None)
    if backend is None:
        raise typer.BadParameter(
            f"unknown source {source!r}; run `earthlens providers list` for the ids"
        )
    keys = [alias for alias in backend.aliases if alias in data_sources]
    if len(keys) == 1:
        return keys[0]
    listed = ", ".join(sorted(keys))
    raise typer.BadParameter(
        f"the id {source!r} covers several sources; pick one of: {listed}"
    )


def _parse_aoi(aoi: str | None) -> Any:
    """Parse the `--aoi` string into a bbox, a point, or a pass-through value.

    Four comma-separated numbers become a `[W, S, E, N]` bbox and two become a
    `(lon, lat)` point (pair with `--buffer`). Anything else — a file path or a
    WKT string — is returned unchanged for the facade's `resolve_aoi` to read.

    Args:
        aoi: The raw `--aoi` value, or `None` when the flag was omitted.

    Returns:
        A `list[float]` bbox, a `(lon, lat)` tuple, the original string, or
        `None`.
    """
    result: Any = aoi
    if aoi is not None:
        parts = [piece.strip() for piece in aoi.split(",")]
        try:
            numbers = [float(piece) for piece in parts]
        except ValueError:
            numbers = []
        if len(numbers) == 4:
            result = numbers
        elif len(numbers) == 2:
            result = (numbers[0], numbers[1])
    return result


def _parse_options(options: list[str]) -> dict[str, Any]:
    """Parse repeated `--option key=value` pairs, reading each value as YAML.

    Reading the value as a YAML scalar makes `scale=30` an integer, `cloud=0.2`
    a float and `strict=true` a bool, so a backend receives typed options.

    Args:
        options: The raw `key=value` strings from `--option`.

    Returns:
        A mapping of option name to parsed value.

    Raises:
        typer.BadParameter: If an entry has no `=` (exit code 2).
    """
    parsed: dict[str, Any] = {}
    for item in options:
        if "=" not in item:
            raise typer.BadParameter(f"--option must be key=value, got {item!r}")
        key, _, raw = item.partition("=")
        parsed[key.strip()] = yaml.safe_load(raw)
    return parsed


def _write_result(result: Any, source: str, out: Path | None) -> list[str]:
    """Return the written paths, writing an in-memory result to `--out`.

    A file-writing backend already returns `list[Path]`; a vector result
    (`FeatureCollection` / `GeoDataFrame`) is written as GeoJSON and a tabular
    `DataFrame` as CSV, so every run ends with files on disk.

    Args:
        result: The facade's return — a path list, a feature collection, a
            GeoDataFrame, or a DataFrame.
        source: The resolved source key, used to name a written file.
        out: The output directory, or `None` to write in the current directory.

    Returns:
        The absolute (or as-returned) output paths as strings.
    """
    if isinstance(result, list):
        return [str(path) for path in result]

    out_dir = Path(out) if out is not None else Path.cwd()
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = source.replace(":", "_")

    from pyramids.feature import FeatureCollection

    written: Path
    if isinstance(result, FeatureCollection):
        written = out_dir / f"{stem}.geojson"
        result.to_file(written)
        return [str(written)]
    try:
        import geopandas as gpd

        if isinstance(result, gpd.GeoDataFrame):
            written = out_dir / f"{stem}.geojson"
            result.to_file(written, driver="GeoJSON")
            return [str(written)]
    except ImportError:
        pass
    import pandas as pd

    if isinstance(result, pd.DataFrame):
        written = out_dir / f"{stem}.csv"
        result.to_csv(written, index=False)
        return [str(written)]
    # A backend that returns something else (never today) — report its repr so
    # the run still ends with a visible, honest result rather than silence.
    return [repr(result)]


def _extra_for(source: str) -> str:
    """Return the pip extra that installs `source`'s SDK, or `""` if none."""
    backend = next(
        (b for b in list_backends() if source in b.aliases or b.provider == source),
        None,
    )
    return backend.extra if backend is not None else ""


def download_command(
    source: str = typer.Argument(
        ..., help="Provider id or alias (see `earthlens providers list`)."
    ),
    dataset: str | None = typer.Option(None, "--dataset", "-d", help="Dataset key."),
    variable: list[str] = typer.Option(
        [], "--variable", "-v", help="Variable to fetch. Repeatable."
    ),
    start: str | None = typer.Option(None, "--start", help="Inclusive start date."),
    end: str | None = typer.Option(None, "--end", help="Inclusive end date."),
    aoi: str | None = typer.Option(
        None, "--aoi", help="File path, 'W,S,E,N' bbox, 'lon,lat' point, or WKT."
    ),
    buffer: float | None = typer.Option(
        None, "--buffer", help="Half-width in degrees for a 'lon,lat' point aoi."
    ),
    cadence: str | None = typer.Option(None, "--cadence", help="Temporal cadence."),
    out: Path | None = typer.Option(None, "--out", "-o", help="Output directory."),
    option: list[str] = typer.Option(
        [], "--option", help="Backend option as key=value (a YAML scalar). Repeatable."
    ),
    json_output: bool = typer.Option(
        False, "--json", "-j", help="Emit {source, outputs} JSON on stdout."
    ),
) -> None:
    """Download data from one provider.

    Parses the request, calls `earthlens.core.download`, writes any in-memory
    vector / tabular result to `--out`, and prints the written paths. Logs and
    progress go to stderr, so `--json` keeps stdout a clean machine-readable
    object. Credentials come from the environment or the provider's own
    configuration file, never from `--option`.
    """
    data_source = _resolve_source(source)
    options = _parse_options(option)
    kwargs: dict[str, Any] = {
        "data_source": data_source,
        "dataset": dataset,
        "variables": list(variable) or None,
        "start": start,
        "end": end,
        "aoi": _parse_aoi(aoi),
        "buffer": buffer,
        "path": out,
        "progress_bar": not json_output,
    }
    if cadence is not None:
        kwargs["cadence"] = cadence
    try:
        result = _download(**kwargs, **options)
    except ModuleNotFoundError as exc:
        extra = _extra_for(data_source)
        hint = f" — install it with `pip install earthlens[{extra}]`" if extra else ""
        err_console().print(
            f"the {source!r} backend needs an SDK that is not installed "
            f"({exc.name}){hint}."
        )
        raise typer.Exit(1) from exc
    except (ValueError, KeyError) as exc:
        # A bad source / option / request shape the facade rejects: show its
        # message, not a traceback.
        err_console().print(str(exc).strip("'\""))
        raise typer.Exit(2) from exc

    outputs = _write_result(result, data_source, out)
    if json_output:
        typer.echo(json.dumps({"source": data_source, "outputs": outputs}))
    else:
        for path in outputs:
            typer.echo(path)
