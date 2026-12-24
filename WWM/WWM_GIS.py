"""Shared GDAL/OGR operations with explicit errors and consistent axis order."""

import os
from pathlib import Path

from osgeo import gdal, ogr, osr

gdal.UseExceptions()
ogr.UseExceptions()


def spatial_reference(epsg: int) -> osr.SpatialReference:
    """Create a spatial reference using traditional GIS coordinate order."""
    reference = osr.SpatialReference()
    reference.ImportFromEPSG(int(epsg))
    reference.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return reference


def layer_reference(layer: ogr.Layer) -> osr.SpatialReference:
    """Read a layer CRS without modifying the source definition."""
    reference = layer.GetSpatialRef()
    if reference is None:
        raise ValueError(f"Missing coordinate reference system: {layer.GetName()}")
    reference = reference.Clone()
    reference.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return reference


def open_vector(path: str) -> ogr.DataSource:
    """Open vector data read-only."""
    dataset = ogr.Open(str(path))
    if dataset is None:
        raise FileNotFoundError(f"Cannot open vector data: {path}")
    return dataset


def transform_geometry(
    geometry: ogr.Geometry, source: osr.SpatialReference, target: osr.SpatialReference
) -> ogr.Geometry:
    """Transform a clone, leaving the input geometry unchanged."""
    source = source.Clone()
    target = target.Clone()
    source.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    target.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    result = geometry.Clone()
    result.Transform(osr.CoordinateTransformation(source, target))
    return result


def geometry_parts(geometry: ogr.Geometry, kind: int):
    """Yield owned clones of the nonempty primitive geometry parts."""
    if geometry.IsEmpty():
        return
    if ogr.GT_Flatten(geometry.GetGeometryType()) == kind:
        yield geometry.Clone()
    else:
        for index in range(geometry.GetGeometryCount()):
            yield from geometry_parts(geometry.GetGeometryRef(index), kind)


def read_geometry(path: str) -> tuple[ogr.Geometry, osr.SpatialReference]:
    """Read and union all geometries in a vector layer."""
    dataset = open_vector(path)
    layer = dataset.GetLayer()
    reference = layer_reference(layer)
    result = None
    for feature in layer:
        geometry = feature.GetGeometryRef()
        if geometry is None or geometry.IsEmpty():
            raise ValueError(f"Empty geometry in {path}")
        result = geometry.Clone() if result is None else result.Union(geometry)
    if result is None or result.IsEmpty():
        raise ValueError(f"No geometries in {path}")
    return result, reference


def write_features(
    path: str,
    reference: osr.SpatialReference,
    geometry_type: int,
    records: list,
    fields: list | None = None,
) -> str:
    """Write geometry/attribute pairs and flush the shapefile before returning."""
    path = str(path)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    driver = ogr.GetDriverByName("ESRI Shapefile")
    if os.path.exists(path):
        if driver.DeleteDataSource(path) != 0:
            raise OSError(f"Cannot replace shapefile; close any open GIS handles: {path}")
    dataset = driver.CreateDataSource(path)
    layer = dataset.CreateLayer(Path(path).stem, reference, geom_type=geometry_type)
    if fields:
        for field in fields:
            layer.CreateField(field)
    else:
        layer.CreateField(ogr.FieldDefn("id", ogr.OFTInteger))
    for index, (geometry, attributes) in enumerate(records, start=1):
        if geometry is None or geometry.IsEmpty():
            raise ValueError(f"Cannot write empty geometry to {path}")
        feature = ogr.Feature(layer.GetLayerDefn())
        output = geometry.Clone()
        output.FlattenTo2D()
        feature.SetGeometry(output)
        if fields:
            for name, value in attributes.items():
                if value is not None:
                    feature.SetField(name, value)
        else:
            feature.SetField("id", index)
        layer.CreateFeature(feature)
    layer = None
    dataset = None
    return path
