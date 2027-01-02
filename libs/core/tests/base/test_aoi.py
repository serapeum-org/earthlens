from __future__ import annotations

import geopandas as gpd
import numpy as np
import pytest
from pyramids.base.georeference import GeoReference
from pyramids.dataset import Dataset
from shapely.geometry import Polygon

from earthlens.base.spatial import (
    AoiFileNotFoundError,
    crop_to_aoi,
    estimate_pixel_dims,
    load_aoi,
    mask_to_geometry,
    normalize_aoi,
    resolve_aoi,
)

# The bbox every form below describes: lon in [-75, -74], lat in [4, 5].
EXPECTED = ([4.0, 5.0], [-75.0, -74.0])


class TestNormalizeAoiBbox:
    """Bounding-box forms of the aoi= input."""

    def test_bbox_list_is_read_as_wsen(self):
        """A 4-list is interpreted as W, S, E, N."""
        assert normalize_aoi([-75.0, 4.0, -74.0, 5.0]) == EXPECTED

    def test_bbox_tuple_with_ints_casts_to_float(self):
        """A 4-tuple of ints is cast to float pairs."""
        assert normalize_aoi((-75, 4, -74, 5)) == EXPECTED

    def test_bbox_dict_min_lon_spelling(self):
        """The min_lon / min_lat spelling is accepted."""
        aoi = {"min_lon": -75, "min_lat": 4, "max_lon": -74, "max_lat": 5}
        assert normalize_aoi(aoi) == EXPECTED

    def test_bbox_dict_lonmin_spelling(self):
        """The eodag lonmin / latmin spelling is accepted."""
        aoi = {"lonmin": -75, "latmin": 4, "lonmax": -74, "latmax": 5}
        assert normalize_aoi(aoi) == EXPECTED

    def test_bbox_dict_compass_spelling(self):
        """The west / south / east / north spelling is accepted."""
        aoi = {"west": -75, "south": 4, "east": -74, "north": 5}
        assert normalize_aoi(aoi) == EXPECTED

    def test_bbox_dict_missing_edge_raises(self):
        """A bbox mapping missing an edge raises ValueError naming that edge."""
        with pytest.raises(ValueError, match="north"):
            normalize_aoi({"min_lon": -75, "min_lat": 4, "max_lon": -74})


class TestNormalizeAoiPoint:
    """Point + buffer form of the aoi= input."""

    def test_point_with_buffer_grows_to_square(self):
        """A (lon, lat) point with buffer becomes a square box."""
        assert normalize_aoi((-74.5, 4.5), buffer=0.5) == EXPECTED

    def test_point_without_buffer_raises(self):
        """A point without buffer is rejected."""
        with pytest.raises(ValueError, match="requires buffer"):
            normalize_aoi((-74.5, 4.5))

    def test_point_buffer_clamps_latitude_to_pole(self):
        """A buffered point near the pole clamps latitude to 90."""
        lat_lim, _ = normalize_aoi((0.0, 89.8), buffer=0.5)
        assert lat_lim == [89.3, 90.0]

    def test_point_buffer_clamps_longitude_to_dateline(self):
        """A buffered point near the dateline clamps longitude to 180."""
        _, lon_lim = normalize_aoi((179.8, 0.0), buffer=0.5)
        assert lon_lim == [179.3, 180.0]


