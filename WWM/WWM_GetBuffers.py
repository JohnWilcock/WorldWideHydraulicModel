"""Create metric buffers and explicitly extract boundaries when lines are needed."""

from osgeo import ogr

from WWM_GIS import geometry_parts, read_geometry, write_features


def createBuffer(inputfn: str, outputBufferfn: str, bufferDist: float, geomtype=ogr.wkbPolygon) -> str:
    """Buffer a projected geometry, returning polygons or their actual boundary."""
    geometry, reference = read_geometry(inputfn)
    if not reference.IsProjected() or abs(reference.GetLinearUnits() - 1) > 1e-8:
        raise ValueError("Buffer input must use a projected CRS in metres")
    buffered = geometry.Buffer(float(bufferDist))
    if buffered.IsEmpty():
        raise ValueError(f"Buffer {bufferDist} m leaves no geometry: {inputfn}")
    if geomtype == ogr.wkbLineString:
        records = [(part, {}) for part in geometry_parts(buffered.Boundary(), ogr.wkbLineString)]
    elif geomtype == ogr.wkbPolygon:
        records = [(buffered, {})]
    else:
        raise ValueError("Buffer output must be polygon or line")
    return write_features(outputBufferfn, reference, geomtype, records)
