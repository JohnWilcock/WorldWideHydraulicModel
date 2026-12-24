"""Write typed, projected TUFLOW boundary and active-area GIS layers."""

from pathlib import Path

from osgeo import ogr

from WWM_GIS import geometry_parts, read_geometry, write_features


def _bc_fields() -> list:
    return [
        ogr.FieldDefn(name, ogr.OFTString if name in ("Type", "Flags", "Name") else ogr.OFTReal)
        for name in ("Type", "Flags", "Name", "f", "d", "td", "a", "b")
    ]


def _write_bc(path: str, reference, geometry, kind: str) -> str:
    values = {
        "Type": kind, "Flags": "", "Name": "Qin" if kind == "QT" else "",
        "f": 0.0, "d": 0.0, "td": 0.0, "a": 0.0, "b": 0.001 if kind == "HQ" else 0.0,
    }
    records = [(part, values) for part in geometry_parts(geometry, ogr.wkbLineString) if part.Length() > 0]
    if not records:
        raise ValueError(f"No usable {kind} boundary segments")
    return write_features(path, reference, ogr.wkbLineString, records, _bc_fields())


def erase(baseFile: str, eraseFile: str, outFile: str) -> str:
    """Create an HQ boundary by removing all mask polygons from a line."""
    base, reference = read_geometry(baseFile)
    mask, mask_reference = read_geometry(eraseFile)
    if not reference.IsSame(mask_reference):
        raise ValueError("Boundary and erase mask must have the same CRS")
    return _write_bc(outFile, reference, base.Difference(mask), "HQ")


def setInflowBC(d_is_us_catchment_boolean, b1, b2, b4, b5, wDir, mDir):
    """Select the inset-boundary segment closest to the verified river entry."""
    if not d_is_us_catchment_boolean:
        return ""
    boundary, reference = read_geometry(b1)
    point, point_reference = read_geometry(str(Path(wDir).joinpath("p1.shp")))
    if not reference.IsSame(point_reference):
        raise ValueError("Inflow point and boundary must have matching CRS")
    mask, _ = read_geometry(b4)
    parts = list(geometry_parts(boundary.Intersection(mask), ogr.wkbLineString))
    if not parts:
        raise ValueError("The river entry buffer does not meet the inset model boundary")
    segment = min(parts, key=lambda part: part.Distance(point)).Clone()
    middle = segment.Value(segment.Length() / 2)
    points = segment.GetPoints()
    flow_x, flow_y = middle.GetX() - point.GetX(), middle.GetY() - point.GetY()
    line_x, line_y = points[-1][0] - points[0][0], points[-1][1] - points[0][1]
    cross = line_x * flow_y - line_y * flow_x
    if abs(cross) < 1e-8:
        raise ValueError("Cannot determine left-bank-to-right-bank inflow orientation")
    if cross < 0:
        oriented = ogr.Geometry(ogr.wkbLineString)
        for coordinate in reversed(points):
            oriented.AddPoint_2D(*coordinate[:2])
        segment = oriented
    return _write_bc(str(Path(mDir).joinpath("2D_BC_Inflow.shp")), reference, segment, "QT")


def set2DCode(UTM_first_catchment_fn: str, wDir: str) -> str:
    """Write the active receiving-catchment area."""
    geometry, reference = read_geometry(UTM_first_catchment_fn)
    return write_features(str(Path(wDir).joinpath("2D_BC_code.shp")), reference, ogr.wkbPolygon, [(geometry, {})])


def setModelFiles(UTM_fn: list, wDir: str, d_is_us_catchment_boolean: bool) -> str:
    """Create edge, optional inflow, and code layers from projected inputs."""
    directory = Path(wDir).joinpath("Model", "model", "shp")
    directory.mkdir(parents=True, exist_ok=True)
    edge = str(directory.joinpath("2D_Edge_BC.shp"))
    if d_is_us_catchment_boolean:
        erase(UTM_fn[7], UTM_fn[11], edge)
    else:
        boundary, reference = read_geometry(UTM_fn[7])
        _write_bc(edge, reference, boundary, "HQ")
    inflow = setInflowBC(
        d_is_us_catchment_boolean, UTM_fn[7], UTM_fn[8], UTM_fn[10],
        UTM_fn[11], wDir, str(directory),
    )
    set2DCode(UTM_fn[2], str(directory))
    return inflow
