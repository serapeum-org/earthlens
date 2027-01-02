"""Unit tests for `earthlens.cli.refresh` (network mocked, writes to tmp)."""

from __future__ import annotations

import gzip
import importlib
import json
import pathlib
import shutil
from types import SimpleNamespace

import pytest
import yaml

from earthlens.cli import refresh as refresh_mod
from earthlens.cli.adapter import list_backends, load_catalog
from earthlens.cli.refresh import (
    AuditOutcome,
    CoverageOutcome,
    RefreshOutcome,
    _curated_collection_ids,
    _diff,
    _flatten,
    _replace_index_block,
    audit_one,
    coverage_one,
    refresh_one,
    supported_providers,
)

#: Core's tests sweep the backend registry, so a handful of them need a
#: real provider. The providers are separate distributions, so the import
#: is soft: `cd libs/core && pytest` with only earthlens-core installed
#: skips these rather than erroring the whole module.
stac_catalog = pytest.importorskip("earthlens.stac.catalog")
stac_cli = pytest.importorskip("earthlens.stac.cli")

pytestmark = pytest.mark.cli


def _info(provider):
    """Return the BackendInfo for a provider id."""
    return next(b for b in list_backends() if b.provider == provider)


class TestDiff:
    """Tests for _diff."""

    def test_new_and_removed(self):
        """Live-only ids are 'new', bundled-only ids are 'removed'."""
        assert _diff(["a", "b", "c"], ["a", "b", "x"]) == (3, 3, ["c"], ["x"])

    def test_dedupes_live(self):
        """Duplicate live ids are counted once."""
        assert _diff(["a", "a", "b"], ["a"]) == (2, 1, ["b"], [])


class TestFlatten:
    """Tests for _flatten."""

    def test_unions_and_sorts(self):
        """Grouped ids flatten to a sorted, de-duplicated list."""
        assert _flatten({"a": ["x", "y"], "b": ["y", "z"]}) == ["x", "y", "z"]


class TestSupportedProviders:
    """Tests for supported_providers."""

    def test_public_providers_supported(self):
        """The wired-up providers all appear."""
        assert {
            "stac",
            "ecmwf",
            "openeo",
            "hdx",
            "earthdata",
            "openaq",
            "cmems",
            "eumetsat",
            "sentinel_hub",
            "gee",
            "worldpop",
            "usgs_water",
            "radar",
            "firms",
            "fdsn",
            "overture",
            "nwm",
        } <= set(supported_providers())

    def test_chc_is_refreshable(self):
        """CHC's FTP product-tree walk is wired up."""
        assert "chc" in supported_providers()

    def test_refreshable_providers(self):
        """Every provider with a refreshable index has refresh/audit (incl. s3, nwm, jaxa, erddap, cluster)."""
        assert len(supported_providers()) == 26, sorted(supported_providers())
        assert "caravan" in supported_providers(), (
            "caravan watches its pinned Zenodo records for newer releases"
        )
        assert "s3" in supported_providers(), "s3 regenerates its index from curated"
        assert "nwm" in supported_providers(), "nwm walks its operational bucket"
        assert "jaxa" in supported_providers(), "jaxa lists both SDK universes"
        assert "erddap" in supported_providers(), (
            "erddap crawls each server's allDatasets"
        )
        for key in ("gbif", "obis", "wdpa", "iucn"):
            assert key in supported_providers(), f"{key} cluster backend is wired up"


class TestCoverageOne:
    """Tests for coverage_one (the `audit --coverage` driver)."""

    def test_unsupported_provider(self):
        """A provider with no classifier reports unsupported."""
        assert coverage_one(_info("gdacs")).status == "unsupported"

    def test_to_dict_carries_counts(self):
        """CoverageOutcome.to_dict round-trips the buckets."""
        data = CoverageOutcome("gee", "ok", counts={"DONE": 2}).to_dict()
        assert data["counts"] == {"DONE": 2}


@pytest.fixture
def stac_catalog_copy(tmp_path, monkeypatch):
    """Redirect the STAC catalog dir to a writable temp copy.

    Copies the whole sharded catalog (so `load_catalog` still works) and
    points `CATALOG_PATH` at it, so `--write` rewrites the copy and never
    the repo's bundled file.

    Returns:
        The temp catalog directory.
    """
    dst = tmp_path / "catalog"
    shutil.copytree(stac_catalog.CATALOG_PATH, dst)
    monkeypatch.setattr(stac_catalog, "CATALOG_PATH", dst)
    return dst


