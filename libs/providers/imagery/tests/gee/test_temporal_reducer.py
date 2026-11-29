"""Tests for `TemporalReducer` and the `temporal_reducer_for` resolver."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from earthlens.gee import reducers as reducers_module
from earthlens.gee.reducers import (
    LinearTrend,
    Max,
    Mean,
    Median,
    Min,
    Mode,
    Mosaic,
    Percentile,
    Reducer,
    SensSlope,
    Sum,
    TemporalReducer,
    temporal_reducer_for,
)

_CONVENIENCE = {
    "mean": Mean,
    "median": Median,
    "min": Min,
    "max": Max,
    "mode": Mode,
    "mosaic": Mosaic,
    "sum": Sum,
}


class _FakeCollection:
    """Records the convenience method dispatched to, and the generic reduce."""

    def __init__(self, band_names=("B4", "B3")):
        self.called: list[str] = []
        self.reduced_with = None
        self._band_names = list(band_names)

    def first(self):
        return self

    def bandNames(self):  # noqa: N802 - mirrors the Earth Engine method name
        return self._band_names

    def reduce(self, reducer):
        self.reduced_with = reducer
        return _FakeReduced(self)

    def __getattr__(self, item):
        def _call():
            self.called.append(item)
            return f"image-{item}"

        return _call


class _FakeReduced:
    """The image `reduce` returns, tracking the rename back to original bands."""

    def __init__(self, collection):
        self.collection = collection
        self.renamed_to = None

    def rename(self, names):
        self.renamed_to = names
        return self


def _stack(tmp_path, values):
    """Build a file-backed `DatasetCollection` of constant-valued rasters."""
    from pyramids.dataset import Dataset, DatasetCollection
    from pyramids.dataset.dataset import GeoReference

    geo = GeoReference(top_left_corner=(0.0, 2.0), cell_size=1.0, epsg=4326)
    paths = []
    for i, value in enumerate(values):
        path = str(tmp_path / f"t{i}.tif")
        Dataset.from_array(
            np.full((2, 2), value), geo_ref=geo, no_data_value=-9999.0, path=path
        )
        paths.append(path)
    return DatasetCollection.from_files(paths)


_TIMES = ["2020-01-01", "2020-02-01", "2020-03-01"]


@pytest.fixture
def fake_ee_reducer(monkeypatch):
    """Patch the reducers module's `ee` binding so no EE init is needed."""
    from earthlens.gee import reducers as reducers_module

    fake = SimpleNamespace(
        Reducer=SimpleNamespace(
            percentile=lambda qs: f"percentile-reducer-{qs}",
            linearFit=lambda: "linear-fit-reducer",
            sensSlope=lambda: "sens-slope-reducer",
        )
    )
    monkeypatch.setattr(reducers_module, "ee", fake)
    return fake


class _TrendGraph:
    """What the trend / sens-slope Earth Engine call graph recorded."""

    def __init__(self, band_names):
        self.band_names = list(band_names)
        self.time_source = None
        self.time_divisor = None
        self.time_band_name = None
        self.cast_to_double = False
        self.reduce_inputs: list[list[str]] = []
        self.fit_band_names: list[str] = []
        self.reducer = None
        self.slope_band = None
        self.toBands_prefixed: list[str] | None = None
        self.final_rename: list[str] | None = None


class _GraphBand:
    """The band `metadata(...)` returns, carrying the time-axis scaling."""

    def __init__(self, graph):
        self._graph = graph

    def divide(self, divisor):
        self._graph.time_divisor = divisor
        return self

    def rename(self, name):
        self._graph.time_band_name = name
        return self


