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
from typing import Any, cast

import typer
import yaml

from earthlens.base import AuthenticationError
from earthlens.base.spatial import AoiFileNotFoundError
from earthlens.cli.adapter import list_backends
from earthlens.core import download as _download
from earthlens.earthlens import EarthLens, UnknownOptionError

#: Request arguments the command passes positionally; a `--option` of the same
#: name would collide with them when forwarded as `**options`, so it is rejected
#: with a clean error instead of raising `TypeError` on the call.
_RESERVED_OPTION_KEYS = frozenset(
    {
        "data_source",
        "dataset",
        "variables",
        "start",
        "end",
        "aoi",
        "buffer",
        "path",
        "cadence",
        "progress_bar",
    }
)


def _resolve_source(source: str) -> str:
    """Map a `providers list` id or alias to a facade `data_source` key.

    The `providers list` table prints each backend's subpackage id (`s3`,
    `usgs_water`), but several of those are not themselves facade keys — `s3`
    downloads as `amazon-s3`. A bare key or alias is used as-is. A provider id
    is mapped to one of its backend's facade keys: all of a backend's aliases
    name the same backend class and select the same behaviour (the sub-source
    of a multi-dataset backend such as `risk_indicators` is chosen by the
    dataset id, not the key), so the canonical spelling — the id with
    underscores turned to hyphens (`usgs_water` → `usgs-water`) — is preferred,
    falling back to the sole or first alias.

    Args:
        source: The id or alias typed on the command line.

    Returns:
        A key accepted by `EarthLens` / `earthlens.core.download`.

    Raises:
        typer.BadParameter: If `source` matches no facade key and no backend
            (exit code 2, no traceback).
    """
    data_sources = EarthLens.DataSources
    if source in data_sources:
        resolved = source
    else:
        backend = next((b for b in list_backends() if b.provider == source), None)
        keys = [a for a in backend.aliases if a in data_sources] if backend else []
        if not keys:
            raise typer.BadParameter(
                f"unknown source {source!r}; run `earthlens providers list` for the ids"
            )
        canonical = source.replace("_", "-")
        resolved = canonical if canonical in keys else keys[0]
    return resolved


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
        typer.BadParameter: If an entry has no `=`, or its key is a reserved
            request argument that has its own flag (exit code 2).
    """
    parsed: dict[str, Any] = {}
    for item in options:
        if "=" not in item:
            raise typer.BadParameter(f"--option must be key=value, got {item!r}")
        key, _, raw = item.partition("=")
        key = key.strip()
        if key in _RESERVED_OPTION_KEYS:
            raise typer.BadParameter(
                f"--option {key!r} collides with a request argument; use its flag"
            )
        parsed[key] = yaml.safe_load(raw)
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
    import pandas as pd
    from pyramids.feature import FeatureCollection

    try:
        import geopandas as gpd

        geoframe: tuple[type, ...] = (FeatureCollection, gpd.GeoDataFrame)
    except ImportError:
        geoframe = (FeatureCollection,)

    if isinstance(result, list):
        outputs = [str(path) for path in result]
    else:
        out_dir = Path(out) if out is not None else Path.cwd()
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = source.replace(":", "_")
        if isinstance(result, geoframe):
            written = out_dir / f"{stem}.geojson"
            cast("Any", result).to_file(written)
            outputs = [str(written)]
        elif isinstance(result, pd.DataFrame):
            written = out_dir / f"{stem}.csv"
            result.to_csv(written, index=False)
            outputs = [str(written)]
        else:  # pragma: no cover - download() never returns another type today
            outputs = [repr(result)]
    return outputs


def _extra_for(source: str) -> str:
    """Return the pip extra that installs `source`'s SDK, or `""` if none."""
    backend = next(
        (b for b in list_backends() if source in b.aliases or b.provider == source),
        None,
    )
    return backend.extra if backend is not None else ""


def _build_instance(data_source: str, **kwargs: Any) -> Any:
    """Construct an `EarthLens` for a dry run — a seam the tests replace."""
    return EarthLens(data_source, **kwargs)


def _report_bbox(aoi: Any, buffer: float | None) -> list[float] | None:
    """Resolve `aoi` to a `[W, S, E, N]` bbox for the dry-run report, or `None`."""
    bbox: list[float] | None = None
    if aoi is not None:
        from earthlens.base.spatial import resolve_aoi

        try:
            (lat_min, lat_max), (lon_min, lon_max), _ = resolve_aoi(aoi, buffer=buffer)
            bbox = [lon_min, lat_min, lon_max, lat_max]
        except (ValueError, TypeError, FileNotFoundError):
            bbox = None
    return bbox


def _dry_run_counts(instance: Any) -> tuple[int | None, int | None]:
    """Return `(products, size_bytes)` for a request, without downloading.

    `products` is the length of the backend's `search()` result, or `None` when
    the backend keeps no searchable product list. `size_bytes` is the sum only
    when every product records a size; a single missing size makes it `None`
    (never a partial total). A backend with no product list but an
    `estimate_cost()` (GEE) contributes its `total_size_bytes` when that call
    succeeds — it needs the `eedai` extra and provider auth — else `None`.

    Args:
        instance: The built `EarthLens` (or a stand-in) to inspect.

    Returns:
        `(products, size_bytes)`, each `None` when unknown.
    """
    products: int | None = None
    size_bytes: int | None = None
    try:
        results = instance.search()
    except NotImplementedError:
        results = None
    if results is None:
        estimate = getattr(instance, "estimate_cost", None)
        if estimate is not None:
            try:
                size_bytes = int(estimate().total_size_bytes)
            except Exception:  # noqa: BLE001 - estimate needs eedai + auth; best-effort
                size_bytes = None
    else:
        products = len(results)
        sizes = [item.metadata.get("size_bytes") for item in results]
        if results and all(size is not None for size in sizes):
            size_bytes = sum(sizes)
    return products, size_bytes