class TestNormalizeAoiGeometry:
    """Geometry forms of the aoi= input."""

    def test_wkt_polygon(self):
        """A WKT polygon is reduced to its envelope."""
        wkt = "POLYGON ((-75 4, -74 4, -74 5, -75 5, -75 4))"
        assert normalize_aoi(wkt) == EXPECTED

    def test_geojson_geometry_mapping(self):
        """A GeoJSON Polygon mapping is reduced to its envelope."""
        geom = {
            "type": "Polygon",
            "coordinates": [[[-75, 4], [-74, 4], [-74, 5], [-75, 5], [-75, 4]]],
        }
        assert normalize_aoi(geom) == EXPECTED

    def test_geojson_feature_mapping(self):
        """A GeoJSON Feature is unwrapped to its geometry envelope."""
        feature = {
            "type": "Feature",
            "properties": {},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[-75, 4], [-74, 4], [-74, 5], [-75, 5], [-75, 4]]],
            },
        }
        assert normalize_aoi(feature) == EXPECTED

    def test_geojson_bbox_member(self):
        """A mapping carrying a precomputed GeoJSON bbox is honoured."""
        assert normalize_aoi({"type": "Polygon", "bbox": [-75, 4, -74, 5]}) == EXPECTED

    def test_geojson_3d_bbox_member(self):
        """A 6-element (3-D) GeoJSON bbox drops the elevation ordinates."""
        aoi = {"type": "Polygon", "bbox": [-75, 4, 0, -74, 5, 100]}
        assert normalize_aoi(aoi) == EXPECTED

    def test_feature_collection(self):
        """A FeatureCollection envelopes all its features."""
        aoi = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {},
                    "geometry": {"type": "Point", "coordinates": [-75, 4]},
                },
                {
                    "type": "Feature",
                    "properties": {},
                    "geometry": {"type": "Point", "coordinates": [-74, 5]},
                },
            ],
        }
        assert normalize_aoi(aoi) == EXPECTED

    def test_geometry_collection(self):
        """A GeometryCollection envelopes all its geometries."""
        aoi = {
            "type": "GeometryCollection",
            "geometries": [
                {"type": "Point", "coordinates": [-75, 4]},
                {"type": "Point", "coordinates": [-74, 5]},
            ],
        }
        assert normalize_aoi(aoi) == EXPECTED

    def test_bbox_member_wrong_length_falls_through_to_coordinates(self):
        """A bbox member that is neither 4- nor 6-long is ignored for coordinates."""
        aoi = {
            "type": "Polygon",
            "bbox": [-75, 4, -74],  # malformed: 3 elements, not 4 or 6
            "coordinates": [[[-75, 4], [-74, 4], [-74, 5], [-75, 5], [-75, 4]]],
        }
        assert normalize_aoi(aoi) == EXPECTED

    def test_coordinates_tree_skips_non_coordinate_scalars(self):
        """A stray non-coordinate scalar in the coordinate tree is ignored."""
        aoi = {"type": "MultiPoint", "coordinates": [[-75, 4], [-74, 5], None]}
        assert normalize_aoi(aoi) == EXPECTED


class TestNormalizeAoiMalformedGeojson:
    """GeoJSON mappings that cannot define an area."""

    def test_empty_feature_collection_raises(self):
        """An empty FeatureCollection cannot define an aoi."""
        with pytest.raises(ValueError, match="empty FeatureCollection"):
            normalize_aoi({"type": "FeatureCollection", "features": []})

    def test_geometry_without_coordinates_raises(self):
        """A geometry with empty coordinates has no positions."""
        with pytest.raises(ValueError, match="no coordinates"):
            normalize_aoi({"type": "Polygon", "coordinates": []})

    def test_unrecognised_mapping_raises(self):
        """A typed mapping with no geometry payload is rejected."""
        with pytest.raises(ValueError, match="not a recognised GeoJSON"):
            normalize_aoi({"type": "Nonsense"})

    def test_shapely_geometry_via_geo_interface(self):
        """A shapely geometry is reduced through __geo_interface__."""
        shapely = pytest.importorskip("shapely")
        assert normalize_aoi(shapely.geometry.box(-75, 4, -74, 5)) == EXPECTED

    def test_geodataframe_total_bounds(self):
        """A GeoDataFrame is reduced to its total_bounds."""
        gpd = pytest.importorskip("geopandas")
        shapely = pytest.importorskip("shapely")
        gdf = gpd.GeoDataFrame(geometry=[shapely.geometry.box(-75, 4, -74, 5)])
        assert normalize_aoi(gdf) == EXPECTED

    def test_projected_geodataframe_is_reprojected(self):
        """A non-4326 GeoDataFrame is reprojected to lon/lat before its bbox."""
        gpd = pytest.importorskip("geopandas")
        shapely = pytest.importorskip("shapely")
        gdf = gpd.GeoDataFrame(
            geometry=[shapely.geometry.box(-75, 4, -74, 5)], crs="EPSG:4326"
        )
        lat_lim, lon_lim = normalize_aoi(gdf.to_crs(3857))
        assert lat_lim == pytest.approx([4.0, 5.0]), f"got {lat_lim}"
        assert lon_lim == pytest.approx([-75.0, -74.0]), f"got {lon_lim}"