class _GraphImage:
    """A stamped scene, or the per-band slope image after `reduce`."""

    def __init__(self, graph):
        self._graph = graph
        self.band_name = None

    def metadata(self, field):  # noqa: N802 - mirrors the Earth Engine method
        self._graph.time_source = field
        return _GraphBand(self._graph)

    def addBands(self, band):  # noqa: N802 - mirrors the Earth Engine method
        return self

    def toDouble(self):  # noqa: N802 - mirrors the Earth Engine method
        # Record that the stamped scene was cast to a common floating type, so a
        # future removal of the homogeneity cast fails this non-e2e test rather
        # than only the live lane.
        self._graph.cast_to_double = True
        return self

    def select(self, bands):
        self._graph.slope_band = list(bands)
        return self

    def rename(self, names):
        # The per-band slope's single-band rename: record which value band this
        # slope image ends up carrying, so `toBands` can index-prefix it and the
        # positional rename can be checked for a count / order mismatch.
        self.band_name = list(names)[0]
        self._graph.fit_band_names.append(self.band_name)
        return self


class _GraphReducible:
    """The two-band `[time, value]` collection handed to the reducer."""

    def __init__(self, graph):
        self._graph = graph

    def reduce(self, reducer):
        self._graph.reducer = reducer
        return _GraphImage(self._graph)


class _GraphStacked:
    """The collection after the time band is mapped onto every scene."""

    def __init__(self, graph):
        self._graph = graph

    def map(self, func):
        # The second map in the trend path casts every stamped scene to double;
        # drive it over one scene so `_to_double` runs and records the cast.
        func(_GraphImage(self._graph))
        return self

    def select(self, bands):
        self._graph.reduce_inputs.append(list(bands))
        return _GraphReducible(self._graph)


class _GraphList:
    """Stands in for an `ee.List` and the server-side band-name list."""

    def __init__(self, graph, items):
        self._graph = graph
        self._items = list(items)

    def add(self, item):
        self._items.append(item)
        return self

    def map(self, func):
        # Map the per-band fit over EVERY band name, as `ee.List.map` does, so
        # the multi-band fan-out is exercised instead of one hardcoded band.
        return _GraphList(self._graph, [func(item) for item in self._items])

    def __iter__(self):
        return iter(self._items)


class _GraphComposite:
    """The collection `fromImages` builds, flattened back to the value bands."""

    def __init__(self, graph, images):
        self._graph = graph
        self._images = list(images)
        self._prefixed: list[str] = []

    def toBands(self):  # noqa: N802 - mirrors the Earth Engine method
        # `toBands` names each single-band image `"<index>_<band>"` in list
        # order — the contract the positional rename then relies on.
        self._prefixed = [
            f"{i}_{image.band_name}" for i, image in enumerate(self._images)
        ]
        self._graph.toBands_prefixed = list(self._prefixed)
        return self

    def rename(self, names):
        # EE's rename is positional and needs one name per band, so a fan-out
        # that produced the wrong number of slope images blows up here rather
        # than silently echoing the band names back (the old tautology).
        names = list(names)
        if len(names) != len(self._prefixed):
            raise ValueError(
                f"toBands produced {len(self._prefixed)} band(s) but rename got "
                f"{len(names)} name(s)"
            )
        self._graph.final_rename = names
        return self


class _GraphCollection:
    """The source collection the trend path reduces."""

    def __init__(self, graph):
        self._graph = graph

    def first(self):
        return self

    def bandNames(self):  # noqa: N802 - mirrors the Earth Engine method
        return _GraphList(self._graph, self._graph.band_names)

    def map(self, func):
        func(_GraphImage(self._graph))
        return _GraphStacked(self._graph)


def _trend_fake_ee(graph):
    """An `ee` stand-in that records the trend path's call graph into `graph`."""
    return SimpleNamespace(
        Image=lambda image: (
            image if isinstance(image, _GraphImage) else _GraphImage(graph)
        ),
        String=lambda value: value,
        List=lambda items: _GraphList(graph, items),
        ImageCollection=SimpleNamespace(
            fromImages=lambda images: _GraphComposite(graph, images)
        ),
        Reducer=SimpleNamespace(
            linearFit=lambda: "linear-fit-reducer",
            sensSlope=lambda: "sens-slope-reducer",
        ),
    )


