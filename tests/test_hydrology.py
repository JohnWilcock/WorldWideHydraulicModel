"""Regression checks for rainfall timing, runoff volume and boundary timelines."""

import csv
import importlib

import numpy as np
import pytest

import WWM_GetRain as rain
from WWM_WriteModelControlFiles import _grid_dimensions, writeControlFiles


@pytest.mark.parametrize("duration,interval", [(6, 0.1), (24, 1), (48, 0.17)])
def test_rainfall_profile_preserves_depth_and_scales_duration(duration, interval):
    fractions, times = rain.rainfall_profile(duration, timestep_hrs=interval)
    assert fractions[0] == 0
    assert min(fractions) >= 0
    assert sum(fractions) == pytest.approx(1, abs=1e-12)
    assert duration <= times[-1] < duration + interval + 1e-12
    if duration == 24:
        assert sum(fractions[:2]) == pytest.approx(0.01745)
        assert sum(fractions[:11]) == pytest.approx(0.515)


def test_unit_hydrograph_starts_at_zero_and_has_one_mm_volume():
    hydrograph = rain.unitHydrograph(5, 120, 25, timestep_hrs=0.2)
    assert hydrograph[0] == hydrograph[-1] == 0
    assert np.argmax(hydrograph) * 0.2 == pytest.approx(5)
    assert hydrograph.sum() * 0.2 * 3600 == pytest.approx(120_000)


def test_convolved_runoff_preserves_rainfall_volume():
    _, hydrograph = rain.getFlowFromDescriptors(
        160, 300, 30_000, 299.4, 0.75, 24, 100, timestep_hrs=0.1
    )
    assert hydrograph[0] == hydrograph[-1] == 0
    assert np.all(hydrograph >= 0)
    assert hydrograph.sum() * 360 == pytest.approx(299.4 * 1000 * 100 * 0.75)


def test_single_rainfall_pulse_is_not_delayed_by_an_extra_interval():
    unit = rain.unitHydrograph(1, 1, 5, timestep_hrs=0.5)
    flow = rain.getInflow(0.5, 1, 1, unit, 1, timestep_hrs=0.5)
    assert np.argmax(flow) * 0.5 == pytest.approx(1)
    assert flow[0] == flow[-1] == 0
    assert flow.sum() * 0.5 * 3600 == pytest.approx(1000)


@pytest.mark.parametrize("slope", [0, -0.01, float("nan")])
def test_invalid_slope_is_reported(slope):
    with pytest.raises(ValueError, match="slope"):
        rain.desc_TimeOfConcentration(1000, slope)


def test_design_rainfall_does_not_mutate_input_and_rejects_bad_aep():
    values = [30, 10, 20]
    assert rain.calculateTotalRainfall(0.01, values) > 0
    assert values == [30, 10, 20]
    with pytest.raises(ValueError, match="AEP"):
        rain.calculateTotalRainfall(1, values)
    with pytest.raises(ValueError, match="At least two"):
        rain.calculateTotalRainfall(0.01, [10])


def test_writer_uses_explicit_inflow_times_and_dry_tail(tmp_path):
    writeControlFiles(
        True, str(tmp_path), [0, 1, 2], [0, 0.4, 0.6], 100,
        (0, 100, 0, 100), ["terrain.asc", "landcover.asc"],
        "2D_BC_Inflow.shp", [0, 2, 1, 0],
        inflow_timestep_series=[0, 0.5, 1.5, 2.4], recession_hrs=2,
    )
    bc = tmp_path.joinpath("Model", "bc")
    with bc.joinpath("bc.csv").open(newline="") as file:
        values = list(csv.DictReader(file))
    assert [float(row["Time"]) for row in values] == [0, 0.5, 1.5, 2.4, 4.4]
    assert float(values[-1]["Flow"]) == 0
    with bc.joinpath("rainfall.csv").open(newline="") as file:
        rainfall = list(csv.DictReader(file))
    assert sum(float(row["rainfall"]) for row in rainfall) == pytest.approx(100)
    assert float(rainfall[-1]["Time"]) == 4.4
    control = tmp_path.joinpath("Model", "runs", "model.tcf").read_text()
    assert "End Time == 4.4" in control
    assert control.index("BC Database") < control.index("BC Control File")


def test_nonuniform_rainfall_cannot_silently_define_inflow_timestamps(tmp_path):
    with pytest.raises(ValueError, match="explicit inflow"):
        writeControlFiles(
            True, str(tmp_path), [0, 1, 1.5], [0, 0.5, 0.5], 100,
            (0, 100, 0, 100), ["dtm.asc", "land.asc"], "inflow.shp", [0, 2, 0],
        )


@pytest.mark.parametrize("bounds,cap", [
    ((0, 15590, 0, 12380), 20000),
    ((0, 2240, 0, 2270), 20000),
    ((0, 999990, 0, 1), 2),
])
def test_cell_cap_covers_rounded_extent_including_very_thin_domains(bounds, cap):
    size, columns, rows = _grid_dimensions(bounds, 30, cap)
    assert columns * rows <= cap
    assert columns * size >= bounds[1] - bounds[0] + 10
    assert rows * size >= bounds[3] - bounds[2] + 10
    assert size >= 30
    if bounds[1] == 2240:
        assert size == 30
    elif bounds[1] == 15590:
        assert size == 100
        assert columns * rows == 19344


@pytest.mark.parametrize("cell_size,cap", [(0, 20000), (float("nan"), 20000), (30, -1), (30, 2.5)])
def test_invalid_cell_settings_are_reported(cell_size, cap):
    with pytest.raises(ValueError, match="Cell size|cell count"):
        _grid_dimensions((0, 100, 0, 100), cell_size, cap)


def test_disabling_cell_cap_keeps_preferred_resolution_for_large_grids():
    size, columns, rows = _grid_dimensions((0, 15590, 0, 12380), 30, None)
    assert size == 30
    assert columns * rows == 214760


@pytest.mark.parametrize("demo", [False, True])
def test_demo_flag_and_duration_are_conditional_without_truncating_boundary_files(tmp_path, demo):
    summary = writeControlFiles(
        False, str(tmp_path), [0, 12, 24], [0, 0.4, 0.6], 100,
        (0, 15590, 0, 12380), ["terrain.asc", "landcover.asc"],
        max_cells=100000 if demo else 20000, demo_model=demo,
    )
    tcf = tmp_path.joinpath("Model", "runs", "model.tcf").read_text()
    assert ("Demo Model == ON" in tcf) == demo
    assert "Cell Wet/Dry Depth == 0.0002" in tcf
    assert summary["max_cells"] == 20000
    assert summary["grid_cell_count"] == 19344
    assert summary["simulation_end_time_hrs"] == pytest.approx(1 / 6 if demo else 36)
    assert summary["full_simulation_end_time_hrs"] == 36
    with tmp_path.joinpath("Model", "bc", "rainfall.csv").open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert float(rows[-1]["Time"]) == 36
    assert sum(float(row["rainfall"]) for row in rows) == pytest.approx(100)


def test_importing_workflow_does_not_generate_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    import WWM_GetStudyArea
    importlib.reload(WWM_GetStudyArea)
    assert list(tmp_path.iterdir()) == []