class TestNormalizeAoiErrors:
    """Malformed aoi= inputs."""

    def test_inverted_latitude_raises(self):
        """A bbox whose south edge is north of its north edge is rejected."""
        with pytest.raises(ValueError, match="inverted latitude bounds"):
            normalize_aoi([-75.0, 5.0, -74.0, 4.0])

    def test_west_of_east_reads_as_antimeridian(self):
        """A west > east bbox is reported as an unsupported antimeridian crossing."""
        with pytest.raises(ValueError, match="antimeridian crossing"):
            normalize_aoi([170.0, 4.0, -170.0, 5.0])

    def test_antimeridian_error_suggests_the_split(self):
        """The message names the two half-boxes to request instead."""
        with pytest.raises(ValueError, match=r"aoi=\[170.0, 4.0, 180, 5.0\]"):
            normalize_aoi([170.0, 4.0, -170.0, 5.0])

    def test_wrong_length_sequence_raises(self):
        """A 3-element sequence is neither a bbox nor a point."""
        with pytest.raises(ValueError, match="4 values"):
            normalize_aoi([1.0, 2.0, 3.0])

    def test_unsupported_type_raises(self):
        """An integer is not a recognised aoi."""
        with pytest.raises(TypeError, match="unsupported aoi type"):
            normalize_aoi(42)

    def test_unsupported_type_message_names_every_accepted_form(self):
        """The message is the only enumeration a caller sees, so it lists them all."""
        with pytest.raises(TypeError) as excinfo:
            normalize_aoi(42)
        message = str(excinfo.value)
        for form in (
            "[W, S, E, N]",
            "bbox mapping",
            "(lon, lat) point with buffer=",
            "shapely geometry",
            "GeoJSON",
            "WKT",
            "GeoDataFrame",
        ):
            assert form in message


class TestEstimatePixelDims:
    """The bbox-to-pixel-grid pre-flight estimate and its guards."""

    def test_nominal_grid(self):
        """A small box at a coarse scale is a handful of pixels."""
        assert estimate_pixel_dims(31.0, 30.0, 31.1, 30.1, 90.0) == (124, 125)

    def test_non_positive_scale_raises(self):
        """A non-positive scale is rejected."""
        with pytest.raises(ValueError, match="scale_m must be positive"):
            estimate_pixel_dims(31.0, 30.0, 31.1, 30.1, 0.0)

    def test_inverted_longitude_raises(self):
        """east < west is rejected."""
        with pytest.raises(ValueError, match=r"east .* < west"):
            estimate_pixel_dims(31.1, 30.0, 31.0, 30.1, 90.0)

    def test_inverted_latitude_raises(self):
        """north < south is rejected."""
        with pytest.raises(ValueError, match=r"north .* < south"):
            estimate_pixel_dims(31.0, 30.1, 31.1, 30.0, 90.0)


# A non-rectangular polygon whose envelope is the EXPECTED bbox.
_TRIANGLE_WKT = "POLYGON ((-75 4, -74 4, -74.5 5, -75 4))"


