"""Unit tests for `earthlens.cmems.catalog`."""

from __future__ import annotations

from pathlib import Path

import pytest

from earthlens.cmems import Catalog, Dataset, Variable
from earthlens.cmems.catalog import (
    CATALOG_PATH,
    TemporalCoverage,
    _load_catalog_data,
    _yaml_files_for,
    clear_catalog_cache,
)


@pytest.fixture(autouse=True)
def _clear_cache_around_each_test():
    """Reset the module-level parse cache so tmp-file rewrites work."""
    clear_catalog_cache()
    yield
    clear_catalog_cache()


@pytest.mark.cmems
class TestCatalogBundledYaml:
    """The bundled `catalog/` directory parses and is non-empty."""

    def test_bundled_catalog_path_exists(self):
        """`CATALOG_PATH` points at the real shipped catalog directory."""
        assert CATALOG_PATH.is_dir(), f"bundled catalog dir missing: {CATALOG_PATH}"
        assert (CATALOG_PATH / "_index.yaml").is_file(), "missing _index.yaml"

    def test_default_construction_loads_yaml(self):
        """`Catalog()` with no args loads the bundled catalog directory."""
        cat = Catalog()
        assert len(cat.datasets) > 0, "bundled catalog should have at least one dataset"

    def test_available_datasets_populated(self):
        """The informational `available_datasets` index round-trips."""
        cat = Catalog()
        assert isinstance(cat.available_datasets, list)
        assert any("phy" in d or "sst" in d.lower() for d in cat.available_datasets), (
            "expected at least one physics or SST dataset id, got "
            f"{cat.available_datasets[:5]!r}"
        )

    def test_curated_is_subset_of_available(self):
        """Every curated dataset id is a member of `available_datasets`."""
        cat = Catalog()
        missing = set(cat.datasets) - set(cat.available_datasets)
        assert not missing, (
            f"curated datasets absent from available_datasets: {sorted(missing)[:5]}"
        )

    def test_curated_glorys_present(self):
        """The curated GLORYS12 dataset row resolves end-to-end."""
        cat = Catalog()
        ds = cat.get_dataset("cmems_mod_glo_phy_my_0.083deg_P1D-m")
        assert ds.cadence == "daily", (
            f"GLORYS12 cadence should be daily, got {ds.cadence!r}"
        )
        assert ds.domain == "global", (
            f"GLORYS12 domain should be global, got {ds.domain!r}"
        )
        assert "thetao" in ds.variables, (
            f"GLORYS12 should expose thetao; got {list(ds.variables)}"
        )

    def test_get_variable_known_pair(self):
        """`get_variable` resolves a `(dataset, variable)` pair."""
        v = Catalog().get_variable("cmems_mod_glo_phy_my_0.083deg_P1D-m", "thetao")
        assert v.units == "degrees_C", (
            f"thetao units should be degrees_C, got {v.units!r}"
        )
        assert v.long_name.startswith("Sea water potential temperature"), (
            f"long_name not preserved: {v.long_name!r}"
        )

    def test_get_variable_unknown_dataset(self):
        """Unknown dataset id raises KeyError."""
        with pytest.raises(KeyError):
            Catalog().get_variable("not-a-real-dataset", "thetao")

    def test_get_variable_unknown_variable(self):
        """Unknown variable under a known dataset raises KeyError."""
        with pytest.raises(KeyError):
            Catalog().get_variable(
                "cmems_mod_glo_phy_my_0.083deg_P1D-m", "not-a-real-var"
            )


@pytest.mark.cmems
class TestTemporalCoverageDateCoercion:
    """`TemporalCoverage` accepts both ISO strings and `datetime.date`."""

    def test_string_passthrough(self):
        """String dates round-trip as strings."""
        tc = TemporalCoverage(start="1993-01-01", end="2024-12-31")
        assert tc.start == "1993-01-01"
        assert tc.end == "2024-12-31"

    def test_datetime_date_coerced_to_iso(self):
        """PyYAML-style `datetime.date` is coerced to ISO."""
        import datetime as dt

        tc = TemporalCoverage(start=dt.date(2007, 1, 1), end=None)
        assert tc.start == "2007-01-01", f"date not coerced to ISO; got {tc.start!r}"
        assert tc.end is None, "end=None must round-trip as None"