class TestTrendStampsTimeBand:
    """The EE trend path fits a slope over time, not band-against-band."""

    def test_linear_trend_stamps_time_and_fits_time_value(self, monkeypatch):
        """`trend` adds a day-scaled time band and fits `[time, value]` per band."""
        graph = _TrendGraph(["B4", "B3"])
        monkeypatch.setattr(reducers_module, "ee", _trend_fake_ee(graph))
        LinearTrend().apply_ee(_GraphCollection(graph))
        assert graph.time_source == "system:time_start"
        assert graph.time_divisor == 1000 * 60 * 60 * 24
        assert graph.time_band_name == "time"
        # Every stamped scene is cast to a common floating type, so Earth Engine
        # sees a homogeneous collection rather than per-value byte types:
        assert graph.cast_to_double is True
        # The fit runs once per value band, each against the time band, in order:
        assert graph.reduce_inputs == [["time", "B4"], ["time", "B3"]]
        assert graph.fit_band_names == ["B4", "B3"]
        assert graph.reducer == "linear-fit-reducer"
        assert graph.slope_band == ["scale"]
        # `toBands` yields one index-prefixed band per slope image and the
        # positional rename (count-checked) maps them back to the value bands:
        assert graph.toBands_prefixed == ["0_B4", "1_B3"]
        assert graph.final_rename == ["B4", "B3"]

    def test_sens_slope_stamps_time_and_selects_the_slope_band(self, monkeypatch):
        """`sens_slope` uses `sensSlope` and selects its `slope` output band."""
        graph = _TrendGraph(["B4", "B3"])
        monkeypatch.setattr(reducers_module, "ee", _trend_fake_ee(graph))
        SensSlope().apply_ee(_GraphCollection(graph))
        assert graph.time_source == "system:time_start"
        assert graph.cast_to_double is True
        assert graph.reduce_inputs == [["time", "B4"], ["time", "B3"]]
        assert graph.fit_band_names == ["B4", "B3"]
        assert graph.reducer == "sens-slope-reducer"
        assert graph.slope_band == ["slope"]
        assert graph.toBands_prefixed == ["0_B4", "1_B3"]
        assert graph.final_rename == ["B4", "B3"]

    def test_trend_fans_out_over_every_band_of_a_wider_stack(self, monkeypatch):
        """A three-band stack fits three slopes, kept in input order."""
        graph = _TrendGraph(["red", "green", "blue"])
        monkeypatch.setattr(reducers_module, "ee", _trend_fake_ee(graph))
        LinearTrend().apply_ee(_GraphCollection(graph))
        assert graph.fit_band_names == ["red", "green", "blue"]
        assert len(graph.reduce_inputs) == len(graph.band_names)
        assert graph.toBands_prefixed == ["0_red", "1_green", "2_blue"]
        assert graph.final_rename == ["red", "green", "blue"]

    def test_a_band_count_mismatch_breaks_the_positional_rename(self):
        """A fan-out that drops a band fails the `toBands().rename()` contract.

        Guards the guard: the strengthened fake models EE's positional rename,
        so one slope image against two value bands raises rather than silently
        echoing the names back.
        """
        graph = _TrendGraph(["B4", "B3"])
        slope = _GraphImage(graph)
        slope.band_name = "B4"
        composite = _GraphComposite(graph, _GraphList(graph, [slope]))
        bands = composite.toBands()
        with pytest.raises(ValueError, match="band"):
            bands.rename(["B4", "B3"])