class TestWrite:
    """Tests for the `--write` (catalog-update) half of refresh_one."""

    def test_rewrites_available_collections_block(self, stac_catalog_copy, monkeypatch):
        """--write rewrites available_collections, preserving endpoints."""
        monkeypatch.setattr(
            stac_cli,
            "get_json",
            lambda url: {"collections": [{"id": "only-one"}], "links": []},
        )
        outcome = refresh_one(_info("stac"), write=True)
        assert outcome.status == "ok", "write succeeded"
        assert outcome.written.endswith("_index.yaml"), "the index file was written"
        data = yaml.safe_load((stac_catalog_copy / "_index.yaml").read_text("utf-8"))
        assert list(data["endpoints"]) == [
            "planetary-computer",
            "cdse",
            "earth-search",
            "deafrica",
            "dea",
            "veda",
            "usgs-landsat",
            "bdc",
            "eodc",
        ], "endpoints block preserved"
        assert data["available_collections"]["planetary-computer"] == ["only-one"]

    def test_preserves_header_comment(self, stac_catalog_copy, monkeypatch):
        """The file's leading comment block survives the rewrite."""
        monkeypatch.setattr(
            stac_cli, "get_json", lambda url: {"collections": [], "links": []}
        )
        refresh_one(_info("stac"), write=True)
        text = (stac_catalog_copy / "_index.yaml").read_text("utf-8")
        assert text.startswith("# STAC catalog index"), "header comment kept"

    def test_unsupported_writer_reports_detail(self, monkeypatch):
        """A provider that can read live but not write reports it in detail."""
        monkeypatch.setattr(
            stac_cli, "get_json", lambda url: {"collections": [], "links": []}
        )
        monkeypatch.delitem(refresh_mod._WRITERS, "stac")
        outcome = refresh_one(_info("stac"), write=True)
        assert outcome.status == "ok", "the live read still succeeded"
        assert "not supported" in outcome.detail, "write-unsupported noted"

    def test_write_error_is_captured(self, monkeypatch):
        """A write failure reports 'error' rather than raising."""
        monkeypatch.setattr(
            stac_cli,
            "get_json",
            lambda url: {"collections": [{"id": "x"}], "links": []},
        )

        def boom(info, grouped):
            raise OSError("disk full")

        monkeypatch.setitem(refresh_mod._WRITERS, "stac", boom)
        outcome = refresh_one(_info("stac"), write=True)
        assert outcome.status == "error", "failure captured"
        assert "write failed" in outcome.detail, "reason preserved"

    def test_empty_live_fetch_refuses_to_write(self, monkeypatch):
        """An empty live fetch must not overwrite the index; the writer is skipped."""
        monkeypatch.setattr(
            stac_cli, "get_json", lambda url: {"collections": [], "links": []}
        )
        called = {"wrote": False}

        def writer(info, grouped):
            called["wrote"] = True
            return "x"

        monkeypatch.setitem(refresh_mod._WRITERS, "stac", writer)
        outcome = refresh_one(_info("stac"), write=True)
        assert outcome.status == "ok", "empty fetch is not an error"
        assert called["wrote"] is False, "writer must not run on an empty fetch"
        assert "refusing to overwrite" in outcome.detail, "skip is reported"


class TestReplaceIndexBlock:
    """Tests for _replace_index_block."""

    def test_replaces_only_target_block(self, tmp_path):
        """A sibling block and the header comment survive the rewrite."""
        path = tmp_path / "_index.yaml"
        path.write_text(
            "# header\n"
            "available_collections:\n- OLD_A\n- OLD_B\n"
            "available_processes:\n- absolute\n- add\n",
            "utf-8",
        )
        _replace_index_block(path, "available_collections", ["NEW_X"])
        data = yaml.safe_load(path.read_text("utf-8"))
        assert data["available_collections"] == ["NEW_X"], "target replaced"
        assert data["available_processes"] == ["absolute", "add"], "sibling kept"
        assert path.read_text("utf-8").startswith("# header"), "header kept"

    def test_missing_block_raises(self, tmp_path):
        """A file without the block raises ValueError."""
        path = tmp_path / "_index.yaml"
        path.write_text("other: 1\n", "utf-8")
        with pytest.raises(ValueError, match="no available_datasets"):
            _replace_index_block(path, "available_datasets", ["a"])

    def test_preserves_comment_above_next_block(self, tmp_path):
        """A comment between the replaced block and its sibling is not swallowed."""
        path = tmp_path / "_index.yaml"
        path.write_text(
            "available_collections:\n- OLD\n"
            "\n# processes follow\navailable_processes:\n- add\n",
            "utf-8",
        )
        _replace_index_block(path, "available_collections", ["NEW"])
        text = path.read_text("utf-8")
        assert "# processes follow" in text, "inter-block comment preserved"
        data = yaml.safe_load(text)
        assert data["available_collections"] == ["NEW"]
        assert data["available_processes"] == ["add"], "sibling intact"


