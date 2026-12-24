"""Extract a connected upstream river path and measure it in projected metres."""

import math
from collections import defaultdict, deque
from pathlib import Path

from osgeo import ogr

from WWM_GIS import (
    geometry_parts, layer_reference, open_vector, read_geometry,
    spatial_reference, transform_geometry, write_features,
)


def _point(x: float, y: float) -> ogr.Geometry:
    point = ogr.Geometry(ogr.wkbPoint)
    point.AddPoint_2D(x, y)
    return point


def longest_connected_path(lines: list, receiving_polygon: ogr.Geometry, tolerance_m: float = 5) -> list:
    """Find the longest directed path to the single receiving-basin inlet.

    :param lines: Projected metre-based (line geometry, attributes) pairs.
    :param receiving_polygon: Projected receiving-basin polygon.
    :param tolerance_m: Endpoint snapping and outlet matching distance.
    :return: Path pairs ordered from upstream to downstream.
    """
    if not math.isfinite(tolerance_m) or tolerance_m <= 0:
        raise ValueError("River endpoint tolerance must be finite and positive")
    if not lines:
        raise ValueError("No upstream river lines intersect the contributing catchment")
    nodes = []
    buckets = defaultdict(list)

    def node_id(coordinate):
        x, y = coordinate[:2]
        cell = (math.floor(x / tolerance_m), math.floor(y / tolerance_m))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for index in buckets[(cell[0] + dx, cell[1] + dy)]:
                    if math.hypot(nodes[index][0] - x, nodes[index][1] - y) <= tolerance_m:
                        return index
        index = len(nodes)
        nodes.append((x, y))
        buckets[cell].append(index)
        return index

    incoming = defaultdict(list)
    outgoing = defaultdict(list)
    ends = []
    for index, (geometry, _) in enumerate(lines):
        points = geometry.GetPoints()
        start, stop = node_id(points[0]), node_id(points[-1])
        if start == stop:
            raise ValueError("River reach is shorter than endpoint tolerance or forms a loop")
        ends.append((start, stop))
        outgoing[start].append(index)
        incoming[stop].append(index)
    outlets = [
        node for node, coordinate in enumerate(nodes)
        if not outgoing[node] and _point(*coordinate).Distance(receiving_polygon) <= tolerance_m
    ]
    if len(outlets) != 1:
        raise ValueError(
            f"Expected one connected upstream inflow, found {len(outlets)}. "
            "Multiple inlets require separate inflow boundaries."
        )
    indegree = {node: len(incoming[node]) for node in range(len(nodes))}
    pending = deque(node for node, count in indegree.items() if not count)
    distances = defaultdict(float)
    predecessor = {}
    processed = 0
    while pending:
        node = pending.popleft()
        processed += 1
        for index in outgoing[node]:
            stop = ends[index][1]
            distance = distances[node] + lines[index][0].Length()
            if distance > distances[stop]:
                distances[stop] = distance
                predecessor[stop] = index
            indegree[stop] -= 1
            if not indegree[stop]:
                pending.append(stop)
    if processed != len(nodes):
        raise ValueError("Cycle detected in the river network")
    result = []
    node = outlets[0]
    while node in predecessor:
        index = predecessor[node]
        result.append(lines[index])
        node = ends[index][0]
    if not result:
        raise ValueError("No river path reaches the receiving catchment")
    return list(reversed(result))


def getRiver(fullRiverDataset: str, wDir: str, catchment: str, first_catchment_fn: str, is_us_catchment_boolean: bool, out_srid: int | None = None):
    """Return river paths, downstream/upstream points, and connected length in metres."""
    first, first_reference = read_geometry(first_catchment_fn)
    if not is_us_catchment_boolean:
        return 0, "", "", "", "", 0
    upstream, upstream_reference = read_geometry(catchment)
    if out_srid is None:
        centre = transform_geometry(first.Centroid(), first_reference, spatial_reference(4326))
        zone = min(60, math.floor((centre.GetX() + 180) / 6) + 1)
        out_srid = (32600 if centre.GetY() >= 0 else 32700) + zone
    metric = spatial_reference(out_srid)
    receiving = transform_geometry(first, first_reference, metric)
    rivers = open_vector(fullRiverDataset)
    layer = rivers.GetLayer()
    source = layer_reference(layer)
    zone = transform_geometry(upstream, upstream_reference, source)
    layer.SetSpatialFilter(zone)
    fields = list(layer.schema)
    lines = []
    for feature in layer:
        clipped = feature.GetGeometryRef().Intersection(zone)
        for part in geometry_parts(clipped, ogr.wkbLineString):
            line = transform_geometry(part, source, metric)
            if line.Length() > 0:
                lines.append((line, feature.items()))
    lines.sort(key=lambda item: (item[1]["ARCID"], item[0].ExportToWkt()))
    path = longest_connected_path(lines, receiving)
    directory = Path(wDir)
    all_rivers = str(directory.joinpath("full_river.shp"))
    centreline = str(directory.joinpath("catchment_river.shp"))
    downstream_point = str(directory.joinpath("p1.shp"))
    upstream_point = str(directory.joinpath("p2.shp"))
    write_features(all_rivers, metric, ogr.wkbLineString, lines, fields)
    write_features(centreline, metric, ogr.wkbLineString, path, fields)
    downstream = _point(*path[-1][0].GetPoints()[-1][:2])
    upstream = _point(*path[0][0].GetPoints()[0][:2])
    write_features(downstream_point, metric, ogr.wkbPoint, [(downstream, {})])
    write_features(upstream_point, metric, ogr.wkbPoint, [(upstream, {})])
    return (
        path[-1][1]["UP_CELLS"], centreline, all_rivers, downstream_point,
        upstream_point, sum(line.Length() for line, _ in path),
    )