class TestTemporalReducerHierarchy:
    """The convenience and parameterised reducers are `TemporalReducer`s."""

    @pytest.mark.parametrize("cls", list(_CONVENIENCE.values()))
    def test_convenience_reducers_are_temporal(self, cls):
        """Each band-name-preserving reducer is a `TemporalReducer`."""
        assert isinstance(cls(), TemporalReducer)

    def test_percentile_and_trend_are_temporal(self):
        """`Percentile`, `LinearTrend` and `SensSlope` are `TemporalReducer`s too."""
        assert isinstance(Percentile(q=90), TemporalReducer)
        assert isinstance(LinearTrend(), TemporalReducer)
        assert isinstance(SensSlope(), TemporalReducer)


class TestApplyEe:
    """`apply_ee` collapses an `ee.ImageCollection` to one `ee.Image`."""

    @pytest.mark.parametrize("name", [n for n in _CONVENIENCE if n != "mosaic"])
    def test_zero_arg_names_dispatch_to_convenience_method(self, name):
        """The seven names call the collection's own band-preserving method."""
        collection = _FakeCollection()
        image = temporal_reducer_for(name).apply_ee(collection)
        assert image == f"image-{name}"
        assert collection.called == [name]

    def test_apply_ee_matches_calling_the_reducer(self):
        """`apply_ee` is the same dispatch the old `reducer(collection)` used."""
        collection = _FakeCollection()
        assert Mean().apply_ee(collection) == Mean()(_FakeCollection())

    def test_percentile_restores_original_band_names(self, fake_ee_reducer):
        """A percentile reduces generically, then renames bands back."""
        collection = _FakeCollection(band_names=["SR_B4", "SR_B3"])
        reduced = Percentile(q=90).apply_ee(collection)
        assert collection.reduced_with == "percentile-reducer-[90.0]"
        assert reduced.renamed_to == ["SR_B4", "SR_B3"]

    def test_trend_fits_a_time_band(self, monkeypatch):
        """`trend` fits `[time, value]` with `linearFit`, not band-against-band."""
        graph = _TrendGraph(["B4"])
        monkeypatch.setattr(reducers_module, "ee", _trend_fake_ee(graph))
        LinearTrend().apply_ee(_GraphCollection(graph))
        assert graph.reduce_inputs == [["time", "B4"]]
        assert graph.reducer == "linear-fit-reducer"
        assert graph.slope_band == ["scale"]

    def test_sens_slope_fits_a_time_band(self, monkeypatch):
        """`sens_slope` fits `[time, value]` with `sensSlope`, selecting `slope`."""
        graph = _TrendGraph(["B4"])
        monkeypatch.setattr(reducers_module, "ee", _trend_fake_ee(graph))
        SensSlope().apply_ee(_GraphCollection(graph))
        assert graph.reduce_inputs == [["time", "B4"]]
        assert graph.reducer == "sens-slope-reducer"
        assert graph.slope_band == ["slope"]