class TestRedact:
    """Tests for _redact (credential scrubbing in error messages)."""

    def test_masks_the_secret(self):
        """An occurrence of the secret is replaced with ***."""
        from earthlens.cli.refresh import _redact

        assert _redact("for url: .../csv/SEKRET/all", "SEKRET") == (
            "for url: .../csv/***/all"
        )

    def test_empty_secret_is_noop(self):
        """An empty secret leaves the text unchanged."""
        from earthlens.cli.refresh import _redact

        assert _redact("nothing to hide", "") == "nothing to hide"


def _catalog_copy(provider, tmp_path, monkeypatch):
    """Copy a provider's catalog (dir or single file) and repoint CATALOG_PATH."""
    info = _info(provider)
    module = importlib.import_module(f"{info.module}.catalog")
    src = module.CATALOG_PATH
    dst = tmp_path / src.name
    if src.is_dir():
        shutil.copytree(src, dst)
    else:
        shutil.copy(src, dst)
    monkeypatch.setattr(module, "CATALOG_PATH", dst)
    module.clear_catalog_cache()
    return info, module, dst


class TestIndexWriters:
    """Tests for the generic `_index_writer` writers (round-trip)."""

    @pytest.mark.parametrize(
        "provider", ["ecmwf", "cmems", "eumetsat", "sentinel_hub", "gee"]
    )
    def test_round_trips_real_catalog(self, provider, tmp_path, monkeypatch):
        """Writing a provider's own ids back leaves the loader's index intact.

        Args:
            provider: The catalog-backed provider to round-trip.
        """
        info, module, _dst = _catalog_copy(provider, tmp_path, monkeypatch)
        before = sorted(load_catalog(info).available_datasets)
        path = refresh_mod._WRITERS[provider](info, {provider: before})
        module.clear_catalog_cache()
        after = sorted(load_catalog(info).available_datasets)
        assert after == before, f"{provider} index drifted on round-trip"
        assert path.endswith("_index.yaml"), "wrote the sharded index file"

    @pytest.mark.parametrize(
        "provider", ["cmems", "erddap", "eumetsat", "gee", "jaxa", "s3"]
    )
    def test_a_retired_curated_id_stays_in_the_index(
        self, provider, tmp_path, monkeypatch
    ):
        """A catalog still loads after one of its curated datasets is retired."""
        info, module, _dst = _catalog_copy(provider, tmp_path, monkeypatch)
        catalog = load_catalog(info)
        retired = refresh_mod._curated_ids(catalog, provider)[0]
        live = sorted({*catalog.available_datasets, "brand-new"} - {retired})
        monkeypatch.setitem(
            refresh_mod._REFRESHERS, provider, lambda catalog: {provider: live}
        )
        outcome = refresh_one(info, write=True)
        module.clear_catalog_cache()
        after = load_catalog(info).available_datasets
        assert outcome.status == "ok", outcome.detail
        assert outcome.removed_ids == [retired], "it is still reported as gone"
        assert {retired, "brand-new"} <= set(after)

    @pytest.mark.parametrize("provider", ["radar", "s3", "sentinel_hub"])
    def test_an_unchanged_list_leaves_the_file_alone(
        self, provider, tmp_path, monkeypatch
    ):
        """Writing it would only change the quotes and the indentation."""
        info, _module, dst = _catalog_copy(provider, tmp_path, monkeypatch)
        path = dst / "_index.yaml" if dst.is_dir() else dst
        before = path.read_bytes()
        live = refresh_mod._bundled_ids(load_catalog(info), provider)
        monkeypatch.setitem(
            refresh_mod._REFRESHERS, provider, lambda catalog: {provider: live}
        )
        outcome = refresh_one(info, write=True)
        assert (outcome.status, outcome.written) == ("ok", "")
        assert outcome.detail == "the index is up to date"
        assert path.read_bytes() == before