class TestResolveAoiGeometry:
    """resolve_aoi returns the same bbox as normalize_aoi plus a polygon mask."""

    def test_bbox_list_has_no_geometry(self):
        """A plain bbox is rectangular, so no polygon mask is produced."""
        lat_lim, lon_lim, geom = resolve_aoi([-75.0, 4.0, -74.0, 5.0])
        assert (lat_lim, lon_lim) == EXPECTED, f"bbox mismatch: {lat_lim}, {lon_lim}"
        assert geom is None, f"a bbox should yield no mask, got {geom!r}"

    def test_point_with_buffer_has_no_geometry(self):
        """A buffered point is a square box, so no polygon mask is produced."""
        _, _, geom = resolve_aoi((-74.5, 4.5), buffer=0.5)
        assert geom is None, f"a point box should yield no mask, got {geom!r}"

    def test_wkt_polygon_yields_geodataframe_mask(self):
        """A WKT polygon yields its envelope bbox plus a GeoDataFrame mask."""
        pytest.importorskip("geopandas")
        lat_lim, lon_lim, geom = resolve_aoi(_TRIANGLE_WKT)
        assert (lat_lim, lon_lim) == EXPECTED, f"envelope mismatch: {lat_lim}"
        assert geom is not None, f"bad mask: {geom!r}"
        assert geom.crs.to_epsg() == 4326, f"bad mask: {geom!r}"

    def test_wkt_bbox_polygon_is_still_a_mask(self):
        """Even a rectangular WKT polygon is carried as a mask (it is a Polygon)."""
        pytest.importorskip("geopandas")
        _, _, geom = resolve_aoi("POLYGON ((-75 4, -74 4, -74 5, -75 5, -75 4))")
        assert geom is not None, "a Polygon geometry should always be a mask"

    def test_geojson_polygon_yields_mask(self):
        """A GeoJSON Polygon mapping yields a GeoDataFrame mask."""
        pytest.importorskip("geopandas")
        gj = {
            "type": "Polygon",
            "coordinates": [[[-75, 4], [-74, 4], [-74.5, 5], [-75, 4]]],
        }
        _, _, geom = resolve_aoi(gj)
        assert geom is not None, "a GeoJSON Polygon should yield a mask"

    def test_geojson_point_yields_no_mask(self):
        """A GeoJSON Point has no area, so no polygon mask is produced."""
        gj = {"type": "Point", "coordinates": [-74.5, 4.5], "bbox": [-75, 4, -74, 5]}
        _, _, geom = resolve_aoi(gj)
        assert geom is None, f"a Point should yield no mask, got {geom!r}"

    def test_geodataframe_polygon_yields_mask(self):
        """A GeoDataFrame of polygons is carried through as the mask."""
        gpd = pytest.importorskip("geopandas")
        shapely = pytest.importorskip("shapely")
        gdf = gpd.GeoDataFrame(
            geometry=[shapely.geometry.box(-75, 4, -74, 5)], crs="EPSG:4326"
        )
        _, _, geom = resolve_aoi(gdf)
        assert geom is not None, f"bad mask: {geom!r}"
        assert geom.crs.to_epsg() == 4326, f"bad mask: {geom!r}"

    def test_geoseries_polygon_wrapped_as_geodataframe(self):
        """A GeoSeries mask is wrapped into a single-CRS GeoDataFrame."""
        gpd = pytest.importorskip("geopandas")
        shapely = pytest.importorskip("shapely")
        gs = gpd.GeoSeries([shapely.geometry.box(-75, 4, -74, 5)], crs="EPSG:4326")
        _, _, geom = resolve_aoi(gs)
        assert isinstance(geom, gpd.GeoDataFrame), f"want GeoDataFrame, got {geom!r}"

    def test_projected_geodataframe_mask_is_reprojected(self):
        """A projected mask is reprojected to WGS84 before being carried."""
        gpd = pytest.importorskip("geopandas")
        shapely = pytest.importorskip("shapely")
        gdf = gpd.GeoDataFrame(
            geometry=[shapely.geometry.box(-75, 4, -74, 5)], crs="EPSG:4326"
        )
        _, _, geom = resolve_aoi(gdf.to_crs(3857))
        assert geom.crs.to_epsg() == 4326, f"mask not reprojected: {geom.crs}"

    def test_non_polygonal_geodataframe_yields_no_mask(self):
        """A GeoDataFrame of points carries no polygon mask, only its bbox."""
        gpd = pytest.importorskip("geopandas")
        shapely = pytest.importorskip("shapely")
        gdf = gpd.GeoDataFrame(
            geometry=[shapely.geometry.Point(-75, 4), shapely.geometry.Point(-74, 5)],
            crs="EPSG:4326",
        )
        lat_lim, lon_lim, geom = resolve_aoi(gdf)
        assert geom is None, f"a points frame should yield no mask, got {geom!r}"
        assert (lat_lim, lon_lim) == EXPECTED, f"bbox mismatch: {lat_lim}, {lon_lim}"

    def test_malformed_geojson_polygon_yields_no_mask(self):
        """A degenerate (2-point) polygon ring carries a bbox but no mask."""
        pytest.importorskip("shapely")
        aoi = {"type": "Polygon", "coordinates": [[[-75, 4], [-74, 5]]]}
        _, _, geom = resolve_aoi(aoi)
        assert geom is None, f"a degenerate polygon should yield no mask, got {geom!r}"


