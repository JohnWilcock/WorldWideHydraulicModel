"""Generate a basic hydraulic model without import-time processing or fixed sites."""

import configparser
import json
import logging
import math
from pathlib import Path

import numpy as np
from osgeo import ogr

import WWM_GetAMAX
import WWM_GetBounds
import WWM_GetBuffers
import WWM_GetCatchment
import WWM_GetHeight
import WWM_GetModelRasters
import WWM_GetRain
import WWM_GetRiver
import WWM_SetModelFiles
import WWM_WriteModelControlFiles
from WWM_GIS import (
    layer_reference, open_vector, read_geometry, spatial_reference,
    transform_geometry, write_features,
)


def convert_wgs_to_utm(lon: float, lat: float) -> int:
    """Choose a UTM CRS, rejecting coordinates outside UTM coverage."""
    lon, lat = float(lon), float(lat)
    if not math.isfinite(lon) or not math.isfinite(lat) or not -180 <= lon <= 180 or not -80 <= lat <= 84:
        raise ValueError("Coordinates must lie within longitude [-180, 180], latitude [-80, 84]")
    zone = min(60, math.floor((lon + 180) / 6) + 1)
    return (32600 if lat >= 0 else 32700) + zone


def transformShp(inshp: str, outshp: str, out_epsg: int, in_epsg: int | None = None) -> str:
    """Reproject a vector layer, using its stored CRS unless explicitly overridden."""
    dataset = open_vector(inshp)
    layer = dataset.GetLayer()
    source = spatial_reference(in_epsg) if in_epsg is not None else layer_reference(layer)
    target = spatial_reference(out_epsg)
    records = [
        (transform_geometry(feature.GetGeometryRef(), source, target), feature.items())
        for feature in layer
    ]
    return write_features(outshp, target, layer.GetGeomType(), records, list(layer.schema))


def getCatchmentID(studyPointFile: str, HydroShedsCatchments: str, wDir: str):
    """Return one unambiguous basin and its read-only source layer/dataset."""
    point, point_reference = read_geometry(studyPointFile)
    dataset = open_vector(HydroShedsCatchments)
    layer = dataset.GetLayer()
    point = transform_geometry(point, point_reference, layer_reference(layer))
    layer.SetSpatialFilter(point)
    matches = [
        feature.GetField("HYBAS_ID")
        for feature in layer if feature.GetGeometryRef().Intersects(point)
    ]
    layer.SetSpatialFilter(None)
    layer.ResetReading()
    if len(matches) != 1:
        raise ValueError(f"Expected one study catchment, found {len(matches)}; avoid basin boundaries")
    return matches[0], layer, dataset


def inputToUTM(lat: float, lon: float, wDir: str) -> tuple[str, int]:
    """Write the study point in WGS84 and the selected UTM projection."""
    epsg = convert_wgs_to_utm(lon, lat)
    directory = Path(wDir)
    directory.mkdir(parents=True, exist_ok=True)
    point = ogr.Geometry(ogr.wkbPoint)
    point.AddPoint_2D(float(lon), float(lat))
    wgs = str(directory.joinpath("StudyLocation4326.shp"))
    write_features(wgs, spatial_reference(4326), ogr.wkbPoint, [(point, {})])
    transformShp(wgs, str(directory.joinpath("StudyLocationUTM.shp")), epsg)
    return wgs, epsg


def load_config(config_filename: str) -> configparser.ConfigParser:
    """Read configuration relative to this module, not the launching process."""
    path = Path(config_filename)
    if not path.is_absolute():
        path = Path(__file__).parent.joinpath(path)
    config = configparser.ConfigParser()
    if not config.read(path):
        raise OSError(f"Cannot read configuration: {path}")
    return config


def getHydrosheds(studyPointFile: str, data_root: str | None = None) -> tuple[str, str, str, str, str]:
    """Resolve the supplied continent-specific data and check its availability."""
    root = Path(data_root) if data_root is not None else Path(__file__).parent
    point, point_reference = read_geometry(studyPointFile)
    continents = open_vector(str(root.joinpath("Hydrosheds", "Level1_all.shp")))
    layer = continents.GetLayer()
    point = transform_geometry(point, point_reference, layer_reference(layer))
    matches = [feature.items() for feature in layer if feature.GetGeometryRef().Intersects(point)]
    if len(matches) != 1:
        raise ValueError(f"Expected one supported continent, found {len(matches)}")
    region, dtm = matches[0]["Name"], matches[0]["DTM90Name"]
    paths = (
        root.joinpath("Hydrosheds", "Basins", f"hybas_{region}_lev12_v1c.shp"),
        root.joinpath("Hydrosheds", "DTM", f"{dtm}.tif"),
        root.joinpath("Hydrosheds", "Rivers", f"{region}_riv_15s.shp"),
        root.joinpath("AMAX", "1dAMAX"),
        root.joinpath("Hydrosheds", "LandCover", "GLOBCOVER_L4_200901_200912_V2.3.tif"),
    )
    for path in paths:
        if not path.exists():
            raise FileNotFoundError(f"Required data are not supplied for this location: {path}")
    return tuple(str(path) for path in paths)


