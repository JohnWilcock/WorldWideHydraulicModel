"""Clip and reproject model rasters while preserving valid zeros and classes."""

import math
from pathlib import Path

from osgeo import gdal, ogr, osr

from WWM_GIS import read_geometry, spatial_reference, transform_geometry


def clipRasters(inputRasterList: list, wDir: str, first_catchment_fn: str, out_srid: int) -> list[str]:
    """Project native pixel vectors locally, with square nearest-neighbour cells."""
    directory = Path(wDir).joinpath("Model", "model", "shp")
    directory.mkdir(parents=True, exist_ok=True)
    target_reference = spatial_reference(out_srid)
    target = target_reference.ExportToWkt()
    zone, zone_reference = read_geometry(first_catchment_fn)
    outputs = []
    for path in inputRasterList:
        source = gdal.Open(str(path))
        if source is None:
            raise FileNotFoundError(path)
        source_reference = osr.SpatialReference()
        source_reference.ImportFromWkt(source.GetProjection())
        centre = transform_geometry(zone.Centroid(), zone_reference, source_reference)
        transform = source.GetGeoTransform()
        pixels = []
        for dx, dy in ((0, 0), (transform[1], transform[4]), (transform[2], transform[5])):
            point = ogr.Geometry(ogr.wkbPoint)
            point.AddPoint_2D(centre.GetX() + dx, centre.GetY() + dy)
            pixels.append(transform_geometry(point, source_reference, target_reference))
        resolution = max(pixels[0].Distance(pixels[1]), pixels[0].Distance(pixels[2]))
        if not math.isfinite(resolution) or resolution <= 0:
            raise ValueError(f"Cannot determine local projected pixel resolution: {path}")
        nodata = source.GetRasterBand(1).GetNoDataValue()
        if nodata is None:
            nodata = -9999
        tif = directory.joinpath(Path(path).stem + "clipped.tif")
        asc = tif.with_suffix(".asc")
        warped = gdal.Warp(
            str(tif), source, cutlineDSName=str(first_catchment_fn),
            cropToCutline=True, dstSRS=target, dstNodata=nodata,
            xRes=resolution, yRes=resolution, targetAlignedPixels=True,
            resampleAlg="near",
        )
        if warped is None:
            raise RuntimeError(f"Failed to clip raster: {path}")
        translated = gdal.Translate(str(asc), warped, format="AAIGrid")
        if translated is None:
            raise RuntimeError(f"Failed to write ASCII grid: {asc}")
        translated = None
        warped = None
        outputs.append(str(asc))
    return outputs