class TestRunWriter:
    """Tests for _run_writer."""

    def _info(self, tmp_path, monkeypatch):
        """Point a provider at a folder with one YAML and one gzipped index."""
        (tmp_path / "_index.yaml").write_text(
            "ids: ['a', 'b']\nmore: {x: 1}\n", "utf-8"
        )
        (tmp_path / "side.json.gz").write_bytes(gzip.compress(b'{"a": 1}', mtime=1))
        monkeypatch.setattr(
            refresh_mod, "_index_path", lambda info: tmp_path / "_index.yaml"
        )
        return _info("stac")

    def test_the_same_content_leaves_every_file_alone(self, tmp_path, monkeypatch):
        """Other quotes, another order and another gzip date are no change."""
        info = self._info(tmp_path, monkeypatch)
        before = refresh_mod._index_files(tmp_path)

        def writer(info, grouped):
            (tmp_path / "_index.yaml").write_text("ids:\n- b\n- a\nmore:\n  x: 1\n")
            (tmp_path / "side.json.gz").write_bytes(gzip.compress(b'{"a":1}', mtime=2))
            return "path"

        assert refresh_mod._run_writer(info, writer, {}) == ""
        assert refresh_mod._index_files(tmp_path) == before

    def test_a_change_beside_the_ids_is_kept(self, tmp_path, monkeypatch):
        """`openeo` also stores its processes, and `radar` coordinates."""
        info = self._info(tmp_path, monkeypatch)
        text = "ids: [a, b]\nmore: {x: 2}\n"

        def writer(info, grouped):
            (tmp_path / "_index.yaml").write_text(text, "utf-8")
            return "path"

        assert refresh_mod._run_writer(info, writer, {}) == "path"
        assert (tmp_path / "_index.yaml").read_text("utf-8") == text

    def test_a_writer_that_fails_halfway_changes_nothing(self, tmp_path, monkeypatch):
        """The first file was already written when the second one failed."""
        info = self._info(tmp_path, monkeypatch)
        before = refresh_mod._index_files(tmp_path)

        def writer(info, grouped):
            (tmp_path / "_index.yaml").write_text("ids: []\n", "utf-8")
            raise OSError("no answer")

        with pytest.raises(OSError, match="no answer"):
            refresh_mod._run_writer(info, writer, {})
        assert refresh_mod._index_files(tmp_path) == before


class TestReadSiblingIndex:
    """Tests for _read_sibling_index."""

    def test_reads_back_what_was_written(self, tmp_path):
        """The value comes back without its block name."""
        (tmp_path / "side.yaml").write_text("available: {'00060': {}}", "utf-8")
        catalog = tmp_path / "x_data_catalog.yaml"
        rows = refresh_mod._read_sibling_index(catalog, "side.yaml")
        assert rows == {"00060": {}}

    def test_a_missing_or_empty_file_gives_none(self, tmp_path):
        """Before the first write there is nothing to compare with."""
        (tmp_path / "empty.yaml").write_text("", "utf-8")
        assert refresh_mod._read_sibling_index(tmp_path, "empty.yaml") is None
        assert refresh_mod._read_sibling_index(tmp_path, "absent.yaml") is None


class TestCuratedCollectionIds:
    """Tests for _curated_collection_ids."""

    def test_returns_curated_collection_ids(self):
        """Every curated STAC record contributes its upstream collection id."""
        from earthlens.cli.adapter import load_catalog

        ids = _curated_collection_ids(load_catalog(_info("stac")))
        assert ids and all(isinstance(i, str) for i in ids), "non-empty str ids"
        assert ids == sorted(set(ids)), "sorted + de-duplicated"


_WTMP_DDS = (
    "Dataset {\n  Sequence {\n    Float32 ATMP;\n    Float32 WTMP;\n  } s;\n} s;\n"
)


