"""Unit tests for the EUMETSAT collection catalog loader."""

from __future__ import annotations

import pytest

from earthlens.eumetsat import Catalog
from earthlens.eumetsat.catalog import (
    DataStoreGroup,
    EumetsatDataset,
    clear_catalog_cache,
)

pytestmark = pytest.mark.eumetsat


@pytest.fixture
def catalog():
    """A freshly-loaded bundled catalog."""
    clear_catalog_cache()
    return Catalog()


def test_curated_datasets_loaded(catalog):
    """The bundled catalog merges all per-group files (~30 datasets)."""
    assert len(catalog.datasets) >= 30


def test_get_dataset_resolves_id_and_group(catalog):
    """A friendly key resolves to the real id and its group."""
    col = catalog.get_dataset("msg-hrseviri")
    assert col.collection_id == "EO:EUM:DAT:MSG:HRSEVIRI"
    assert col.group is DataStoreGroup.MSG
    assert col.output_kind == "raster"


def test_available_index_covers_every_curated_id(catalog):
    """Every curated collection_id is a member of available_datasets."""
    curated = {c.collection_id for c in catalog.datasets.values()}
    assert curated <= set(catalog.available_datasets)


def test_groups_span_multiple_missions(catalog):
    """The curated set spans several Data Store groups."""
    groups = {c.group for c in catalog.datasets.values()}
    assert {
        DataStoreGroup.MSG,
        DataStoreGroup.METOP,
        DataStoreGroup.SENTINEL_3,
    } <= groups


def test_mtg_and_metop_sg_fully_curated(catalog):
    """MTG and Metop-SG are curated in bulk (the whole group, not a sample)."""
    mtg = [c for c in catalog.datasets.values() if c.group is DataStoreGroup.MTG]
    sg = [c for c in catalog.datasets.values() if c.group is DataStoreGroup.METOP_SG]
    assert len(mtg) >= 27, f"expected the full MTG group, got {len(mtg)}"
    assert len(sg) >= 3, f"expected the full Metop-SG group, got {len(sg)}"


def test_mtg_carries_both_raster_and_vector_kinds(catalog):
    """MTG mixes raster maps and vector products (AMV / LI events) per G1."""
    kinds = {
        c.output_kind
        for c in catalog.datasets.values()
        if c.group is DataStoreGroup.MTG
    }
    assert {"raster", "vector"} <= kinds
    assert catalog.get_dataset("mtg-amv").output_kind == "vector"


def test_get_dataset_unknown_key_did_you_mean(catalog):
    """An unknown key raises ValueError with a did-you-mean hint."""
    with pytest.raises(ValueError, match="Did you mean 'msg-hrseviri'"):
        catalog.get_dataset("msg-hrsevir")


def test_resolve_group_match(catalog):
    """resolve() with a matching group returns the row."""
    col = catalog.resolve("s3-olci-l2-wfr", group="Sentinel-3")
    assert col.collection_id == "EO:EUM:DAT:0407"


def test_resolve_group_mismatch_raises(catalog):
    """resolve() with a wrong group raises ValueError."""
    with pytest.raises(ValueError, match="not the requested group"):
        catalog.resolve("msg-hrseviri", group="MTG")


def test_resolve_accepts_enum_group(catalog):
    """resolve() accepts a DataStoreGroup enum as well as a string."""
    col = catalog.resolve("msg-hrseviri", group=DataStoreGroup.MSG)
    assert col.group is DataStoreGroup.MSG


def test_contains_and_iter(catalog):
    """The catalog supports `in` and iteration over curated keys."""
    assert "msg-hrseviri" in catalog
    assert "msg-hrseviri" in list(catalog)


def test_collection_extra_forbidden():
    """An unexpected field on a collection row is rejected."""
    with pytest.raises(Exception):
        EumetsatDataset(collection_id="x", group="MSG", bogus=1)


def test_format_tags_distinguish_native_and_netcdf(catalog):
    """SEVIRI is tagged native; the Sentinel-3 mirror is tagged netcdf."""
    assert catalog.get_dataset("msg-hrseviri").format == "native"
    assert catalog.get_dataset("s3-olci-l2-wfr").format == "netcdf"


def test_sentinel5p_timeliness_recorded(catalog):
    """The S5P rows record NRT vs reprocessed timeliness; imagery leaves it None."""
    assert catalog.get_dataset("s5p-l2-no2").timeliness == "nrt"
    assert catalog.get_dataset("s5p-l2-co").timeliness == "nrt"
    assert catalog.get_dataset("s5p-l2-o3").timeliness == "nrt"
    assert catalog.get_dataset("s5p-l2-ch4").timeliness == "reprocessed"
    assert catalog.get_dataset("msg-hrseviri").timeliness is None


def test_every_collection_id_matches_eumetsat_pattern(catalog):
    """Every curated collection_id is a well-formed `EO:EUM:DAT|CM:...` id.

    `DAT` is the Data Store stream; `CM` is the CM SAF climate-monitoring
    stream (e.g. the ASCAT Level 1 climate data records).
    """
    import re

    pattern = re.compile(r"^EO:EUM:(DAT|CM):[\w:.-]+$")
    bad = {
        key: col.collection_id
        for key, col in catalog.datasets.items()
        if not pattern.match(col.collection_id)
    }
    assert not bad, f"malformed collection ids: {bad}"


def test_load_from_single_file(tmp_path):
    """Catalog.load() accepts a single YAML file as well as a directory."""
    single = tmp_path / "one.yaml"
    single.write_text(
        "datasets:\n  demo:\n    collection_id: 'EO:EUM:DAT:DEMO'\n    group: MSG\n",
        encoding="utf-8",
    )
    clear_catalog_cache()
    cat = Catalog.load(catalog_path=single)
    assert cat.get_dataset("demo").collection_id == "EO:EUM:DAT:DEMO"