class TestReduceStack:
    """`reduce_stack` collapses a pyramids scene stack client-side."""

    def test_median_over_the_stack(self, tmp_path):
        """The median of [1, 5, 9] per pixel is 5."""
        stack = _stack(tmp_path, [1.0, 5.0, 9.0])
        reduced = temporal_reducer_for("median").reduce_stack(stack, _TIMES)
        assert np.asarray(reduced.io.read_array()).ravel()[0] == pytest.approx(5.0)

    def test_percentile_over_the_stack(self, tmp_path):
        """The 90th percentile of [1, 5, 9] per pixel is 8.2."""
        stack = _stack(tmp_path, [1.0, 5.0, 9.0])
        reduced = temporal_reducer_for("p90").reduce_stack(stack, _TIMES)
        assert np.asarray(reduced.io.read_array()).ravel()[0] == pytest.approx(8.2)

    def test_trend_over_the_stack(self, tmp_path):
        """A rising stack has a positive per-pixel slope."""
        stack = _stack(tmp_path, [1.0, 5.0, 9.0])
        reduced = temporal_reducer_for("trend").reduce_stack(stack, _TIMES)
        assert np.asarray(reduced.io.read_array()).ravel()[0] > 0

    def test_sens_slope_over_the_stack(self, tmp_path):
        """A rising stack has a positive per-pixel Theil-Sen slope."""
        stack = _stack(tmp_path, [1.0, 5.0, 9.0])
        reduced = temporal_reducer_for("sens_slope").reduce_stack(stack, _TIMES)
        assert np.asarray(reduced.io.read_array()).ravel()[0] > 0

    def test_sens_slope_matches_pyramids_reduce_time(self, tmp_path):
        """`reduce_stack` routes to pyramids' `op="sens_slope"` over one window."""
        import pandas as pd

        values = [1.0, 5.0, 2.0, 9.0]
        times = ["2020-01-01", "2020-02-01", "2020-03-01", "2020-04-01"]
        left = tmp_path / "reduced"
        right = tmp_path / "expected"
        left.mkdir()
        right.mkdir()
        reduced = SensSlope().reduce_stack(_stack(left, values), times)

        index = pd.DatetimeIndex(pd.to_datetime(times))
        span_days = int((index.max() - index.min()).days) + 1
        expected = _stack(right, values).reduce_time(
            times, freq=f"{span_days}D", op="sens_slope", q=None
        )[0][1]
        np.testing.assert_allclose(
            np.asarray(reduced.io.read_array()), np.asarray(expected.io.read_array())
        )

    def test_single_timestep_stack(self, tmp_path):
        """A one-scene stack still reduces to one whole-window dataset."""
        stack = _stack(tmp_path, [7.0])
        reduced = temporal_reducer_for("mean").reduce_stack(stack, ["2020-01-01"])
        assert np.asarray(reduced.io.read_array()).ravel()[0] == pytest.approx(7.0)

    def test_mixed_precision_timestamps_reduce(self, tmp_path):
        """A stack whose timestamps mix fractional and whole seconds still reduces."""
        stack = _stack(tmp_path, [1.0, 5.0, 9.0])
        times = [
            "2020/01/01 09:41:12.345000+00",
            "2020/02/01 09:43:06+00",
            "2020/03/01 10:01:00.500000+00",
        ]
        reduced = temporal_reducer_for("median").reduce_stack(stack, times)
        assert np.asarray(reduced.io.read_array()).ravel()[0] == pytest.approx(5.0)

    def test_mixed_precision_collapses_to_one_window(self, tmp_path):
        """Mixed-precision timestamps spanning months collapse into a single window."""
        stack = _stack(tmp_path, [2.0, 4.0, 6.0, 100.0])
        times = [
            "2019/06/01 09:41:12.345000+00",
            "2019/07/03 09:43:06+00",
            "2019/08/20 10:01:00.500000+00",
            "2020/09/30 11:11:11+00",
        ]
        reduced = temporal_reducer_for("mean").reduce_stack(stack, times)
        assert np.asarray(reduced.io.read_array()).ravel()[0] == pytest.approx(28.0)

    def test_single_fractional_second_timestep(self, tmp_path):
        """A one-scene stack whose only timestamp carries fractional seconds reduces."""
        stack = _stack(tmp_path, [7.0])
        reduced = temporal_reducer_for("mean").reduce_stack(
            stack, ["2020/06/15 09:41:12.345000+00"]
        )
        assert np.asarray(reduced.io.read_array()).ravel()[0] == pytest.approx(7.0)

    def test_window_straddling_epoch_boundary_keeps_all_scenes(self, tmp_path):
        """Scenes whose span straddles an epoch-anchored day bin still reduce as one window."""
        stack = _stack(tmp_path, [2.0, 8.0])
        times = ["2020-01-01 20:00:00+00", "2020-01-04 05:00:00+00"]
        reduced = temporal_reducer_for("mean").reduce_stack(stack, times)
        assert np.asarray(reduced.io.read_array()).ravel()[0] == pytest.approx(5.0)

    def test_three_scene_multiday_straddle_keeps_all(self, tmp_path):
        """Three scenes spanning a multi-day epoch-anchored boundary all land in one window."""
        stack = _stack(tmp_path, [3.0, 6.0, 9.0])
        times = [
            "2021-03-30 18:00:00+00",
            "2021-04-02 12:00:00+00",
            "2021-04-05 06:00:00+00",
        ]
        reduced = temporal_reducer_for("mean").reduce_stack(stack, times)
        assert np.asarray(reduced.io.read_array()).ravel()[0] == pytest.approx(6.0)

    def test_mixed_offsets_do_not_raise(self, tmp_path):
        """A stack whose timestamps carry different UTC offsets parses without raising."""
        stack = _stack(tmp_path, [1.0, 5.0, 9.0])
        times = [
            "2020/01/01 09:41:12.345000+00",
            "2020/02/01 11:43:06+02",
            "2020/03/01 10:01:00.500000+00",
        ]
        reduced = temporal_reducer_for("median").reduce_stack(stack, times)
        assert np.asarray(reduced.io.read_array()).ravel()[0] == pytest.approx(5.0)

    def test_mixed_precision_trend_recovers_the_slope(self, tmp_path):
        """A trend over mixed-precision, mixed-offset timestamps recovers the true per-day slope."""
        stack = _stack(tmp_path, [1.0, 3.0, 5.0, 7.0])
        times = [
            "2020/06/01 00:00:00.500000+00",
            "2020/06/11 02:00:00+02",
            "2020/06/21 00:00:00.250000+00",
            "2020/07/01 00:00:00+00",
        ]
        reduced = temporal_reducer_for("trend").reduce_stack(stack, times)
        assert np.asarray(reduced.io.read_array()).ravel()[0] == pytest.approx(
            0.2, abs=1e-4
        )

    def test_empty_times_raises(self, tmp_path):
        """A whole-window reduction with no timesteps fails with a clear error."""
        stack = _stack(tmp_path, [1.0])
        reducer = temporal_reducer_for("mean")
        with pytest.raises(ValueError, match="at least one timestep"):
            reducer.reduce_stack(stack, [])

    def test_unparseable_timestamp_raises(self, tmp_path):
        """An unparseable stamp beside a valid EEDAI stamp fails with a clear error."""
        stack = _stack(tmp_path, [1.0, 5.0])
        reducer = temporal_reducer_for("mean")
        with pytest.raises(ValueError, match="unparseable timestamp"):
            reducer.reduce_stack(
                stack, ["2020/06/15 09:41:12.345000+00", "not-a-timestamp"]
            )

    def test_mosaic_has_no_client_side_form(self, tmp_path):
        """`mosaic` refuses a client-side stack reduction."""
        stack = _stack(tmp_path, [1.0, 5.0])
        mosaic = Mosaic()
        with pytest.raises(ValueError, match="last-wins"):
            mosaic.reduce_stack(stack, ["2020-01-01", "2020-02-01"])


