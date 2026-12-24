"""Run model generation against the two approved, locally extracted catchments."""

import csv
import json
from pathlib import Path

import numpy as np
import pytest
from osgeo import ogr

from WWM_GetStudyArea import run_model
from WWM_GIS import open_vector, read_geometry
from build_fixtures import build_fixtures


def test_fixture_extraction_refuses_to_replace_input_data(tmp_path):
    with pytest.raises(ValueError, match="overwrite"):
        build_fixtures(tmp_path.joinpath("headwater"), tmp_path)


@pytest.mark.parametrize("name", ["headwater", "single_inflow"])
def test_approved_catchment_generates_consistent_model(name, tmp_path):
    root = Path(__file__).resolve().parents[1].joinpath("test_data", "generated", name)
    if not root.joinpath("case.json").is_file():
        pytest.skip("Extract approved local data with tests/build_fixtures.py first")
    case = json.loads(root.joinpath("case.json").read_text())
    summary = run_model(case["latitude"], case["longitude"], str(tmp_path), str(root))
    assert summary["HYBAS_ID"] == case["HYBAS_ID"]
    assert summary["has_upstream_inflow"] == bool(case["upstream_basin_ids"])
    model = tmp_path.joinpath("Model")
    for relative in (
        Path("runs", "model.tcf"), Path("model", "model.tgc"), Path("model", "model.tbc"),
        Path("model", "model.tmf"), Path("bc", "rainfall.csv"),
    ):
        assert model.joinpath(relative).is_file()
    with model.joinpath("bc", "rainfall.csv").open(newline="") as file:
        rainfall = list(csv.DictReader(file))
    assert sum(float(row["rainfall"]) for row in rainfall) == pytest.approx(summary["design_rainfall_mm"] * 0.75)
    for boundary in ["2D_Edge_BC.shp"] + (["2D_BC_Inflow.shp"] if case["upstream_basin_ids"] else []):
        source = open_vector(str(model.joinpath("model", "shp", boundary)))
        layer = source.GetLayer()
        assert [field.name for field in layer.schema] == ["Type", "Flags", "Name", "f", "d", "td", "a", "b"]
        assert all(field.GetType() == ogr.OFTReal for field in layer.schema[3:])
        assert layer.GetSpatialRef().IsProjected()
        assert layer.GetFeatureCount() > 0
        features = list(layer)
        assert {feature.GetField("Type") for feature in features} == ({"QT"} if "Inflow" in boundary else {"HQ"})
        if "Inflow" not in boundary:
            assert all(feature.GetField(7) > 0 for feature in features)
        layer = None
        source = None
    tbc = model.joinpath("model", "model.tbc").read_text()
    if case["upstream_basin_ids"]:
        assert 290 < summary["upstream_area_km2"] < 310
        assert 20_000 < summary["upstream_path_length_m"] < 100_000
        expected_volume = summary["upstream_area_km2"] * 1000 * summary["design_rainfall_mm"] * 0.75
        assert summary["upstream_runoff_volume_m3"] == pytest.approx(expected_volume)
        with model.joinpath("bc", "bc.csv").open(newline="") as file:
            hydrograph = list(csv.DictReader(file))
        times = np.array([float(row["Time"]) for row in hydrograph])
        discharge = np.array([float(row["Flow"]) for row in hydrograph])
        assert np.all(np.diff(times) > 0)
        assert discharge[0] == discharge[-1] == 0
        assert discharge.max() > 0
        volume = np.sum((discharge[:-1] + discharge[1:]) / 2 * np.diff(times) * 3600)
        assert volume == pytest.approx(expected_volume)
        assert float(rainfall[-1]["Time"]) == times[-1]
        assert "2D_BC_Inflow.shp" in tbc
        # Regeneration must not fail on existing clip/boundary outputs.
        repeated = run_model(case["latitude"], case["longitude"], str(tmp_path), str(root))
        assert repeated["upstream_runoff_volume_m3"] == pytest.approx(expected_volume)
    else:
        assert summary["upstream_area_km2"] == summary["upstream_path_length_m"] == 0
        assert "Inflow" not in tbc
        edge, _ = read_geometry(str(model.joinpath("model", "shp", "2D_Edge_BC.shp")))
        assert edge.GetGeometryName() == "LINESTRING"
        assert edge.IsRing()


@pytest.mark.parametrize("name", ["headwater", "single_inflow"])
def test_approved_demo_model_fits_cap_without_cropping_or_losing_full_storm(name, tmp_path):
    root = Path(__file__).resolve().parents[1].joinpath("test_data", "generated", name)
    if not root.joinpath("case.json").is_file():
        pytest.skip("Extract approved local data with tests/build_fixtures.py first")
    case = json.loads(root.joinpath("case.json").read_text())
    summary = run_model(
        case["latitude"], case["longitude"], str(tmp_path), str(root),
        max_cells=20000, demo_model=True,
    )
    model = tmp_path.joinpath("Model")
    tcf = model.joinpath("runs", "model.tcf").read_text()
    controls = dict(
        line.split("==", 1) for line in model.joinpath("model", "model.tgc").read_text().splitlines()
    )
    controls = {key.strip(): value.strip() for key, value in controls.items()}
    width, height = map(float, controls["Grid Size (X,Y)"].split(","))
    size = float(controls["Cell Size"])
    assert width / size * height / size == summary["grid_cell_count"]
    assert summary["grid_cell_count"] <= 20000
    assert summary["simulation_end_time_hrs"] <= 1 / 6
    assert "Demo Model == ON" in tcf
    catchment, _ = read_geometry(str(tmp_path.joinpath("UTM_first_catchment.shp")))
    code, _ = read_geometry(str(model.joinpath("model", "shp", "2D_BC_code.shp")))
    assert code.Equals(catchment)
    with model.joinpath("bc", "rainfall.csv").open(newline="") as file:
        rain = list(csv.DictReader(file))
    assert float(rain[-1]["Time"]) == summary["full_simulation_end_time_hrs"]
    assert sum(float(row["rainfall"]) for row in rain) == pytest.approx(summary["effective_rainfall_mm"])
    if summary["has_upstream_inflow"]:
        with model.joinpath("bc", "bc.csv").open(newline="") as file:
            hydrograph = list(csv.DictReader(file))
        assert float(hydrograph[-1]["Time"]) > summary["simulation_end_time_hrs"]
        times = np.array([float(row["Time"]) for row in hydrograph])
        discharge = np.array([float(row["Flow"]) for row in hydrograph])
        volume = np.sum((discharge[:-1] + discharge[1:]) / 2 * np.diff(times) * 3600)
        assert volume == pytest.approx(summary["upstream_runoff_volume_m3"])