class TestOptionalDependencyFallback:
    """Polygon-mask extraction degrades to None when shapely/geopandas are absent."""

    def test_geojson_polygon_none_without_shapely(self, monkeypatch):
        """`_geojson_polygon` returns None when shapely cannot be imported."""
        import sys

        from earthlens.base.spatial import _geojson_polygon

        monkeypatch.setitem(sys.modules, "shapely.geometry", None)
        monkeypatch.setitem(sys.modules, "shapely.ops", None)
        aoi = {
            "type": "Polygon",
            "coordinates": [[[-75, 4], [-74, 4], [-74, 5], [-75, 5], [-75, 4]]],
        }
        assert _geojson_polygon(aoi) is None, "missing shapely should yield no mask"

    def test_to_clip_gdf_none_without_geopandas(self, monkeypatch):
        """`_to_clip_gdf` returns None when geopandas cannot be imported."""
        import sys

        shapely = pytest.importorskip("shapely")
        from earthlens.base.spatial import _to_clip_gdf

        monkeypatch.setitem(sys.modules, "geopandas", None)
        poly = shapely.geometry.box(0, 0, 1, 1)
        assert _to_clip_gdf(poly) is None, "missing geopandas should yield no mask"


class _FakeCropDataset:
    """A stand-in pyramids Dataset that records how crop() was called."""

    def __init__(self, no_data_value=(-9999.0,)):
        self.call = None
        self.no_data_value = no_data_value

    @property
    def spatial(self) -> _FakeCropDataset:
        """0.83 engine accessor: `crop` resolves here (Dataset.spatial.crop)."""
        return self

    def crop(self, mask=None, touch=True, *, bbox=None, epsg=None, all_touched=False):
        self.call = {"mask": mask, "bbox": bbox, "epsg": epsg, "touch": touch}
        self.call["all_touched"] = all_touched
        return self


class _ExtentStub:
    """A SpatialExtent-like object carrying only an optional geometry."""

    def __init__(self, geometry=None):
        self.geometry = geometry


class TestCropToAoi:
    """crop_to_aoi dispatches to a polygon mask or a bbox crop."""

    def test_no_geometry_crops_to_bbox(self):
        """With no geometry, the bbox path is taken with the given touch/epsg."""
        ds = _FakeCropDataset()
        crop_to_aoi(ds, _ExtentStub(), bbox=[-75, 4, -74, 5], touch=False)
        assert ds.call["bbox"] == [-75, 4, -74, 5], f"bad bbox: {ds.call}"
        assert ds.call["mask"] is None, f"mask should be unused: {ds.call}"
        assert ds.call["touch"] is False, f"touch not forwarded: {ds.call}"

    def test_geometry_crops_to_mask(self):
        """With a geometry, the mask path is taken and keeps every touched cell."""
        ds = _FakeCropDataset()
        sentinel = object()
        space = _ExtentStub(geometry=sentinel)
        crop_to_aoi(ds, space, bbox=[-75, 4, -74, 5], touch=False)
        assert ds.call["mask"] is sentinel, f"mask not used: {ds.call}"
        assert ds.call["bbox"] is None, f"bbox should be unused: {ds.call}"
        assert ds.call["all_touched"] is True, f"touched cells are lost: {ds.call}"

    def test_plain_object_without_geometry_attr_uses_bbox(self):
        """A space object lacking a geometry attribute falls back to the bbox."""
        ds = _FakeCropDataset()
        crop_to_aoi(ds, object(), bbox=[-75, 4, -74, 5])
        assert ds.call["bbox"] == [-75, 4, -74, 5], f"bad bbox: {ds.call}"


#: A small basin, and a field of about 5 km that holds no cell centre of a 0.25 degree grid.
_BASIN = Polygon([(-75.45, 4.27), (-74.96, 4.41), (-75.21, 4.68)])
_FIELD = Polygon([(-75.45, 4.55), (-75.40, 4.55), (-75.42, 4.60)])


def _ones(cell_size: float) -> Dataset:
    """Return a raster of ones over 2 x 2 degrees around the basin."""
    size = round(2 / cell_size)
    grid = GeoReference(top_left_corner=(-76.0, 5.5), cell_size=cell_size, epsg=4326)
    return Dataset.from_array(
        np.ones((size, size), "float32"), geo_ref=grid, no_data_value=-9999.0
    )