class TestTemporalReducerFor:
    """The resolver accepts names, specs, the shorthand, and instances."""

    @pytest.mark.parametrize("name", list(_CONVENIENCE))
    def test_resolves_each_convenience_name(self, name):
        """Each of the seven names resolves to its `TemporalReducer`."""
        reducer = temporal_reducer_for(name)
        assert isinstance(reducer, TemporalReducer)
        assert reducer.name == name

    def test_resolves_percentile_spec(self):
        """A `percentile:<q>` spec resolves to a `Percentile`."""
        reducer = temporal_reducer_for("percentile:25")
        assert isinstance(reducer, Percentile)
        assert reducer.q == 25.0

    def test_resolves_percentile_shorthand(self):
        """A `p<q>` shorthand resolves to a `Percentile`."""
        assert temporal_reducer_for("p90").q == 90.0
        assert temporal_reducer_for("p100").q == 100.0

    def test_resolves_trend(self):
        """`trend` resolves to a `LinearTrend`, which is not in the registry."""
        assert isinstance(temporal_reducer_for("trend"), LinearTrend)

    def test_resolves_sens_slope(self):
        """`sens_slope` resolves to a `SensSlope`, which is not in the registry."""
        reducer = temporal_reducer_for("sens_slope")
        assert isinstance(reducer, SensSlope)
        assert reducer.name == "sens_slope"

    def test_passes_through_an_instance(self):
        """An already-built `TemporalReducer` is returned unchanged."""
        reducer = Percentile(q=42)
        assert temporal_reducer_for(reducer) is reducer

    @pytest.mark.parametrize("spec", ["p90\n", "p90 ", " p90", "p90x"])
    def test_rejects_a_shorthand_with_trailing_junk(self, spec):
        """`$` matches before a trailing newline; the resolver must not."""
        with pytest.raises(ValueError):
            temporal_reducer_for(spec)

    @pytest.mark.parametrize("spec", ["p0", "p150"])
    def test_rejects_out_of_range_shorthand(self, spec):
        """The shorthand needs `0 < q <= 100`."""
        with pytest.raises(ValueError, match="0 < q <= 100"):
            temporal_reducer_for(spec)

    @pytest.mark.parametrize("spec", ["percentile:0", "percentile:150"])
    def test_rejects_out_of_range_percentile_spec(self, spec):
        """The `percentile:<q>` spec rejects `q=0` / `q>100` at construction."""
        with pytest.raises(ValueError):
            temporal_reducer_for(spec)