@pytest.mark.cmems
class TestYamlFilesFor:
    """`_yaml_files_for` resolves a catalog path to its contributing files."""

    def test_directory_globs_yaml_sorted(self, tmp_path: Path):
        """A directory returns its `*.yaml` siblings, sorted."""
        (tmp_path / "b.yaml").write_text("datasets: {}\n")
        (tmp_path / "a.yaml").write_text("datasets: {}\n")
        (tmp_path / "notes.txt").write_text("ignore me\n")
        files = _yaml_files_for(tmp_path)
        assert [f.name for f in files] == [
            "a.yaml",
            "b.yaml",
        ], f"expected sorted *.yaml only, got {[f.name for f in files]}"

    def test_single_file_returns_itself(self, tmp_path: Path):
        """An existing single file returns just that file."""
        target = tmp_path / "one.yaml"
        target.write_text("datasets: {}\n")
        assert _yaml_files_for(target) == [target], (
            f"single file should return [itself], got {_yaml_files_for(target)!r}"
        )

    def test_missing_path_raises_valueerror(self, tmp_path: Path):
        """A path that is neither a dir nor an existing file fails loud."""
        missing = tmp_path / "nope" / "missing.yaml"
        with pytest.raises(ValueError, match="does not exist") as exc:
            _yaml_files_for(missing)
        assert "missing.yaml" in str(exc.value), (
            f"error should name the bad path, got {exc.value}"
        )


@pytest.mark.cmems
class TestCatalogLoaderEdgeCases:
    """Loader validates YAML structure before yielding."""

    def test_missing_datasets_block(self, tmp_path: Path):
        """A YAML with no `datasets:` block fails loud."""
        bad = tmp_path / "no_datasets.yaml"
        bad.write_text("available_products: []\n")
        with pytest.raises(ValueError, match="datasets"):
            _load_catalog_data(bad)

    def test_missing_catalog_path_raises(self, tmp_path: Path):
        """`_load_catalog_data` on a nonexistent path raises a clear error."""
        with pytest.raises(ValueError, match="does not exist"):
            _load_catalog_data(tmp_path / "absent-dir")

    def test_dataset_without_variables(self, tmp_path: Path):
        """A dataset entry without any `variables:` fails loud."""
        bad = tmp_path / "empty_vars.yaml"
        bad.write_text("datasets:\n  some-dataset:\n    product: P\n    title: T\n")
        with pytest.raises(ValueError, match="variables"):
            _load_catalog_data(bad)

    def test_variable_with_invalid_field(self, tmp_path: Path):
        """Pydantic rejects extra fields on the variable schema."""
        bad = tmp_path / "bad_var.yaml"
        bad.write_text(
            "datasets:\n"
            "  ds-1:\n"
            "    variables:\n"
            "      v:\n"
            "        units: m\n"
            "        long_name: ok\n"
            "        bogus_field: 1\n"
        )
        with pytest.raises(ValueError, match="bogus_field|extra"):
            _load_catalog_data(bad)

    def test_caching_re_reads_on_mtime_change(self, tmp_path: Path):
        """Mutating the YAML invalidates the per-mtime cache entry."""
        target = tmp_path / "cmems.yaml"
        target.write_text(
            "datasets:\n  ds-1:\n    variables:\n      v:\n        units: m\n"
        )
        first = _load_catalog_data(target)
        assert "ds-1" in first[1]

        import time

        time.sleep(0.01)
        target.write_text(
            "datasets:\n  ds-1:\n    variables:\n      v:\n        units: K\n"
        )
        second = _load_catalog_data(target)
        assert second[1]["ds-1"].variables["v"].units == "K", (
            "second read should pick up the rewritten unit"
        )