def _raise_dds_error(record):
    """A variable-lister stand-in that fails the way a bad `.dds` fetch would."""
    raise RuntimeError("dds fetch failed")


def _lister_fails_on_bad(record):
    """A lister that fails for the 'bad' dataset and serves WTMP for the rest."""
    if record.dataset_id == "bad":
        raise RuntimeError("dds fetch failed")
    return {"WTMP"}


class TestAuditOne:
    """Tests for audit_one."""

    def test_unsupported_provider(self):
        """A provider with no refresher reports 'unsupported'."""
        assert audit_one(_info("gdacs")).status == "unsupported"

    def test_reports_broken_and_untracked(self, monkeypatch):
        """Curated ids absent live are 'broken'; live ids off-index 'untracked'."""
        monkeypatch.setattr(
            stac_cli,
            "get_json",
            lambda url: {"collections": [{"id": "only-live"}], "links": []},
        )
        outcome = audit_one(_info("stac"))
        assert outcome.status == "ok", "audit ran"
        assert outcome.broken, "curated collections not in the tiny live set are broken"
        assert outcome.untracked == ["only-live"], "live id absent from index"

    def test_network_error_is_captured(self, monkeypatch):
        """A failed request reports 'error' rather than raising."""

        def boom(url):
            raise RuntimeError("connection refused")

        monkeypatch.setattr(stac_cli, "get_json", boom)
        outcome = audit_one(_info("stac"))
        assert outcome.status == "error", "failure captured, not raised"
        assert "connection refused" in outcome.detail, "reason preserved"

    @pytest.mark.parametrize("provider", ["cmems", "earthdata", "ecmwf", "jaxa"])
    def test_nothing_is_broken_when_the_live_list_equals_the_index(
        self, provider, monkeypatch
    ):
        """`curated_ids` gives the ids of the provider, not our own names."""
        info = _info(provider)
        live = refresh_mod._bundled_ids(load_catalog(info), provider)
        monkeypatch.setitem(
            refresh_mod._REFRESHERS, provider, lambda catalog: {provider: live}
        )
        outcome = audit_one(info)
        assert outcome.status == "ok", outcome.detail
        assert (outcome.broken, outcome.untracked) == ([], [])

    def test_variable_drift_flags_a_recased_variable(self, monkeypatch):
        """A curated variable the server re-cased (wtmp -> WTMP) is drift (#1129)."""
        erddap_cli = pytest.importorskip("earthlens.erddap.cli")
        _earthlens_erddap_catalog = pytest.importorskip("earthlens.erddap.catalog")
        Dataset = _earthlens_erddap_catalog.Dataset

        record = Dataset(
            server_url="https://x/erddap",
            dataset_id="cwwcNDBCMet",
            protocol="tabledap",
            variables=["wtmp"],
        )
        catalog = SimpleNamespace(
            datasets={"cwwcNDBCMet": record}, available_datasets=["cwwcNDBCMet"]
        )
        monkeypatch.setattr(refresh_mod, "load_catalog", lambda info: catalog)
        monkeypatch.setitem(
            refresh_mod._REFRESHERS,
            "erddap",
            lambda cat: {"https://x/erddap": ["cwwcNDBCMet"]},
        )
        monkeypatch.setattr(erddap_cli, "get_text", lambda url: _WTMP_DDS)
        outcome = audit_one(_info("erddap"))
        assert outcome.status == "ok", "id audit ran"
        assert outcome.broken == [], "no id-level drift"
        assert outcome.variable_status == "ok"
        assert outcome.variable_drift == ["cwwcNDBCMet:wtmp"], (
            "re-cased variable flagged"
        )

    def test_provider_without_variable_lister_reports_unsupported(self, monkeypatch):
        """A provider with no variable-lister never reports a false variable ok."""
        assert "stac" not in refresh_mod._VARIABLE_LISTERS, (
            "stac gained a variable-lister; pick a provider that still lacks one"
        )
        monkeypatch.setattr(
            stac_cli,
            "get_json",
            lambda url: {"collections": [{"id": "x"}], "links": []},
        )
        outcome = audit_one(_info("stac"))
        assert outcome.status == "ok"
        assert outcome.variable_status == "unsupported"