class TestPercentileRange:
    """`Percentile` enforces `0 <= q <= 100`; the temporal path adds `0 < q`."""

    @pytest.mark.parametrize("q", [-1, 150])
    def test_out_of_range_is_refused_at_construction(self, q):
        """A negative percentile and `q>100` raise a `ValidationError`.

        `q=0` is accepted at construction — it is the valid region minimum; the
        temporal resolver is what refuses it (see `TestTemporalReducerFor`).
        """
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            Percentile(q=q)

    @pytest.mark.parametrize("spec", ["percentile:-1", "percentile:150"])
    def test_resolve_reducer_rejects_out_of_range_spec(self, spec):
        """`resolve_reducer` rejects below-zero and above-100, but allows `q=0`."""
        from earthlens.gee.reducers import resolve_reducer

        with pytest.raises(ValueError):
            resolve_reducer(spec)

    def test_resolve_reducer_allows_the_zero_percentile(self):
        """`resolve_reducer` keeps `percentile:0` — the region minimum."""
        from earthlens.gee.reducers import resolve_reducer

        assert resolve_reducer("percentile:0").q == 0.0

    def test_rejects_region_only_name(self):
        """A region-only name (`first`) has no time-axis form."""
        with pytest.raises(ValueError, match="region"):
            temporal_reducer_for("first")

    def test_rejects_region_only_instance(self):
        """A region-only instance is refused with the same reason."""
        from earthlens.gee.reducers import First

        reducer = First()
        with pytest.raises(ValueError, match="region"):
            temporal_reducer_for(reducer)

    def test_rejects_unknown_name(self):
        """An unknown name raises through `resolve_reducer`."""
        with pytest.raises(ValueError, match="unsupported reducer"):
            temporal_reducer_for("average")

    def test_rejects_non_string_non_reducer(self):
        """A value that is neither a name nor a `Reducer` is a `TypeError`."""
        with pytest.raises(TypeError, match="name or a Reducer"):
            temporal_reducer_for(5)

    def test_region_reducer_is_a_reducer_but_not_temporal(self):
        """The refused instance (`First`) really is a `Reducer`, not a temporal one."""
        from earthlens.gee.reducers import First

        assert isinstance(First(), Reducer)
        assert not isinstance(First(), TemporalReducer)