def run_model(
    latitude: float, longitude: float, working_dir: str, data_root: str | None = None,
    aep: float = 0.01, storm_duration_hrs: float = 24, runoff_fraction: float = 0.75,
    hydrology_timestep_hrs: float = 0.1, recession_hrs: float = 12,
    tuflow_executable: str | None = None,
    *, cell_size_m: float = 30, max_cells: int | None = None, demo_model: bool = False,
) -> dict:
    """Generate model input files using the supplied global-data assumptions."""
    convert_wgs_to_utm(longitude, latitude)
    WWM_GetRain.getRainfallByAEP(aep, 0, 1)
    WWM_GetRain.rainfall_profile(storm_duration_hrs, timestep_hrs=hydrology_timestep_hrs)
    if not math.isfinite(float(runoff_fraction)) or not 0 <= float(runoff_fraction) <= 1:
        raise ValueError("Runoff fraction must be between zero and one")
    if not math.isfinite(float(recession_hrs)) or float(recession_hrs) < 0:
        raise ValueError("Recession duration must be finite and nonnegative")
    directory = Path(working_dir).resolve()
    root = Path(data_root).resolve() if data_root is not None else Path(__file__).parent.resolve()
    if directory == root:
        raise ValueError("Output directory must differ from the input data root")
    point_file, epsg = inputToUTM(latitude, longitude, str(directory))
    basins, dtm, rivers, amax, landcover = getHydrosheds(point_file, str(root))
    basin_id, layer, dataset = getCatchmentID(point_file, basins, str(directory))
    full, dissolved, _, has_upstream, first = WWM_GetCatchment.getCatchment(basin_id, layer, str(directory), dataset)
    _, centreline, all_rivers, downstream_point, upstream_point, length_m = WWM_GetRiver.getRiver(
        rivers, str(directory), dissolved, first, has_upstream, epsg
    )
    input_files = [full, dissolved, first, centreline, all_rivers, downstream_point, upstream_point]
    projected = []
    for index, path in enumerate(input_files):
        if has_upstream or index == 2:
            output = str(directory.joinpath("UTM_" + Path(path).name))
            transformShp(path, output, epsg)
            projected.append(output)
        else:
            projected.append("")
    for name, source, distance, kind in (
        ("catchment_inset", projected[2], -200, ogr.wkbLineString),
        ("catchment_buffer", projected[2], 200, ogr.wkbPolygon),
        ("rainfall_support", projected[1] if has_upstream else projected[2], 12500 if has_upstream else 25000, ogr.wkbPolygon),
        ("inflow_small", projected[5] if has_upstream else projected[2], 600, ogr.wkbPolygon),
        ("inflow_large", projected[5] if has_upstream else projected[2], 1000, ogr.wkbPolygon),
    ):
        projected.append(WWM_GetBuffers.createBuffer(source, str(directory.joinpath(name + ".shp")), distance, kind))
    bbox, _ = WWM_GetBounds.getBounds(projected[8])
    raster_names = WWM_GetModelRasters.clipRasters([dtm, landcover], str(directory), projected[8], epsg)
    inflow_boundary = WWM_SetModelFiles.setModelFiles(projected, str(directory), has_upstream)
    annual_maxima = WWM_GetAMAX.getAMAX(amax, projected[9])
    total_rainfall_mm = WWM_GetRain.calculateTotalRainfall(aep, annual_maxima)
    if total_rainfall_mm <= 0:
        raise ValueError("The estimated design rainfall is nonpositive")
    discharge = None
    discharge_times = None
    upstream_area_km2 = 0.0
    if has_upstream:
        upstream_geometry, _ = read_geometry(projected[1])
        upstream_area_km2 = upstream_geometry.Area() / 1e6
        downstream_height, upstream_height = WWM_GetHeight.getHeights(downstream_point, upstream_point, dtm)
        _, discharge = WWM_GetRain.getFlowFromDescriptors(
            downstream_height, upstream_height, length_m, upstream_area_km2,
            runoff_fraction, storm_duration_hrs, total_rainfall_mm, hydrology_timestep_hrs,
        )
        discharge_times = np.arange(len(discharge)) * hydrology_timestep_hrs
    fractions, rainfall_times = WWM_GetRain.rainfall_profile(
        storm_duration_hrs, timestep_hrs=hydrology_timestep_hrs
    )
    fractions = np.asarray(fractions) * runoff_fraction
    grid_summary = WWM_WriteModelControlFiles.writeControlFiles(
        has_upstream, str(directory), rainfall_times, fractions, total_rainfall_mm,
        bbox, raster_names, inflow_boundary, discharge,
        inflow_timestep_series=discharge_times, recession_hrs=recession_hrs,
        tuflow_executable=tuflow_executable,
        cell_size_m=cell_size_m, max_cells=max_cells, demo_model=demo_model,
    )
    summary = {
        "HYBAS_ID": basin_id, "latitude": latitude, "longitude": longitude,
        "utm_epsg": epsg, "has_upstream_inflow": has_upstream,
        "upstream_area_km2": upstream_area_km2, "upstream_path_length_m": length_m,
        "design_rainfall_mm": total_rainfall_mm,
        "effective_rainfall_mm": float(np.sum(fractions) * total_rainfall_mm),
        "upstream_runoff_volume_m3": float(np.sum(discharge) * hydrology_timestep_hrs * 3600) if discharge is not None else 0,
        "output_directory": str(directory.joinpath("Model")),
        **grid_summary,
    }
    directory.joinpath("generation_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    logging.info("Generated model for basin %s in %s", basin_id, summary["output_directory"])
    return summary


if __name__ == "__main__":
    from main import main
    raise SystemExit(main())