def _space(area: Polygon) -> _ExtentStub:
    """Return an extent that carries a polygon."""
    return _ExtentStub(geometry=gpd.GeoDataFrame(geometry=[area], crs=4326))


def _cells_with_data(dataset: Dataset) -> int:
    """Return how many cells of a raster hold data."""
    return int(dataset.io.read_array(masked=True).count())


class TestTouchedCells:
    """A cut to a polygon keeps every cell that the polygon touches, on real rasters."""

    @pytest.mark.parametrize(
        ("cell_size", "touched"), [(0.25, 5), (0.1, 19), (0.05, 54)]
    )
    def test_every_touched_cell_is_kept(self, cell_size, touched):
        """Both functions keep the cells at the edge, and not only those with their centre inside."""
        space = _space(_BASIN)
        cropped = crop_to_aoi(_ones(cell_size), space, bbox=_BASIN.bounds)
        masked = mask_to_geometry(_ones(cell_size), space)
        assert _cells_with_data(cropped) == touched
        assert _cells_with_data(masked) == touched

    def test_an_area_smaller_than_a_cell_gives_that_cell(self):
        """A field without any cell centre in it still gets the cell that it lies in."""
        cropped = crop_to_aoi(_ones(0.25), _space(_FIELD), bbox=_FIELD.bounds)
        assert _cells_with_data(cropped) == 1

    def test_touched_cells_can_be_left_out(self):
        """`touch=False` still keeps only cells whose centre is inside."""
        masked = mask_to_geometry(_ones(0.05), _space(_BASIN), touch=False)
        assert 0 < _cells_with_data(masked) < 54


class TestMaskToGeometry:
    """mask_to_geometry masks only when a polygon is present (no bbox arg)."""

    def test_no_geometry_returns_dataset_unchanged(self):
        """Without a geometry the dataset is returned untouched (no crop call)."""
        ds = _FakeCropDataset()
        result = mask_to_geometry(ds, _ExtentStub())
        assert result is ds, "dataset should be returned unchanged"
        assert ds.call is None, f"crop should not be called: {ds.call}"

    def test_geometry_masks(self):
        """With a geometry the dataset is masked via crop(mask=...)."""
        ds = _FakeCropDataset()
        sentinel = object()
        mask_to_geometry(ds, _ExtentStub(geometry=sentinel))
        assert ds.call["mask"] is sentinel, f"mask not used: {ds.call}"
        assert ds.call["all_touched"] is True, f"touched cells are lost: {ds.call}"

    def test_plain_object_returns_unchanged(self):
        """A space lacking a geometry attribute returns the dataset unchanged."""
        ds = _FakeCropDataset()
        assert mask_to_geometry(ds, object()) is ds, "should be unchanged"

    def test_warns_when_raster_has_no_nodata(self):
        """Masking a raster with no no-data value warns about the bbox degrade."""
        from loguru import logger

        ds = _FakeCropDataset(no_data_value=(None,))
        messages = []
        sink_id = logger.add(messages.append, level="WARNING")
        try:
            mask_to_geometry(ds, _ExtentStub(geometry=object()))
        finally:
            logger.remove(sink_id)
        assert any("no no-data value" in m for m in messages), f"no warning: {messages}"

    def test_no_warning_when_nodata_is_set(self):
        """A raster that declares a no-data value masks quietly."""
        from loguru import logger

        ds = _FakeCropDataset(no_data_value=(-9999.0,))
        messages = []
        sink_id = logger.add(messages.append, level="WARNING")
        try:
            mask_to_geometry(ds, _ExtentStub(geometry=object()))
        finally:
            logger.remove(sink_id)
        assert not any("no no-data value" in m for m in messages), f"warned: {messages}"


def _vector_file(tmp_path, geom, name, crs="EPSG:4326"):
    """Write one geometry to a vector file under tmp_path and return its path."""
    gpd = pytest.importorskip("geopandas")
    frame = gpd.GeoDataFrame(geometry=[geom], crs=crs)
    path = tmp_path / name
    frame.to_file(path)
    return path


