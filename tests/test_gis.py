"""Small synthetic GIS regressions independent of the continental datasets."""

import numpy as np
import pytest
from osgeo import gdal, ogr

from WWM_GetAMAX import loop_zonal_stats
from WWM_GetBuffers import createBuffer
from WWM_GetCatchment import getCatchment
from WWM_GetHeight import getHeight
from WWM_GetModelRasters import clipRasters
from WWM_GetRiver import longest_connected_path
from WWM_GetStudyArea import convert_wgs_to_utm
from WWM_GIS import open_vector, read_geometry, spatial_reference, transform_geometry, write_features


def raster_file(path, values, transform, epsg=32721, nodata=-9999):
    values = np.asarray(values, dtype=np.float32)
    raster = gdal.GetDriverByName("GTiff").Create(str(path), values.shape[1], values.shape[0], 1, gdal.GDT_Float32)
    raster.SetGeoTransform(transform)
    raster.SetProjection(spatial_reference(epsg).ExportToWkt())
    band = raster.GetRasterBand(1)
    band.SetNoDataValue(nodata)
    band.WriteArray(values)
    band = None
    raster = None
    return str(path)


def polygon(xmin, ymin, xmax, ymax):
    return ogr.CreateGeometryFromWkt(
        f"POLYGON (({xmin} {ymin}, {xmax} {ymin}, {xmax} {ymax}, {xmin} {ymax}, {xmin} {ymin}))"
    )


def test_zonal_max_uses_each_feature_correct_axes_and_inside_mask(tmp_path):
    values = np.full((4, 4), 999, dtype=float)
    values[0, 0], values[1, 2] = 10, 7
    raster = raster_file(tmp_path.joinpath("rain.tif"), values, (1000, 30, 0, 2000, 0, -60))
    zones = write_features(
        str(tmp_path.joinpath("zones.shp")), spatial_reference(32721), ogr.wkbPolygon,
        [(polygon(1001, 1941, 1029, 1999), {}), (polygon(1061, 1881, 1089, 1939), {})],
    )
    assert list(loop_zonal_stats(zones, raster).values()) == [10, 7]


def test_zonal_max_rejects_missing_rainfall_instead_of_using_fill_value(tmp_path):
    raster = raster_file(tmp_path.joinpath("rain.tif"), [[-9999, 10], [20, 30]], (0, 1, 0, 2, 0, -1))
    zones = write_features(
        str(tmp_path.joinpath("zone.shp")), spatial_reference(32721), ogr.wkbPolygon,
        [(polygon(0.1, 1.1, 0.9, 1.9), {})],
    )
    with pytest.raises(ValueError, match="Missing AMAX"):
        loop_zonal_stats(zones, raster)


def test_height_reprojects_point_and_preserves_negative_fractional_elevation(tmp_path):
    raster = raster_file(
        tmp_path.joinpath("terrain.tif"), [[1, 2, 3], [4, -12.5, 6], [7, 8, 9]],
        (-56.1, 0.01, 0, -20.3, 0, -0.01), epsg=4326,
    )
    point = ogr.CreateGeometryFromWkt("POINT (-56.085 -20.315)")
    point = transform_geometry(point, spatial_reference(4326), spatial_reference(32721))
    path = write_features(str(tmp_path.joinpath("point.shp")), spatial_reference(32721), ogr.wkbPoint, [(point, {})])
    assert getHeight(path, raster) == -12.5
    outside = ogr.CreateGeometryFromWkt("POINT (0 0)")
    bad = write_features(str(tmp_path.joinpath("outside.shp")), spatial_reference(4326), ogr.wkbPoint, [(outside, {})])
    with pytest.raises(ValueError, match="outside DTM"):
        getHeight(bad, raster)


def test_buffer_line_output_is_a_real_boundary(tmp_path):
    path = write_features(
        str(tmp_path.joinpath("area.shp")), spatial_reference(32721), ogr.wkbPolygon,
        [(polygon(1000, 1000, 1200, 1200), {})],
    )
    output = createBuffer(path, str(tmp_path.joinpath("inset.shp")), -20, ogr.wkbLineString)
    geometry, _ = read_geometry(output)
    assert geometry.GetGeometryName() == "LINESTRING"
    assert geometry.Length() == pytest.approx(640)


