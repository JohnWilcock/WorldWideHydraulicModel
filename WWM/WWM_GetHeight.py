"""Sample native raster elevations without integer conversion or CRS assumptions."""

import math

from osgeo import gdal, osr

from WWM_GIS import read_geometry, transform_geometry


def getHeight(pnt1path: str, dtmpath: str) -> float:
    """Sample exactly one point, rejecting missing or out-of-extent terrain."""
    point, source = read_geometry(pnt1path)
    if point.GetGeometryName() != "POINT":
        raise ValueError("Elevation sampling requires exactly one point")
    raster = gdal.Open(str(dtmpath))
    if raster is None:
        raise FileNotFoundError(dtmpath)
    target = osr.SpatialReference()
    target.ImportFromWkt(raster.GetProjection())
    point = transform_geometry(point, source, target)
    x, y = gdal.ApplyGeoTransform(
        gdal.InvGeoTransform(raster.GetGeoTransform()), point.GetX(), point.GetY()
    )
    x, y = math.floor(x), math.floor(y)
    if not (0 <= x < raster.RasterXSize and 0 <= y < raster.RasterYSize):
        raise ValueError(f"Elevation point outside DTM: {pnt1path}")
    band = raster.GetRasterBand(1)
    value = float(band.ReadAsArray(x, y, 1, 1)[0, 0])
    if not math.isfinite(value) or value == band.GetNoDataValue():
        raise ValueError(f"Missing DTM elevation at {pnt1path}")
    return value


def getHeights(p1: str, p2: str, DTM: str) -> tuple[float, float]:
    """Return the two point elevations in native terrain units (metres)."""
    return getHeight(p1, DTM), getHeight(p2, DTM)