class TestAuditVariables:
    """Tests for the variable-drift dimension (_audit_variables)."""

    @staticmethod
    def _catalog(**variables_by_key):
        """A fake catalog whose records carry the given variable lists."""
        datasets = {
            key: SimpleNamespace(variables=list(names), dataset_id=key)
            for key, names in variables_by_key.items()
        }
        return SimpleNamespace(datasets=datasets)

    def test_unsupported_when_no_lister(self):
        """A provider with no variable-lister reports 'unsupported'."""
        assert "gdacs" not in refresh_mod._VARIABLE_LISTERS, (
            "gdacs gained a variable-lister; pick a provider that still lacks one"
        )
        status, drift, detail = refresh_mod._audit_variables(
            self._catalog(a=["x"]), "gdacs"
        )
        assert status == "unsupported"
        assert drift == []

    def test_reports_drift_for_unserved_variable(self, monkeypatch):
        """A curated variable the provider no longer serves is drift."""
        monkeypatch.setitem(
            refresh_mod._VARIABLE_LISTERS, "erddap", lambda rec: {"WTMP"}
        )
        status, drift, detail = refresh_mod._audit_variables(
            self._catalog(cwwcNDBCMet=["wtmp"]), "erddap"
        )
        assert status == "ok"
        assert drift == ["cwwcNDBCMet:wtmp"], "re-cased variable reported as drift"

    def test_no_drift_when_all_served(self, monkeypatch):
        """A curated variable still served is not drift."""
        monkeypatch.setitem(
            refresh_mod._VARIABLE_LISTERS, "erddap", lambda rec: {"WTMP", "ATMP"}
        )
        status, drift, detail = refresh_mod._audit_variables(
            self._catalog(cwwcNDBCMet=["WTMP"]), "erddap"
        )
        assert status == "ok"
        assert drift == []

    def test_fetch_error_is_captured(self, monkeypatch):
        """A lister that raises reports 'error' and names the dataset, never propagates."""
        monkeypatch.setitem(refresh_mod._VARIABLE_LISTERS, "erddap", _raise_dds_error)
        status, drift, detail = refresh_mod._audit_variables(
            self._catalog(x=["v"]), "erddap"
        )
        assert status == "error"
        assert drift == []
        assert "x" in detail, "the failed dataset is named in the detail"

    def test_partial_failure_keeps_other_datasets_drift(self, monkeypatch):
        """One dataset's fetch failure never discards drift found for the others."""
        monkeypatch.setitem(
            refresh_mod._VARIABLE_LISTERS, "erddap", _lister_fails_on_bad
        )
        status, drift, detail = refresh_mod._audit_variables(
            self._catalog(good=["wtmp"], bad=["v"]), "erddap"
        )
        assert status == "error", "the failed dataset marks the dimension errored"
        assert drift == ["good:wtmp"], "the good dataset's drift is still reported"
        assert "bad" in detail, "the failed dataset is named"

    def test_dataset_without_variables_is_skipped(self, monkeypatch):
        """A curated row with no `variables` is skipped, not fetched or flagged."""
        seen: list[str] = []

        def _lister(record):
            seen.append(record.dataset_id)
            return {"keep"}

        monkeypatch.setitem(refresh_mod._VARIABLE_LISTERS, "erddap", _lister)
        status, drift, detail = refresh_mod._audit_variables(
            self._catalog(empty=[], kept=["keep"]), "erddap"
        )
        assert status == "ok", "the variable-less row keeps the audit ok"
        assert drift == [], "the variable-less row adds no drift"
        assert seen == ["kept"], "the variable-less row was not fetched"

    def test_retired_dataset_is_not_variable_audited(self, monkeypatch):
        """A curated id absent from `live` (id drift) is skipped, not re-fetched."""
        seen: list[str] = []

        def _lister(record):
            seen.append(record.dataset_id)
            return {"WTMP"}

        monkeypatch.setitem(refresh_mod._VARIABLE_LISTERS, "erddap", _lister)
        status, drift, detail = refresh_mod._audit_variables(
            self._catalog(retired=["wtmp"], alive=["WTMP"]), "erddap", live={"alive"}
        )
        assert status == "ok", "the retired id keeps the audit ok"
        assert detail == "", "the retired id makes no variable error"
        assert seen == ["alive"], "the retired dataset's .dds was not fetched"