def _print_report(report: dict[str, Any]) -> None:
    """Print a dry-run report as aligned lines, rendering `None` as `unknown`."""
    for key in ("source", "dataset", "bbox", "products", "size_bytes"):
        value = report[key]
        typer.echo(f"{key:<11} {'unknown' if value is None else value}")


def _dry_run(
    data_source: str,
    request: dict[str, Any],
    options: dict[str, Any],
    *,
    json_output: bool,
) -> None:
    """Build the request, count what it would fetch, and print the report.

    Args:
        data_source: The resolved facade key.
        request: The request arguments, keyed as the facade names them.
        options: The parsed `--option` values.
        json_output: Print a JSON object instead of aligned lines.
    """
    instance = _build_instance(data_source, **request, **options)
    products, size_bytes = _dry_run_counts(instance)
    report = {
        "source": data_source,
        "dataset": request["dataset"],
        "bbox": _report_bbox(request["aoi"], request["buffer"]),
        "products": products,
        "size_bytes": size_bytes,
    }
    if json_output:
        typer.echo(json.dumps(report))
    else:
        _print_report(report)


def _missing_sdk_message(source: str, data_source: str, module: str | None) -> str:
    """Return the message for a backend whose SDK is not installed.

    Args:
        source: The source id as the user typed it.
        data_source: The resolved facade key, used to find the pip extra.
        module: The module that failed to import, or `None` when unknown.

    Returns:
        A sentence naming the module and the extra to install, where known.
    """
    extra = _extra_for(data_source)
    hint = f" — install it with `pip install earthlens[{extra}]`" if extra else ""
    name = f" ({module})" if module else ""
    return f"the {source!r} backend needs an SDK that is not installed{name}{hint}."


def _failure(message: object, code: int) -> typer.Exit:
    """Print `message` on stderr and return the exit for the caller to raise.

    Plain text rather than a Rich console: Rich would read `[s3]` as markup and
    wrap a long path at 80 columns, and a script has to match the message. A
    `KeyError` shows its first argument, because its `str()` adds quotes.

    Args:
        message: The text to show, or the exception carrying it.
        code: The process exit code.

    Returns:
        The `typer.Exit` to raise.
    """
    if isinstance(message, KeyError) and message.args:
        message = message.args[0]
    typer.echo(str(message), err=True)
    return typer.Exit(code)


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
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Report the plan (product count + size) and fetch nothing.",
    ),
    json_output: bool = typer.Option(
        False, "--json", "-j", help="Emit JSON on stdout."
    ),
) -> None:
    """Download data from one provider.

    Parses the request, calls `earthlens.core.download`, writes any in-memory
    vector / tabular result to `--out`, and prints the written paths. Logs and
    progress go to stderr, so `--json` keeps stdout a clean machine-readable
    object. Credentials come from the environment or the provider's own
    configuration file, never from `--option`.

    Exits 1 when no files were written, a login fails, the provider cannot be
    reached or a backend SDK is not installed, and 2 when the request itself is
    wrong.
    """
    data_source = _resolve_source(source)
    options = _parse_options(option)
    parsed_aoi = _parse_aoi(aoi)
    request: dict[str, Any] = {
        "dataset": dataset,
        "variables": list(variable) or None,
        "start": start,
        "end": end,
        "aoi": parsed_aoi,
        "buffer": buffer,
        "path": out,
    }
    if cadence is not None:
        request["cadence"] = cadence
    try:
        if dry_run:
            _dry_run(data_source, request, options, json_output=json_output)
            return
        result = _download(
            data_source=data_source, progress_bar=not json_output, **request, **options
        )
        outputs = _write_result(result, data_source, out)
    except ModuleNotFoundError as exc:
        message = _missing_sdk_message(source, data_source, exc.name)
        raise _failure(message, 1) from exc
    except (AoiFileNotFoundError, NotImplementedError) as exc:
        # Wrong requests whose types subclass `OSError` and `RuntimeError`, so they
        # have to come before the next clause.
        raise _failure(exc, 2) from exc
    except (ImportError, AuthenticationError, RuntimeError, OSError) as exc:
        # The request was valid but could not be served: a broken import, a failed
        # login, a network / file-system error (`requests` errors are `OSError`s),
        # or `RuntimeError`, which the backends raise for an outage or no data.
        raise _failure(exc, 1) from exc
    except (ValueError, KeyError, UnknownOptionError) as exc:
        # A bad source / option / aoi / request shape.
        raise _failure(exc, 2) from exc

    if json_output:
        typer.echo(json.dumps({"source": data_source, "outputs": outputs}))
    else:
        for path in outputs:
            typer.echo(path)
    if not outputs:
        # A download that wrote nothing is a failure for a script reading the
        # exit code — surface it rather than exiting 0 (the --json object above
        # is still printed first, so a pipe reader sees the empty result too).
        raise _failure("no files were written", 1)
