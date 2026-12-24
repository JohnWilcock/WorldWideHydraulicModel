"""Extract the approved real-data fixtures without downloading or changing sources."""

import argparse
import json
import math
import sys
from pathlib import Path

from osgeo import gdal, ogr

sys.path.insert(0, str(Path(__file__).resolve().parents[1].joinpath("WWM")))

from WWM_GIS import layer_reference, open_vector, read_geometry, spatial_reference, transform_geometry, write_features


CASES = (
    ("headwater", -20.337500, -56.078125, 6120711790, None),
    ("single_inflow", -10.430217, -61.623518, 6120493280, 6121156050),
)


def crop_raster(source: Path, destination: Path, bounds: tuple) -> None:
    """Copy a pixel-aligned source window, preserving values and metadata."""
    raster = gdal.Open(str(source))
    inverse = gdal.InvGeoTransform(raster.GetGeoTransform())
    xmin, xmax, ymin, ymax = bounds
    left, top = gdal.ApplyGeoTransform(inverse, xmin, ymax)
    right, bottom = gdal.ApplyGeoTransform(inverse, xmax, ymin)
    xoff, yoff = math.floor(left) - 1, math.floor(top) - 1
    xend, yend = math.ceil(right) + 1, math.ceil(bottom) + 1
    if xoff < 0 or yoff < 0 or xend > raster.RasterXSize or yend > raster.RasterYSize:
        raise ValueError(f"Fixture crop outside source coverage: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    output = gdal.Translate(
        str(destination), raster, format="GTiff",
        srcWin=[xoff, yoff, xend - xoff, yend - yoff],
        creationOptions=["COMPRESS=DEFLATE", "PREDICTOR=2"],
    )
    if output is None:
        raise RuntimeError(f"Failed to write fixture {destination}")
    output = None


def build_fixtures(source: Path, destination: Path) -> None:
    """Build two self-contained data roots with the original application layout."""
    source, destination = source.resolve(), destination.resolve()
    for name, *_ in CASES:
        root = destination.joinpath(name)
        if source == root or root in source.parents:
            raise ValueError(f"Fixture output would overwrite source data: {root}")
    gdal.SetConfigOption("GDAL_PAM_ENABLED", "NO")
    basins = open_vector(str(source.joinpath("Hydrosheds", "Basins", "hybas_sa_lev12_v1c.shp")))
    basin_layer = basins.GetLayer()
    reference = layer_reference(basin_layer)
    rivers = open_vector(str(source.joinpath("Hydrosheds", "Rivers", "sa_riv_15s.shp")))
    river_layer = rivers.GetLayer()
    continents = open_vector(str(source.joinpath("Hydrosheds", "Level1_all.shp")))
    rainfall_files = sorted(source.joinpath("AMAX", "1dAMAX").glob("*.tif"))
    if len(rainfall_files) < 2:
        raise ValueError("At least two local AMAX years are required")
    for name, latitude, longitude, basin_id, upstream_id in CASES:
        root = destination.joinpath(name)
        ids = [basin_id] + ([upstream_id] if upstream_id is not None else [])
        basin_layer.SetAttributeFilter('"HYBAS_ID" IN (' + ",".join(map(str, ids)) + ")")
        selected = [(f.GetGeometryRef().Clone(), f.items()) for f in basin_layer]
        basin_layer.SetAttributeFilter(None)
        if {attributes["HYBAS_ID"] for _, attributes in selected} != set(ids):
            raise ValueError(f"Missing approved basin IDs: {ids}")
        basin_path = root.joinpath("Hydrosheds", "Basins", "hybas_sa_lev12_v1c.shp")
        write_features(str(basin_path), reference, ogr.wkbPolygon, selected, list(basin_layer.schema))
        combined, _ = read_geometry(str(basin_path))
        river_layer.SetSpatialFilter(combined)
        selected_rivers = [
            (f.GetGeometryRef().Clone(), f.items())
            for f in river_layer if f.GetGeometryRef().Intersects(combined)
        ]
        river_layer.SetSpatialFilter(None)
        write_features(
            str(root.joinpath("Hydrosheds", "Rivers", "sa_riv_15s.shp")),
            layer_reference(river_layer), ogr.wkbLineString,
            selected_rivers, list(river_layer.schema),
        )
        zone = math.floor((longitude + 180) / 6) + 1
        projected = spatial_reference(32700 + zone)
        support = transform_geometry(combined, reference, projected).Buffer(25000)
        support = transform_geometry(support, projected, reference)
        bounds = support.GetEnvelope()
        continent_layer = continents.GetLayer()
        continent_layer.SetAttributeFilter('"Name" = \'sa\'')
        continent_features = [
            (f.GetGeometryRef().Intersection(support), f.items()) for f in continent_layer
        ]
        continent_layer.SetAttributeFilter(None)
        write_features(
            str(root.joinpath("Hydrosheds", "Level1_all.shp")),
            layer_reference(continent_layer), ogr.wkbPolygon,
            continent_features, list(continent_layer.schema),
        )
        for relative in (
            Path("Hydrosheds", "DTM", "SAM.tif"),
            Path("Hydrosheds", "LandCover", "GLOBCOVER_L4_200901_200912_V2.3.tif"),
        ):
            crop_raster(source.joinpath(relative), root.joinpath(relative), bounds)
        for path in rainfall_files:
            crop_raster(path, root.joinpath("AMAX", "1dAMAX", path.name), bounds)
        metadata = {
            "case": name, "latitude": latitude, "longitude": longitude,
            "HYBAS_ID": basin_id, "upstream_basin_ids": ids[1:],
            "data_root": ".", "basin_count": len(selected),
            "rainfall_years": [int(path.stem) for path in rainfall_files],
            "source": "Existing user-supplied HydroSHEDS/HydroBASINS, SAM DTM, GlobCover 2009 and annual rainfall grids.",
            "attribution": "HydroBASINS: Lehner and Grill (2013), Hydrological Processes 27(15), 2171-2186. Retain all original dataset licence terms.",
            "terrain_limitation": "Native approximately 90 m elevation, not channel bathymetry; the inflow case is forest-covered.",
        }
        root.joinpath("case.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        print(f"{name}: {len(selected)} basin(s), {len(selected_rivers)} river feature(s), {len(rainfall_files)} rainfall years", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-data", type=Path, required=True)
    parser.add_argument(
        "--output", type=Path,
        default=Path(__file__).resolve().parents[1].joinpath("test_data", "generated"),
    )
    args = parser.parse_args()
    build_fixtures(args.source_data.resolve(), args.output.resolve())
