"""Catalog-tooling handlers for the Earthdata (NASA CMR) backend.

Registered with core's catalog-tooling commands through the `earthlens.cli`
entry-point group (see `earthlens._imagery_cli`). Every listing / probe read is
public against NASA CMR (UMM-JSON); the deep prober samples a real granule and
so needs `EARTHDATA_USERNAME` / `EARTHDATA_PASSWORD` via `earthaccess`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import requests

from earthlens.cli.adapter import load_catalog
from earthlens.cli.toolkit import (
    HTTP_TIMEOUT,
    BackendInfo,
    curated_attr_ids,
    flatten,
    get_json,
    index_writer,
)
from earthlens.earthdata import catalog as earthdata_catalog

#: NASA CMR search endpoints (public, anonymous; UMM-JSON).
_CMR_COLLECTIONS_URL = "https://cmr.earthdata.nasa.gov/search/collections.umm_json"
_CMR_VARIABLES_URL = "https://cmr.earthdata.nasa.gov/search/variables.umm_json"

#: Cap on `CMR-Search-After` pages followed per provider — a guard against a
#: misbehaving endpoint paginating forever.
_MAX_PAGES = 50

#: Curated-id resolver over the catalog's `short_name` column (the `audit` axis).
curated_ids = curated_attr_ids("short_name")

#: Persist a live fetch back into the bundled `available_datasets` index.
_write_index = index_writer("available_datasets", keep_curated=True)

#: The format names of CMR, translated to the `format` labels of the catalog, as
#: the existing rows of `_auto.json` do it. HDF-EOS5 is the exception: those rows
#: say `hdf-eos2`, but the files are HDF5. Any other format has the label `""`.
_FORMAT_LABELS = {
    "ascii": "csv",
    "cog": "cog",
    "csv": "csv",
    "geotiff": "geotiff",
    "hdf": "hdf-eos2",
    "hdf-eos": "hdf-eos2",
    "hdf-eos2": "hdf-eos2",
    "hdf-eos5": "hdf5",
    "hdf4": "hdf-eos2",
    "hdf5": "hdf5",
    "netcdf": "netcdf4",
    "netcdf-3": "netcdf4",
    "netcdf-4": "netcdf4",
    "netcdf-4 classic": "netcdf4",
}

#: The `_auto.json` row of every collection that the last `refresher` call saw.
#: `writer` needs them for new collections, and CMR sent them with the names.
_LIVE_ROWS: dict[str, dict[str, Any]] = {}


def _version_key(version: str) -> list[tuple[int, int, str]]:
    """Return a sort key that puts the newest collection version last.

    Args:
        version: A CMR version, e.g. `"061"`, `"11.4r"` or `"Edition2A"`.

    Returns:
        One entry for each number and word, where a number sorts above a word.
    """
    parts = re.findall(r"[0-9]+|[A-Za-z]+", version)
    return [(1, int(p), "") if p.isdigit() else (0, 0, p.lower()) for p in parts]


def _auto_row(umm: dict[str, Any], provider: str, daac: str) -> dict[str, Any]:
    """Build the `_auto.json` row of a collection from its CMR record.

    Args:
        umm: The UMM-C record of the collection.
        provider: The CMR provider code.
        daac: The name of the data centre behind that code.

    Returns:
        The row, with the same fields as the existing ones.
    """
    short_name = str(umm["ShortName"])
    archive = umm.get("ArchiveAndDistributionInformation") or {}
    files = archive.get("FileDistributionInformation") or []
    names = [str(item.get("Format") or "").strip().lower() for item in files]
    fmt = next((_FORMAT_LABELS[name] for name in names if name in _FORMAT_LABELS), "")
    title = str(umm.get("EntryTitle") or "")
    return {
        "short_name": short_name,
        "version": str(umm.get("Version") or ""),
        "daac": daac,
        "provider": provider,
        "format": fmt,
        "output_kind": _infer_output_kind(short_name, fmt, title),
        "cloud_hosted": bool(umm.get("DirectDistributionInformation")),
    }


def _update_auto_rows(wanted: set[str]) -> None:
    """Make `_auto.json` hold exactly one row for each wanted collection.

    An existing row stays as it is. CMR has a newer version for about a third of
    them, and a refresh that adds new names should not change those as well.

    Args:
        wanted: The short names that need a row.

    Raises:
        ValueError: If a new collection was not seen by the last `refresher`
            call. Nothing is written in that case.
    """
    path = earthdata_catalog.AUTO_PATH
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data["auto_datasets"]
    unknown = sorted(wanted - set(rows) - set(_LIVE_ROWS))
    if unknown:
        raise ValueError(f"no CMR record for {len(unknown)} id(s), e.g. {unknown[0]!r}")
    data["auto_datasets"] = {
        name: rows[name] if name in rows else _LIVE_ROWS[name]
        for name in sorted(wanted)
    }
    path.write_text(json.dumps(data, indent=4) + "\n", encoding="utf-8")


def writer(info: BackendInfo, grouped: dict[str, list[str]]) -> str:
    """Persist a live fetch into the index and into `_auto.json`.

    Every id of the index without a curated row has a row in `_auto.json`, so
    the two files have to change together.

    Args:
        info: The Earthdata backend.
        grouped: The short names per CMR provider, from `refresher`.

    Returns:
        The path of the index file.

    Raises:
        ValueError: If a new collection was not seen by the last `refresher`
            call.
    """
    _update_auto_rows(set(flatten(grouped)) - set(curated_ids(load_catalog(info))))
    return _write_index(info, grouped)


def _cmr_page(
    provider: str, search_after: str | None
) -> tuple[list[dict[str, Any]], str | None]:
    """Fetch one CMR collections page for `provider`.

    Args:
        provider: A CMR provider code (e.g. `"GES_DISC"`).
        search_after: The `CMR-Search-After` cursor from the previous page,
            or `None` for the first page.

    Returns:
        `(records, next_search_after)` — the UMM-C records of the page that
        have a short name, and the cursor for the next page (`None` when
        exhausted).
    """
    headers = {"CMR-Search-After": search_after} if search_after else {}
    params: dict[str, str | int] = {"provider": provider, "page_size": 2000}
    response = requests.get(
        _CMR_COLLECTIONS_URL,
        params=params,
        headers=headers,
        timeout=HTTP_TIMEOUT,
    )
    response.raise_for_status()
    records = [
        item["umm"]
        for item in response.json().get("items", [])
        if item.get("umm", {}).get("ShortName")
    ]
    return records, response.headers.get("CMR-Search-After")


def refresher(catalog: Any) -> dict[str, list[str]]:
    """List collection short names per CMR provider, live (public, anonymous).

    Walks `CMR-Search-After` pagination for each provider in the catalog's
    registry (bounded by `_MAX_PAGES` pages per provider). Keeps the newest
    version of each collection in `_LIVE_ROWS`, for `writer`.

    Args:
        catalog: The loaded Earthdata `Catalog` (exposes `providers`).

    Returns:
        A mapping of CMR provider code to its sorted collection short names.
    """
    grouped: dict[str, list[str]] = {}
    _LIVE_ROWS.clear()
    for code in sorted(catalog.providers):
        rows: dict[str, dict[str, Any]] = {}
        search_after: str | None = None
        for _ in range(_MAX_PAGES):
            page, search_after = _cmr_page(code, search_after)
            for umm in page:
                row = _auto_row(umm, code, catalog.daacs[code].daac)
                seen = rows.setdefault(row["short_name"], row)
                if _version_key(row["version"]) > _version_key(seen["version"]):
                    rows[row["short_name"]] = row
            if not search_after:
                break
        grouped[code] = sorted(rows)
        _LIVE_ROWS.update(rows)
    return grouped


def prober(catalog: Any, dataset: str) -> dict[str, dict[str, Any]]:
    """Probe an Earthdata collection's UMM-Var variables (public CMR).

    Resolves the dataset to its CMR collection, reads the collection's
    associated variable concept-ids (`meta.associations.variables`), and
    fetches their UMM-Var records. Many collections register no variables —
    then the schema is empty, which is accurate.

    Args:
        catalog: The loaded Earthdata `Catalog` (resolves a key's short_name
            / provider).
        dataset: A curated key or a CMR collection short name.

    Returns:
        Mapping of variable name to `{long_name, units, data_type}`.

    Raises:
        ValueError: If no CMR collection matches the dataset.
    """
    record = catalog.datasets.get(dataset)
    short_name = getattr(record, "short_name", None) or dataset
    params: dict[str, Any] = {"short_name": short_name, "page_size": 1}
    provider = getattr(record, "provider", None)
    if provider:
        params["provider"] = provider
    collections = get_json(_CMR_COLLECTIONS_URL, params=params).get("items", [])
    if not collections:
        raise ValueError(f"no CMR collection for {short_name!r}")
    variable_ids = (
        collections[0].get("meta", {}).get("associations", {}).get("variables", [])
    )
    if not variable_ids:
        return {}
    body = get_json(
        _CMR_VARIABLES_URL, params={"concept_id": variable_ids, "page_size": 2000}
    )
    schema: dict[str, dict[str, Any]] = {}
    for item in body.get("items", []):
        umm = item.get("umm", {})
        name = umm.get("Name")
        if name:
            schema[str(name)] = {
                "long_name": umm.get("LongName"),
                "units": umm.get("Units"),
                "data_type": umm.get("DataType"),
            }
    return schema


#: File-extension -> coarse catalog `format` label.
_FORMAT_BY_EXT: dict[str, str] = {
    ".nc": "netcdf4",
    ".nc4": "netcdf4",
    ".h5": "hdf5",
    ".he5": "hdf-eos5",
    ".hdf": "hdf-eos2",
    ".tif": "cog",
    ".tiff": "cog",
    ".csv": "csv",
    ".json": "geojson",
    ".geojson": "geojson",
    ".gpkg": "geopackage",
    ".zip": "zip",
}
#: Short-name substrings that imply a point/profile (vector) product.
_VECTOR_HINTS = ("GEDI", "ATL0", "ATL1", "GLAH")
#: Substrings that imply a plain tabular product.
_TABULAR_HINTS = ("CSV", "_TABLE", "FLUXNET")


def _format_from_extension(filename: str) -> str:
    """Infer a coarse catalog `format` label from a granule filename."""
    suffix = Path(filename.split("?", 1)[0]).suffix.lower()
    return _FORMAT_BY_EXT.get(suffix, "")


def _infer_output_kind(short_name: str, fmt: str = "", title: str = "") -> str:
    """Seed an Earthdata row's `output_kind` from its name / format / title.

    Favours `raster` (the bulk of Earthdata holdings); point/profile
    products map to `vector` and plain tables to `tabular`. A seed — vet
    by hand.

    Args:
        short_name: CMR collection short name.
        fmt: Coarse format label (e.g. from `_format_from_extension`).
        title: Collection title, if available.

    Returns:
        One of `"raster"`, `"vector"`, `"tabular"`.
    """
    haystack = f"{short_name} {title}".upper()
    if fmt in {"csv", "geojson", "geopackage"} or any(
        hint in haystack for hint in _TABULAR_HINTS
    ):
        return "vector" if fmt in {"geojson", "geopackage"} else "tabular"
    if any(hint in short_name.upper() for hint in _VECTOR_HINTS):
        return "vector"
    return "raster"


def _deep_sample(
    short_name: str, version: str, provider: str
) -> dict[str, dict[str, Any]]:
    """Search one recent granule and record its format / output_kind (creds)."""
    import datetime as dt

    import earthaccess

    earthaccess.login(strategy="environment")
    end = dt.datetime.now(dt.UTC)
    start = end - dt.timedelta(days=30)
    granules = earthaccess.search_data(
        short_name=short_name,
        version=version or None,
        provider=provider or None,
        temporal=(start.isoformat(), end.isoformat()),
        count=1,
    )
    if not granules:
        return {}
    links = getattr(granules[0], "data_links", list)() or [""]
    url = links[0]
    fmt = _format_from_extension(url) or "unknown"
    name = url.rsplit("/", 1)[-1] or short_name
    return {
        name: {
            "format": fmt,
            "output_kind": _infer_output_kind(short_name, fmt),
            "url": url,
        }
    }


def deep_prober(catalog: Any, dataset: str) -> dict[str, dict[str, Any]]:
    """Deep-probe an Earthdata collection by sampling a real granule (creds).

    Unlike the light UMM-Var prober, this searches CMR for one recent
    granule and records its on-disk format + inferred output_kind. Needs
    `EARTHDATA_USERNAME` / `EARTHDATA_PASSWORD`.
    """
    record = catalog.datasets.get(dataset)
    short_name = getattr(record, "short_name", None) or dataset
    return _deep_sample(
        short_name,
        str(getattr(record, "version", "") or ""),
        str(getattr(record, "provider", "") or ""),
    )


def _collection_umm(short_name: str, version: str) -> dict[str, Any]:
    """Return one CMR collection's UMM body (or `{}` when none matches)."""
    params: dict[str, Any] = {"short_name": short_name, "page_size": 1}
    if version:
        params["version"] = version
    items = get_json(_CMR_COLLECTIONS_URL, params=params).get("items", [])
    return items[0].get("umm", {}) if items else {}


def emitter(_catalog: Any, upstream_id: str, **opts: Any) -> dict[str, Any]:
    """Seed an Earthdata `datasets:` row from a CMR collection.

    Args:
        _catalog: The loaded Earthdata `Catalog` (unused; CMR is the source).
        upstream_id: The collection short name.
        **opts: `version`, `cmr_provider`, `daac`, `cloud_hosted`.

    Returns:
        The seeded row.
    """
    version = str(opts.get("version") or "")
    provider = str(opts.get("cmr_provider") or "")
    umm = {} if opts.get("minimal") else _collection_umm(upstream_id, version)
    title = umm.get("EntryTitle", "")
    fmt = _format_from_extension(str(umm.get("ArchiveAndDistributionInformation", {})))
    return {
        "short_name": upstream_id,
        "version": version,
        "daac": str(opts.get("daac") or provider),
        "provider": provider,
        "cadence": "irregular",
        "format": fmt or "unknown",
        "output_kind": _infer_output_kind(upstream_id, fmt, title),
        "cloud_hosted": bool(opts.get("cloud_hosted")),
        "requires_harmony_for_subset": False,
        "supports_harmony": False,
    }