@pytest.mark.cmems
class TestVariableProperties:
    """`Variable` exposes `is_flux` from the typed marker."""

    def test_state_default(self):
        """`types` defaults to None and `is_flux` reports False."""
        v = Variable(units="K")
        assert v.is_flux is False, "default Variable should report is_flux == False"

    def test_flux_marker_routes(self):
        """Explicit `types='flux'` flips `is_flux` to True."""
        v = Variable(units="kg m-2 s-1", types="flux")
        assert v.is_flux is True, "Variable(types='flux') should report is_flux == True"


@pytest.mark.cmems
class TestTemporalCoverageSummary:
    """`TemporalCoverage` summarises as one range, never as nothing."""

    def test_a_bounded_range_reads_as_a_range(self):
        """Two dates are one fragment, not two independent ones."""
        coverage = TemporalCoverage(start="1993-01-01", end="2023-12-31")
        assert str(coverage) == "TemporalCoverage(1993-01-01 to 2023-12-31)"

    def test_an_open_end_reads_as_present(self):
        """A missing `end` is the rolling NRT case, not a missing value."""
        assert str(TemporalCoverage(start="2007-01-01")) == (
            "TemporalCoverage(2007-01-01 to present)"
        )

    def test_an_open_start_still_names_the_end(self):
        """A row pinned only at the end keeps the date it does have."""
        assert str(TemporalCoverage(end="2023-12-31")) == (
            "TemporalCoverage(start unknown to 2023-12-31)"
        )

    def test_no_dates_at_all_says_so(self):
        """Half the shipped rows pin neither date; an empty summary hides that."""
        assert str(TemporalCoverage()) == "TemporalCoverage(dates unknown)"

    def test_no_shipped_coverage_summarises_to_nothing(self):
        """The reason for the override: `TemporalCoverage()` on 560 real rows."""
        empty = [
            dataset_id
            for dataset_id, dataset in Catalog().datasets.items()
            if str(dataset.temporal) == "TemporalCoverage()"
        ]
        assert not empty, f"{len(empty)} rows still summarise to nothing: {empty[:5]}"


@pytest.mark.cmems
class TestShippedVariableUnits:
    """The shipped `units` values are units, not stringified `None`."""

    def test_no_variable_carries_the_string_none_as_its_unit(self):
        """`units: None` is unquoted YAML, so it parses as the text `'None'`."""
        offenders = [
            f"{dataset_id}.{name}"
            for dataset_id, dataset in Catalog().datasets.items()
            for name, variable in dataset.variables.items()
            if variable.units == "None"
        ]
        assert not offenders, (
            f"{len(offenders)} variables print a literal None unit: {offenders}"
        )