def test_projected_raster_resolution_zeros_and_material_classes_survive_clipping(tmp_path):
    terrain = raster_file(tmp_path.joinpath("terrain.tif"), np.zeros((5, 5)), (1000, 30, 0, 2000, 0, -30))
    land = raster_file(tmp_path.joinpath("land.tif"), [[14, 14, 40, 40, 40]] * 5, (1000, 30, 0, 2000, 0, -30))
    cutline = write_features(
        str(tmp_path.joinpath("zone.shp")), spatial_reference(32721), ogr.wkbPolygon,
        [(polygon(1000, 1850, 1150, 2000), {})],
    )
    outputs = clipRasters([terrain, land], str(tmp_path), cutline, 32721)
    first, second = [gdal.Open(path) for path in outputs]
    assert first.GetGeoTransform()[1] == pytest.approx(30)
    values = first.ReadAsArray()
    assert np.any(values == 0)
    assert first.GetRasterBand(1).GetNoDataValue() != 0
    assert set(np.unique(second.ReadAsArray())) - {second.GetRasterBand(1).GetNoDataValue()} == {14, 40}


def test_global_raster_resolution_is_estimated_locally_not_over_global_utm_extent(tmp_path):
    source = raster_file(
        tmp_path.joinpath("global.tif"), np.ones((180, 360)),
        (-180, 1, 0, 90, 0, -1), epsg=4326,
    )
    cutline = write_features(
        str(tmp_path.joinpath("local.shp")), spatial_reference(4326), ogr.wkbPolygon,
        [(polygon(-57.5, -20.5, -56.5, -19.5), {})],
    )
    output = clipRasters([source], str(tmp_path), cutline, 32721)[0]
    raster = gdal.Open(output)
    assert 110_000 < raster.GetGeoTransform()[1] < 112_000
    assert raster.RasterXSize < 5


def test_longest_path_uses_connectivity_lengths_and_endpoint_tolerance():
    lines = [
        (ogr.CreateGeometryFromWkt("LINESTRING (-20 10, 10 0)"), {"ARCID": 1, "UP_CELLS": 10}),
        (ogr.CreateGeometryFromWkt("LINESTRING (0 20, 10 0)"), {"ARCID": 2, "UP_CELLS": 10}),
        (ogr.CreateGeometryFromWkt("LINESTRING (10.4 0.3, 20 0)"), {"ARCID": 3, "UP_CELLS": 30}),
    ]
    path = longest_connected_path(lines, polygon(20, -10, 30, 10), tolerance_m=1)
    assert [attributes["ARCID"] for _, attributes in path] == [1, 3]
    single = longest_connected_path([lines[-1]], polygon(20, -10, 30, 10), tolerance_m=1)
    assert len(single) == 1


def test_catchment_cycle_is_explicitly_rejected(tmp_path):
    fields = [ogr.FieldDefn("HYBAS_ID", ogr.OFTInteger64), ogr.FieldDefn("NEXT_DOWN", ogr.OFTInteger64)]
    source = write_features(
        str(tmp_path.joinpath("basins.shp")), spatial_reference(4326), ogr.wkbPolygon,
        [(polygon(0, 0, 1, 1), {"HYBAS_ID": 1, "NEXT_DOWN": 2}),
         (polygon(1, 0, 2, 1), {"HYBAS_ID": 2, "NEXT_DOWN": 1})], fields,
    )
    dataset = open_vector(source)
    with pytest.raises(ValueError, match="Cycle"):
        getCatchment(1, dataset.GetLayer(), str(tmp_path.joinpath("out")), dataset)


def test_dateline_utm_zone_and_out_of_coverage_coordinates():
    assert convert_wgs_to_utm(180, 0) == 32660
    with pytest.raises(ValueError, match="Coordinates"):
        convert_wgs_to_utm(0, 89)