class TestAuditOutcome:
    """Tests for AuditOutcome."""

    def test_to_dict_exposes_broken(self):
        """to_dict carries the broken-drift list."""
        assert AuditOutcome("stac", "ok", broken=["gone"]).to_dict()["broken"] == [
            "gone"
        ]

    def test_to_dict_carries_variable_dimension(self):
        """to_dict exposes variable_status, variable_drift, and variable_detail."""
        data = AuditOutcome(
            "erddap",
            "ok",
            variable_status="error",
            variable_drift=["cwwcNDBCMet:wtmp"],
            variable_detail="bad: 404",
        ).to_dict()
        assert data["variable_status"] == "error"
        assert data["variable_drift"] == ["cwwcNDBCMet:wtmp"]
        assert data["variable_detail"] == "bad: 404"


class TestRefreshOutcome:
    """Tests for RefreshOutcome."""

    def test_to_dict_round_trips_fields(self):
        """to_dict exposes every field for JSON output."""
        outcome = RefreshOutcome("stac", "ok", live_count=3, new_ids=["c"])
        data = outcome.to_dict()
        assert data["status"] == "ok" and data["new_ids"] == ["c"]
        assert data["provider"] == "stac", "provider carried"


class TestRefreshOne:
    """Tests for refresh_one."""

    def test_unsupported_provider(self):
        """A provider with no refresher reports 'unsupported' (no network)."""
        outcome = refresh_one(_info("gdacs"))
        assert outcome.status == "unsupported", "gdacs has no live endpoint"

    def test_ok_with_mocked_live_index(self, monkeypatch):
        """A live fetch diffs against the bundled index and reports 'ok'."""
        monkeypatch.setattr(
            stac_cli,
            "get_json",
            lambda url: {
                "collections": [{"id": "new-x"}, {"id": "new-y"}],
                "links": [],
            },
        )
        outcome = refresh_one(_info("stac"))
        assert outcome.status == "ok", "live fetch succeeded"
        assert outcome.live_count == 2, "two distinct live ids"
        assert set(outcome.new_ids) == {"new-x", "new-y"}, "both absent from bundle"

    def test_pagination_is_followed(self, monkeypatch):
        """`rel=next` links are followed to gather every page."""

        def fake(url):
            if "page2" not in url:
                return {
                    "collections": [{"id": "a"}],
                    "links": [{"rel": "next", "href": url + "?page2"}],
                }
            return {"collections": [{"id": "b"}], "links": []}

        monkeypatch.setattr(stac_cli, "get_json", fake)
        outcome = refresh_one(_info("stac"))
        assert {"a", "b"} <= set(outcome.new_ids), "both pages gathered"

    def test_network_error_is_captured(self, monkeypatch):
        """A failed request reports 'error' rather than raising."""

        def boom(url):
            raise RuntimeError("connection refused")

        monkeypatch.setattr(stac_cli, "get_json", boom)
        outcome = refresh_one(_info("stac"))
        assert outcome.status == "error", "failure captured, not raised"
        assert "connection refused" in outcome.detail, "reason preserved"


class TestBiodiversityRefreshers:
    """Tests for the gbif / obis / wdpa / iucn refreshers (no network).

    The cluster catalogs follow the s3 pattern: the curated `available_datasets:`
    plus the catalog's `datasets:` keys *are* the universe — no anonymous live
    endpoint enumerates GBIF taxa or Protected Planet countries. Each refresher
    returns the combined sorted set so audit reports zero drift on a clean tree.
    """

    @pytest.mark.parametrize("provider", ["gbif", "obis", "wdpa", "iucn"])
    def test_refresh_reports_ok_with_curated_universe(self, provider):
        """Each cluster backend reports ok and counts the curated universe."""
        outcome = refresh_one(_info(provider))
        assert outcome.status == "ok", f"{provider} refresh ran: {outcome.detail}"
        assert outcome.live_count > 0, f"{provider} live universe is non-empty"

    @pytest.mark.parametrize("provider", ["gbif", "obis", "wdpa", "iucn"])
    def test_audit_reports_zero_drift_on_clean_catalog(self, provider):
        """Audit confirms the curated rows match the curated universe."""
        outcome = audit_one(_info(provider))
        assert outcome.status == "ok", f"{provider} audit ran: {outcome.detail}"
        assert outcome.broken == [], f"{provider} curated rows resolve upstream"
        assert outcome.untracked == [], f"{provider} no untracked drift"