@pytest.mark.cmems
class TestUnservedDatasets1536:
    """Rows the provider no longer serves are removed/renamed (#1536)."""

    _REMOVED = (
        "antarctic_omi_si_extent",
        "antarctic_omi_si_extent_obs",
        "arctic_omi_si_extent",
        "arctic_omi_si_extent_obs",
        "blksea_omi_health_oxygen_trend_annual",
        "blksea_omi_tempsal_sst_area_averaged_anomalies",
        "blksea_omi_tempsal_sst_trend",
        "cmems_mod_blk_wav_my_2.5km-climatology_PT1M-m",
        "cmems_obs-mob_glo_phy-cur_my_0.25deg_P1D-m",
        "cmems_obs-mob_glo_phy-cur_my_0.25deg_P1M-m",
        "cmems_obs-mob_glo_phy-cur_my_0.25deg_PT1H-i",
        "cmems_obs-mob_glo_phy-sss_my_multi-oi_P1W",
        "cmems_obs-mob_glo_phy-sss_my_multi_P1D",
        "cmems_obs-mob_glo_phy-sss_my_multi_P1M",
        "cmems_obs-wave_glo_phy-swh_nrt_multi-l4-2deg_P1D-i",
        "global_omi_climate-variability_nino34_sst_anom",
        "global_omi_climate-variability_nino34_tzt_anom",
        "global_omi_health_carbon_co2_flux_integrated",
        "global_omi_health_carbon_ph_area_averaged",
        "global_omi_health_carbon_ph_trend",
        "global_omi_natlantic_amoc_26N_profile",
        "global_omi_natlantic_amoc_max26N_timeseries",
        "global_omi_tempsal_sst_area_averaged_anomalies",
        "global_omi_tempsal_sst_trend",
        "ibi_omi_seastate_extreme_var_swh_mean_and_anomaly",
        "ibi_omi_seastate_swi_anomaly",
        "ibi_omi_seastate_swi_mean_percentile",
        "medsea_omi_tempsal_sst_area_averaged_anomalies",
        "medsea_omi_tempsal_sst_trend",
        "omi_climate_sst_bal_area_averaged_anomalies",
        "omi_climate_sst_ist_arctic_anomaly",
        "omi_health_chl_baltic_oceancolour_area_averaged_mean",
        "omi_health_chl_baltic_oceancolour_trend",
        "omi_health_chl_blksea_oceancolour_area_averaged_mean",
        "omi_health_chl_blksea_oceancolour_trend",
        "omi_health_chl_global_oceancolour_trend",
        "omi_health_chl_medsea_oceancolour_area_averaged_mean",
        "omi_health_chl_medsea_oceancolour_trend",
        "MetO-NWS-WAV-RAN",
        "OMI_CIRCULATION_VOLTRANS_IBI_section_integrated_anomalies_AC",
        "OMI_CIRCULATION_VOLTRANS_IBI_section_integrated_anomalies_ALC",
        "OMI_CIRCULATION_VOLTRANS_IBI_section_integrated_anomalies_CC",
        "OMI_CIRCULATION_VOLTRANS_IBI_section_integrated_anomalies_N48",
        "OMI_CIRCULATION_VOLTRANS_IBI_section_integrated_anomalies_RTE",
        "cmems_mod_nws_wav_my_1.5km-3D_static",
        "global_omi_wmhe_northward_mht",
        "omi_climate_ohc_global_area_averaged_anomalies_0_2000",
        "omi_climate_ohc_global_area_averaged_anomalies_0_300",
        "omi_climate_ohc_global_area_averaged_anomalies_0_700",
        "omi_climate_sst_bal_trend",
        "omi_climate_sst_ist_arctic_area_averaged_anomalies",
        "omi_climate_sst_ist_arctic_trend",
        "omi_climate_thsl_global_area_averaged_anomalies_0_2000",
        "omi_climate_thsl_global_area_averaged_anomalies_0_700",
        "cci_obs-wave_glo_phy-swh_my_al-l3_PT1S",
        "cci_obs-wave_glo_phy-swh_my_c2-l3_PT1S",
        "cci_obs-wave_glo_phy-swh_my_en-l3_PT1S",
        "cci_obs-wave_glo_phy-swh_my_j1-l3_PT1S",
        "cci_obs-wave_glo_phy-swh_my_j2-l3_PT1S",
        "cci_obs-wave_glo_phy-swh_my_j3-l3_PT1S",
        "cmems_obs-wave_glo_phy-swh_my_cfo-l3_PT1S",
        "cmems_obs-wind_glo_phy_nrt_l3-metopa-ascat-asc-0.125deg_P1D-i",
        "cmems_obs-wind_glo_phy_nrt_l3-metopa-ascat-asc-0.25deg_P1D-i",
        "cmems_obs-wind_glo_phy_nrt_l3-metopa-ascat-des-0.125deg_P1D-i",
        "cmems_obs-wind_glo_phy_nrt_l3-metopa-ascat-des-0.25deg_P1D-i",
        "arctic_omi_tempsal_fwc",
        "cmems_obs-ins_glo_bgc-car_my_glodap-gridded_irr",
        "cmems_obs-ins_glo_bgc-car_my_glodap-obs_irr",
        "cmems_obs-ins_glo_bgc-car_my_socat-gridded_irr",
        "cmems_obs-ins_glo_bgc-car_my_socat-obs_irr",
        "global_omi_wmhe_heattrp",
        "global_omi_wmhe_voltrp",
    )

    _SUCCESSORS = (
        "omi_climate_si_antarctic_extent",
        "omi_climate_si_antarctic_extent_obs",
        "omi_climate_si_arctic_extent",
        "omi_climate_si_arctic_extent_obs",
        "omi_health_oxygen_blksea_trend_annual",
        "omi_climate_sst_blksea_area_averaged_anomalies",
        "omi_climate_sst_blksea_trend",
        "cmems_mod_blk_wav_my_2.5km-climatology_P1M-m",
        "cmems_obs-mob_glo_phy-cur_my_0.125deg_P1D-m",
        "cmems_obs-mob_glo_phy-cur_my_0.125deg_P1M-m",
        "cmems_obs-mob_glo_phy-cur_my_0.125deg_PT1H-i",
        "cmems_obs-mob_glo_phy-sal_my_multi-oi_P7D-c",
        "cmems_obs-mob_glo_phy-sss_my_multi_P1D-m",
        "cmems_obs-mob_glo_phy-sss_my_multi_P1M-m",
        "cmems_obs-wave_glo_phy-swh_nrt_multi-l4-0.5deg_PT6H-i",
        "omi_extreme_climvar_pacific_enso_sst_area_averaged_anomalies",
        "omi_extreme_climvar_pacific_enso_Tzt_anomaly",
        "omi_health_spco2_global_carbon_co2_flux_integrated",
        "omi_health_ph_global_ph_area_averaged_mean",
        "omi_health_ph_global_carbon_ph_trend",
        "omi_circulation_moc_atlantic_amoc_26n_profile",
        "omi_circulation_moc_atlantic_amoc_26n_profile_timeseries",
        "omi_climate_sst_global_area_averaged_anomalies",
        "omi_climate_sst_global_trend",
        "omi_extreme_wave_ibi_extreme_var_swh_mean_and_anomaly",
        "omi_extreme_storm_ibi_swi_anomaly",
        "omi_extreme_storm_ibi_swi_percentile",
        "omi_climate_sst_medsea_area_averaged_anomalies",
        "omi_climate_sst_medsea_trend",
        "omi_climate_sst_baltic_area_averaged_anomalies",
        "omi_climate_sst_arctic_anomaly",
        "omi_health_chl_baltic_area_averaged_mean",
        "omi_health_chl_baltic_trend",
        "omi_health_chl_blksea_area_averaged_mean",
        "omi_health_chl_blksea_trend",
        "omi_health_chl_global_trend",
        "omi_health_chl_medsea_area_averaged_mean",
        "omi_health_chl_medsea_trend",
        "cmems_mod_nws_wav_my_1.5km_PT1H-i",
        "omi_circulation_voltrans_ibi_section_integrated_anomalies_AC",
        "omi_circulation_voltrans_ibi_section_integrated_anomalies_ALC",
        "omi_circulation_voltrans_ibi_section_integrated_anomalies_CC",
        "omi_circulation_voltrans_ibi_section_integrated_anomalies_N48",
        "omi_circulation_voltrans_ibi_section_integrated_anomalies_RTE",
        "cmems_mod_nws_wav_my_1.5km_static",
        "omi_circulation_heattrp_global_northward_mht",
        "omi_climate_ohc_global_area_averaged_anomalies_2000",
        "omi_climate_ohc_global_area_averaged_anomalies_300",
        "omi_climate_ohc_global_area_averaged_anomalies_700",
        "omi_climate_sst_baltic_trend",
        "omi_climate_sst_arctic_area_averaged_anomalies",
        "omi_climate_sst_arctic_trend",
        "omi_climate_thsl_global_area_averaged_anomalies_2000",
        "omi_climate_thsl_global_area_averaged_anomalies_700",
        "cci_obs-wave_glo_phy-swh_my_l3_PT1S-i",
    )

    def test_removed_keys_are_absent(self):
        """No unserved dataset id is curated any more."""
        curated = Catalog().datasets
        assert not [k for k in self._REMOVED if k in curated]

    def test_successors_are_present(self):
        """Every live successor is curated under its new key."""
        curated = Catalog().datasets
        assert not [k for k in self._SUCCESSORS if k not in curated]

    def test_removed_ids_are_gone_from_the_index(self):
        """The informational available_datasets index drops the dead ids."""
        available = set(Catalog().available_datasets)
        assert not [k for k in self._REMOVED if k in available]