class TestResolveAoiFile:
    """`aoi=` accepting a vector file path (#1448)."""

    def test_unsupported_suffix_or_bad_wkt_raises_valueerror(self):
        """A string that is neither a supported vector file nor valid WKT raises ValueError (#1454)."""
        with pytest.raises(
            ValueError, match="not a supported vector file or valid WKT"
        ) as exc:
            resolve_aoi("basin.kml")
        assert "basin.kml" in str(exc.value), str(exc.value)

    @pytest.mark.parametrize("name", ["bad.geojson", "bad.gpkg", "bad.shp", "bad.fgb"])
    def test_unreadable_file_raises_valueerror(self, tmp_path, name):
        """A file that exists but cannot be read raises a ValueError naming it."""
        path = tmp_path / name
        path.write_bytes(b"not a vector file")
        with pytest.raises(ValueError, match="could not be read") as exc:
            resolve_aoi(str(path))
        assert name in str(exc.value), str(exc.value)

    def test_wrongly_encoded_file_raises_valueerror_naming_it(self, tmp_path):
        """A Latin-1 GeoJSON raises a ValueError that names the file."""
        path = tmp_path / "latin1.geojson"
        feature = '{"type": "Feature", "properties": {"n": "\xe9"}, "geometry": null}'
        text = '{"type": "FeatureCollection", "features": [' + feature + "]}"
        path.write_bytes(text.encode("latin-1"))
        with pytest.raises(ValueError, match="latin1.geojson could not be read"):
            resolve_aoi(str(path))

    @pytest.mark.parametrize("geometry", [None, "null"], ids=["empty", "null"])
    def test_file_without_geometry_raises_valueerror(self, tmp_path, geometry):
        """A file with no features, or only null geometries, is rejected by name."""
        feature = '{"type": "Feature", "properties": {}, "geometry": null}'
        path = tmp_path / "bare.geojson"
        path.write_text(
            '{"type": "FeatureCollection", "features": ['
            + (feature if geometry else "")
            + "]}",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="bare.geojson has no geometry"):
            resolve_aoi(str(path))

    def test_attribute_table_raises_valueerror(self, tmp_path):
        """A GeoPackage holding only an attribute table is rejected by name."""
        pd = pytest.importorskip("pandas")
        pyogrio = pytest.importorskip("pyogrio")
        path = tmp_path / "table.gpkg"
        pyogrio.write_dataframe(pd.DataFrame({"a": [1]}), path)
        with pytest.raises(ValueError, match="table.gpkg has no geometry"):
            resolve_aoi(str(path))

    def test_str_path_matches_handloaded(self, tmp_path):
        """A string file path resolves to the same result as loading it by hand."""
        shapely = pytest.importorskip("shapely")
        from pyramids.feature import FeatureCollection

        path = _vector_file(
            tmp_path, shapely.geometry.box(-75, 4, -74, 5), "poly.geojson"
        )
        by_hand = resolve_aoi(FeatureCollection.read_file(path))
        assert resolve_aoi(str(path))[:2] == by_hand[:2], (
            "str path should match hand-load"
        )

    def test_path_object_matches_handloaded(self, tmp_path):
        """A pathlib.Path resolves the same as a string path and as a hand-load."""
        shapely = pytest.importorskip("shapely")
        from pyramids.feature import FeatureCollection

        path = _vector_file(
            tmp_path, shapely.geometry.box(-75, 4, -74, 5), "poly.geojson"
        )
        by_hand = resolve_aoi(FeatureCollection.read_file(path))
        assert resolve_aoi(path)[:2] == by_hand[:2], "Path should match hand-load"

    def test_polygon_file_returns_clip_geometry(self, tmp_path):
        """A polygon file yields a non-None clip geometry, not just a bbox."""
        shapely = pytest.importorskip("shapely")
        path = _vector_file(
            tmp_path, shapely.geometry.box(-75, 4, -74, 5), "poly.geojson"
        )
        lat_lim, lon_lim, geometry = resolve_aoi(path)
        bounds = (lat_lim, lon_lim)
        assert bounds == EXPECTED, f"got {bounds}"
        assert geometry is not None, "a polygon file must return a clip geometry"

    def test_gpkg_suffix_is_read(self, tmp_path):
        """A .gpkg path is read as a vector file, not parsed as WKT."""
        shapely = pytest.importorskip("shapely")
        path = _vector_file(tmp_path, shapely.geometry.box(-75, 4, -74, 5), "poly.gpkg")
        assert resolve_aoi(path)[:2] == EXPECTED, "a .gpkg path should load and resolve"

    def test_missing_file_raises_filenotfound(self):
        """A vector-suffixed path that does not exist raises FileNotFoundError naming it."""
        with pytest.raises(AoiFileNotFoundError, match="missing.geojson"):
            resolve_aoi("missing.geojson")

    def test_one_point_file_with_buffer_grows_to_square(self, tmp_path):
        """A one-point file grows to a square box under buffer, like a (lon, lat) tuple."""
        shapely = pytest.importorskip("shapely")
        path = _vector_file(tmp_path, shapely.geometry.Point(-74.5, 4.5), "pt.geojson")
        assert resolve_aoi(path, buffer=0.5)[:2] == EXPECTED, (
            "point file + buffer should box"
        )

    def test_one_point_file_without_buffer_raises(self, tmp_path):
        """A one-point file without buffer raises the same error as a (lon, lat) tuple."""
        shapely = pytest.importorskip("shapely")
        path = _vector_file(tmp_path, shapely.geometry.Point(-74.5, 4.5), "pt.geojson")
        with pytest.raises(ValueError, match="requires buffer"):
            resolve_aoi(path)

    def test_buffer_with_polygon_file_raises(self, tmp_path):
        """buffer= is only for points; a polygon file with buffer is rejected."""
        shapely = pytest.importorskip("shapely")
        path = _vector_file(
            tmp_path, shapely.geometry.box(-75, 4, -74, 5), "poly.geojson"
        )
        with pytest.raises(ValueError, match="buffer"):
            resolve_aoi(path, buffer=0.5)

    def test_no_crs_utm_file_raises_naming_crs(self, tmp_path):
        """A CRS-less file whose coordinates are UTM metres raises, naming the missing CRS."""
        shapely = pytest.importorskip("shapely")
        path = _vector_file(
            tmp_path,
            shapely.geometry.box(500000, 4500000, 510000, 4510000),
            "utm.gpkg",
            crs=None,
        )
        with pytest.raises(ValueError, match="(?i)crs"):
            resolve_aoi(path)


