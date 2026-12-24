"""Select the study basin and traverse upstream HydroBASINS topology iteratively."""

from collections import defaultdict
from pathlib import Path

from osgeo import ogr

from WWM_GIS import layer_reference, read_geometry, write_features


def dissolve(input: str, output: str, multipoly: bool = True, overwrite: bool = True) -> bool:
    """Union a basin layer, preserving its CRS."""
    if Path(output).exists() and not overwrite:
        raise FileExistsError(output)
    geometry, reference = read_geometry(input)
    write_features(output, reference, ogr.wkbPolygon, [(geometry, {})])
    return True


def getCatchment(MasterCatchmentID: int, MEMLayer, WorkingDir: str, MEMsource):
    """Return the existing five outputs, including only genuinely upstream basins."""
    MEMLayer.SetAttributeFilter(None)
    MEMLayer.ResetReading()
    reference = layer_reference(MEMLayer)
    fields = list(MEMLayer.schema)
    records = {}
    predecessors = defaultdict(list)
    for feature in MEMLayer:
        basin_id = feature.GetField("HYBAS_ID")
        if basin_id in records:
            raise ValueError(f"Duplicate HydroBASINS ID: {basin_id}")
        records[basin_id] = (feature.GetGeometryRef().Clone(), feature.items())
        predecessors[feature.GetField("NEXT_DOWN")].append(basin_id)
    if MasterCatchmentID not in records:
        raise ValueError(f"Study basin not found: {MasterCatchmentID}")
    upstream = []
    visited = {MasterCatchmentID}
    pending = list(predecessors[MasterCatchmentID])
    while pending:
        basin_id = pending.pop()
        if basin_id in visited:
            raise ValueError(f"Cycle in upstream catchment topology at {basin_id}")
        visited.add(basin_id)
        upstream.append(records[basin_id])
        pending.extend(predecessors[basin_id])
    directory = Path(WorkingDir)
    first = str(directory.joinpath("first_catchment.shp"))
    full = str(directory.joinpath("full_catchment.shp"))
    dissolved = str(directory.joinpath("full_catchment_disolved.shp"))
    write_features(first, reference, ogr.wkbPolygon, [records[MasterCatchmentID]], fields)
    write_features(full, reference, ogr.wkbPolygon, upstream, fields)
    area = 0.0
    if upstream:
        dissolve(full, dissolved)
        geometry, _ = read_geometry(dissolved)
        area = geometry.Area()
    return full, dissolved, area, bool(upstream), first