def test_get_catalog_returns_datasets(catalog):
    """get_catalog() returns the same structural map as `datasets`."""
    assert catalog.get_catalog() is catalog.datasets


def test_nonexistent_catalog_path_raises(tmp_path):
    """Loading a path that is neither a dir nor a file raises ValueError."""
    clear_catalog_cache()
    with pytest.raises(ValueError, match="does not exist"):
        Catalog.load(catalog_path=tmp_path / "missing")


def test_empty_datasets_block_rejected(tmp_path):
    """A catalog file with no datasets raises ValueError."""
    (tmp_path / "empty.yaml").write_text("datasets: {}\n", encoding="utf-8")
    clear_catalog_cache()
    with pytest.raises(ValueError, match="empty 'datasets:' block"):
        Catalog.load(catalog_path=tmp_path)


def test_invalid_collection_row_reports_validation_error(tmp_path):
    """A row with a bad group enum surfaces a wrapped validation error."""
    (tmp_path / "bad.yaml").write_text(
        "datasets:\n  x:\n    collection_id: 'EO:EUM:DAT:X'\n    group: NOPE\n",
        encoding="utf-8",
    )
    clear_catalog_cache()
    with pytest.raises(ValueError, match="failed validation"):
        Catalog.load(catalog_path=tmp_path)


def test_duplicate_key_across_files_rejected(tmp_path):
    """A collection key declared in two files raises ValueError."""
    (tmp_path / "a.yaml").write_text(
        "datasets:\n  dup:\n    collection_id: 'EO:EUM:DAT:A'\n    group: MSG\n",
        encoding="utf-8",
    )
    (tmp_path / "b.yaml").write_text(
        "datasets:\n  dup:\n    collection_id: 'EO:EUM:DAT:B'\n    group: MTG\n",
        encoding="utf-8",
    )
    clear_catalog_cache()
    with pytest.raises(ValueError, match="declared in two catalog files"):
        Catalog.load(catalog_path=tmp_path)


def test_tailor_product_types_are_valid_registry_ids(catalog):
    """Every non-null tailor_product_type is a real EUMETSAT Data Tailor id.

    Guards the ~80-row catalog rewrite against typos: each value must be a
    member of the /epcs/products registry snapshot (captured 2026-07-01).
    This checks membership only, not semantic correctness — a valid id
    assigned to the wrong collection would still pass (see review L4).
    """
    import json
    from pathlib import Path

    snapshot = Path(__file__).parent / "data" / "epcs_product_ids.json"
    valid = set(json.loads(snapshot.read_text(encoding="utf-8"))["product_ids"])
    offenders = {
        key: ds.tailor_product_type
        for key, ds in catalog.datasets.items()
        if ds.tailor_product_type is not None and ds.tailor_product_type not in valid
    }
    assert not offenders, f"unknown tailor_product_type values: {offenders}"


def test_expected_collections_are_data_tailor_eligible(catalog):
    """A few known-tailorable collections carry the right product type."""
    expected = {
        "s3-olci-l1-efr": "OLL1EFR",
        "s3-slstr-l2-wst": "SLL2WST",
        "msg-hrseviri": "HRSEVIRI",
        "mtg-fci-l1c": "FCIL1FDHSI",
        "metop-iasi-l1c": "IASIL1",
    }
    for key, product_type in expected.items():
        assert catalog.get_dataset(key).tailor_product_type == product_type


def test_s5p_and_sea_ice_are_not_tailorable(catalog):
    """Sentinel-5P TROPOMI and OSI-SAF sea ice are not Data-Tailor-eligible."""
    for key in ("s5p-l2-no2", "s5p-l2-o3", "osi-saf-sea-ice-conc"):
        assert catalog.get_dataset(key).tailor_product_type is None


class TestUnservedDatasetsRemoved:
    """Rows dropped because EUMETSAT's Data Store now 404s them (#1536)."""

    _REMOVED_KEYS = (
        "s3-sral-1a-unpacked-l0-complex-echoes",
        "s3-sral-1b-2",
        "s3-sral-2-altimetry-global",
        "s6-poseidon-4-altimetry-1a-high-resolution",
    )
    _REMOVED_IDS = (
        "EO:EUM:DAT:0583",
        "EO:EUM:DAT:0584",
        "EO:EUM:DAT:0586",
        "EO:EUM:DAT:0838",
    )
    _KEPT_SIBLINGS = (
        "s3-sral-1a-unpacked-l0-complex-echoes-2",
        "s3-sral-1b",
        "s3-sral-1b-3",
        "s3-sral-2-altimetry-global-2",
        "s6-poseidon-4-altimetry-1a-high-resolution-2",
        "s6-poseidon-4-altimetry-1a-high-resolution-3",
    )

    @pytest.mark.parametrize("key", _REMOVED_KEYS)
    def test_removed_key_is_absent(self, catalog, key):
        """An unserved collection is no longer curated."""
        assert key not in catalog.datasets

    @pytest.mark.parametrize("collection_id", _REMOVED_IDS)
    def test_removed_id_is_gone_from_the_index(self, catalog, collection_id):
        """The informational `available_datasets` index no longer names it."""
        assert collection_id not in catalog.available_datasets

    @pytest.mark.parametrize("key", _KEPT_SIBLINGS)
    def test_suffixed_sibling_rows_are_kept(self, catalog, key):
        """The `-2` / `-3` siblings are deliberately retained (#1536)."""
        assert key in catalog.datasets
