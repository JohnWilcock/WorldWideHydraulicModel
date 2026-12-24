"""Extract annual maximum rainfall from correctly aligned polygon masks."""

import logging
import math
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr

from WWM_GIS import layer_reference, open_vector, transform_geometry


def _zonal_max(geometry, source_reference, raster) -> float:
    target = osr.SpatialReference()
    target.ImportFromWkt(raster.GetProjection())
    geometry = transform_geometry(geometry, source_reference, target)
    if geometry.GetGeometryName() not in ("POLYGON", "MULTIPOLYGON"):
        raise ValueError("Rainfall zones must be polygons")
    xmin, xmax, ymin, ymax = geometry.GetEnvelope()
    transform = raster.GetGeoTransform()
    inverse = gdal.InvGeoTransform(transform)
    corners = [
        gdal.ApplyGeoTransform(inverse, x, y)
        for x in (xmin, xmax) for y in (ymin, ymax)
    ]
    xoff = math.floor(min(x for x, _ in corners))
    yoff = math.floor(min(y for _, y in corners))
    xend = math.ceil(max(x for x, _ in corners))
    yend = math.ceil(max(y for _, y in corners))
    if xoff < 0 or yoff < 0 or xend > raster.RasterXSize or yend > raster.RasterYSize:
        raise ValueError("Rainfall zone extends outside the supplied AMAX raster")
    width, height = xend - xoff, yend - yoff
    mask = gdal.GetDriverByName("MEM").Create("", width, height, 1, gdal.GDT_Byte)
    origin = gdal.ApplyGeoTransform(transform, xoff, yoff)
    mask.SetGeoTransform((origin[0], transform[1], transform[2], origin[1], transform[4], transform[5]))
    mask.SetProjection(raster.GetProjection())
    memory = ogr.GetDriverByName("Memory").CreateDataSource("")
    layer = memory.CreateLayer("zone", target, geom_type=ogr.wkbMultiPolygon)
    feature = ogr.Feature(layer.GetLayerDefn())
    feature.SetGeometry(geometry)
    layer.CreateFeature(feature)
    # Coarse rainfall cells intersecting even a small catchment must contribute.
    gdal.RasterizeLayer(mask, [1], layer, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
    band = raster.GetRasterBand(1)
    values = band.ReadAsArray(xoff, yoff, width, height)
    inside = mask.ReadAsArray().astype(bool)
    valid = np.isfinite(values)
    nodata = band.GetNoDataValue()
    if nodata is not None:
        valid &= values != nodata
    if np.any(inside & ~valid):
        raise ValueError("Missing AMAX values inside the rainfall zone")
    if not np.any(inside):
        raise ValueError("Rainfall zone contains no raster samples")
    return float(values[inside].max())


def zonal_stats(feat, input_zone_polygon: str, input_value_raster: str) -> float:
    """Return the maximum for the supplied feature, excluding raster NoData."""
    zones = open_vector(input_zone_polygon)
    raster = gdal.Open(str(input_value_raster))
    if raster is None:
        raise FileNotFoundError(input_value_raster)
    return _zonal_max(feat.GetGeometryRef(), layer_reference(zones.GetLayer()), raster)


def loop_zonal_stats(input_zone_polygon: str, input_value_raster: str) -> dict:
    """Return per-feature rainfall maxima keyed by actual feature ID."""
    zones = open_vector(input_zone_polygon)
    layer = zones.GetLayer()
    reference = layer_reference(layer)
    raster = gdal.Open(str(input_value_raster))
    if raster is None:
        raise FileNotFoundError(input_value_raster)
    result = {
        feature.GetFID(): _zonal_max(feature.GetGeometryRef(), reference, raster)
        for feature in layer
    }
    if not result:
        raise ValueError(f"No rainfall zones in {input_zone_polygon}")
    return result


def main(input_zone_polygon: str, input_value_raster: str) -> dict:
    """Return rainfall zonal statistics."""
    return loop_zonal_stats(input_zone_polygon, input_value_raster)


def getAMAX(AMAX_folder: str, disolved_catchment_UTM: str) -> list[float]:
    """Read all supplied annual TIFFs in deterministic year/name order."""
    files = sorted(Path(AMAX_folder).glob("*.tif"))
    if len(files) < 2:
        raise ValueError(f"At least two annual rainfall grids are required: {AMAX_folder}")
    logging.info("Reading %s AMAX rasters", len(files))
    return [max(main(disolved_catchment_UTM, str(path)).values()) for path in files]