class TestResolveAoiShapelyPointBuffer:
    """buffer= applied to a single shapely Point (#1448)."""

    def test_shapely_point_with_buffer_grows_to_square(self):
        """A shapely Point with buffer grows to a square box, not a degenerate point."""
        shapely = pytest.importorskip("shapely")
        assert (
            resolve_aoi(shapely.geometry.Point(-74.5, 4.5), buffer=0.5)[:2] == EXPECTED
        )

    def test_shapely_point_without_buffer_raises(self):
        """A shapely Point without buffer raises the existing requires-buffer error."""
        shapely = pytest.importorskip("shapely")
        point = shapely.geometry.Point(-74.5, 4.5)
        with pytest.raises(ValueError, match="requires buffer"):
            resolve_aoi(point)

    def test_wkt_point_with_buffer_grows_to_square(self):
        """A WKT POINT with buffer grows to a square box, like the other point forms."""
        assert resolve_aoi("POINT (-74.5 4.5)", buffer=0.5)[:2] == EXPECTED


class TestLoadAoi:
    """`load_aoi` reads a file path and passes anything else through unchanged (#1448)."""

    def test_iso3_string_passes_through(self):
        """A WorldPop ISO3 code has no vector suffix, so it is returned unchanged."""
        assert load_aoi("NPL") == "NPL", "an ISO3 code must reach the backend unchanged"

    def test_bbox_sequence_passes_through(self):
        """A bbox list is not a file path and is returned unchanged."""
        bbox = [-75.0, 4.0, -74.0, 5.0]
        assert load_aoi(bbox) is bbox, "a bbox must pass through load_aoi untouched"

    def test_path_is_loaded_to_feature_collection(self, tmp_path):
        """A vector file path is read into a pyramids FeatureCollection."""
        shapely = pytest.importorskip("shapely")
        from pyramids.feature import FeatureCollection

        path = _vector_file(
            tmp_path, shapely.geometry.box(-75, 4, -74, 5), "poly.geojson"
        )
        assert isinstance(load_aoi(path), FeatureCollection), (
            "a path should load to a frame"
        )
