"""Write complete TUFLOW input files with explicit rainfall and inflow timelines."""

import csv
import logging
import math
import os
from pathlib import Path

import numpy as np


GLOBCOVER_ROUGHNESS = {
    1: 0.05, 11: 0.03, 14: 0.06, 20: 0.06, 30: 0.05, 40: 0.06,
    50: 0.1, 60: 0.08, 70: 0.1, 90: 0.08, 100: 0.08, 110: 0.1,
    120: 0.05, 130: 0.06, 140: 0.045, 150: 0.04, 160: 0.06,
    170: 0.03, 180: 0.05, 190: 0.50, 200: 0.03, 210: 0.03,
    220: 0.03, 230: 0.04,
}


def _validate_series(times, values, label: str) -> tuple[np.ndarray, np.ndarray]:
    times, values = np.asarray(times, dtype=float), np.asarray(values, dtype=float)
    if times.ndim != 1 or values.ndim != 1 or len(times) != len(values) or len(times) < 2:
        raise ValueError(f"{label} needs equal one-dimensional time/value arrays with at least two samples")
    if not np.all(np.isfinite(times)) or not np.all(np.isfinite(values)) or np.any(values < 0):
        raise ValueError(f"{label} must contain finite times and nonnegative values")
    if times[0] != 0 or np.any(np.diff(times) <= 0):
        raise ValueError(f"{label} times must start at zero and increase strictly")
    return times, values


def _write_csv(path: Path, header: list, rows) -> None:
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(header)
        writer.writerows(rows)


def _grid_dimensions(bbox, cell_size_m: float, max_cells: int | None) -> tuple[float, int, int]:
    """Cover the full padded extent, coarsening in 10 m steps when capped."""
    cell_size_m = float(cell_size_m)
    if not math.isfinite(cell_size_m) or cell_size_m <= 0:
        raise ValueError("Cell size must be finite and positive")
    if max_cells is not None and (type(max_cells) is not int or max_cells < 1):
        raise ValueError("Maximum cell count must be a positive integer or None")
    min_x, max_x, min_y, max_y = map(float, bbox)
    width, height = max_x - min_x, max_y - min_y
    if not all(math.isfinite(value) for value in (min_x, max_x, min_y, max_y, width, height)) or min(width, height) <= 0:
        raise ValueError("Grid bounds must be finite with positive width and height")
    width, height = width + 10, height + 10

    def dimensions(size: float) -> tuple[int, int]:
        return math.ceil(width / size), math.ceil(height / size)

    columns, rows = dimensions(cell_size_m)
    if max_cells is not None and columns * rows > max_cells:
        lower = math.ceil(cell_size_m / 10)
        upper = max(lower, math.ceil(max(width, height) / 10))
        while lower < upper:
            middle = (lower + upper) // 2
            x_count, y_count = dimensions(middle * 10)
            if x_count * y_count <= max_cells:
                upper = middle
            else:
                lower = middle + 1
        selected = float(lower * 10)
        logging.info("Coarsening hydraulic cells from %g m to %g m to meet the %s-cell cap", cell_size_m, selected, max_cells)
        cell_size_m = selected
        columns, rows = dimensions(cell_size_m)
    return cell_size_m, columns, rows


def writeControlFiles(
    d_is_us_catchment_boolean, wDir, UH_timestep_series, UH_total_fraction_series,
    Total_rain, bbox, rasterNames, inflow_BC_fn=None, discharge_hydrograph=None,
    *, inflow_timestep_series=None, recession_hrs=12, tuflow_executable=None,
    cell_size_m: float = 30, max_cells: int | None = None, demo_model: bool = False,
) -> dict:
    """Write interval rainfall depths (mm), discharge (m3/s), and control files.

    :param inflow_timestep_series: Complete inflow times in hours, including its tail.
    :param recession_hrs: Additional dry drainage time after all input series finish.
    :param max_cells: Cap on all rectangular grid cells, including inactive cells.
    :param demo_model: Enable TUFLOW demo mode, a 20,000-cell cap and 10-minute run.
    """
    if not isinstance(demo_model, bool):
        raise ValueError("Demo model must be a boolean")
    # Validate a supplied cap before applying the stricter demo-mode maximum.
    cell_size, columns, rows = _grid_dimensions(bbox, cell_size_m, max_cells)
    if demo_model:
        max_cells = min(max_cells, 20000) if max_cells is not None else 20000
        cell_size, columns, rows = _grid_dimensions(bbox, cell_size, max_cells)
    total = float(Total_rain)
    recession = float(recession_hrs)
    if not math.isfinite(total) or total < 0 or not math.isfinite(recession) or recession < 0:
        raise ValueError("Rainfall and recession duration must be finite and nonnegative")
    rain_times, rain = _validate_series(
        UH_timestep_series, np.asarray(UH_total_fraction_series) * total, "Rainfall"
    )
    if rain[0] != 0:
        raise ValueError("Rainfall at time zero must be zero; depths apply to preceding intervals")
    flow_times = flow = None
    has_inflow = bool(d_is_us_catchment_boolean)
    if has_inflow:
        if not inflow_BC_fn or discharge_hydrograph is None:
            raise ValueError("Upstream models need an inflow boundary and discharge series")
        if inflow_timestep_series is None:
            intervals = np.diff(rain_times)
            if not np.allclose(intervals, intervals[0]):
                raise ValueError("Nonuniform rainfall times require explicit inflow timestamps")
            inflow_timestep_series = np.arange(len(discharge_hydrograph)) * intervals[0]
        flow_times, flow = _validate_series(inflow_timestep_series, discharge_hydrograph, "Inflow")
        if flow[0] != 0 or flow[-1] != 0:
            raise ValueError("Direct-runoff hydrographs must include their zero start and full zero-ending tail")
    end_time = max(float(rain_times[-1]), float(flow_times[-1]) if has_inflow else 0) + recession
    simulation_end_time = min(end_time, 1 / 6) if demo_model else end_time
    if simulation_end_time < end_time:
        logging.warning("Demo mode runs only the first 10 minutes; full storm boundary files are retained")
    bc = Path(wDir).joinpath("Model", "bc")
    runs = Path(wDir).joinpath("Model", "runs")
    model = Path(wDir).joinpath("Model", "model")
    for directory in (bc, runs, model):
        directory.mkdir(parents=True, exist_ok=True)
    database = [["rainfall", "rainfall.csv", "Time", "rainfall"]]
    if has_inflow:
        database.append(["Qin", "bc.csv", "Time", "Flow"])
    _write_csv(
        bc.joinpath("bc_dbase.csv"),
        ["Name", "Source", "Column1_or_Time", "Column2_or_Value_or_ID", "TimeAdd", "ValueMult", "ValueAdd", "IMultF", "IAddF", "ITimeAddF"],
        database,
    )
    rain_rows = list(zip(rain_times, rain))
    if end_time > rain_times[-1]:
        rain_rows.append((end_time, 0))
    _write_csv(bc.joinpath("rainfall.csv"), ["Time", "rainfall"], rain_rows)
    if has_inflow:
        flow_rows = list(zip(flow_times, flow))
        if end_time > flow_times[-1]:
            flow_rows.append((end_time, 0))
        _write_csv(bc.joinpath("bc.csv"), ["Time", "Flow"], flow_rows)
    tcf = [
        r"SHP Projection == ..\model\shp\2D_BC_code.prj",
        "GIS Projection Check == ERROR", "Start Time == 0",
        f"End Time == {simulation_end_time}", "Timestep == 8",
        "Cell Wet/Dry Depth == 0.0002",
        r"Geometry Control File == ..\model\model.tgc",
        r"BC Database == ..\bc\bc_dbase.csv",
        r"BC Control File == ..\model\model.tbc",
        r"Read Materials File == ..\model\model.tmf",
        "Map Output Data Types == d v h", "Map Output Format == XMDF ASC",
        "Store Maximums and Minimums == ON MAXIMUMS ONLY", "Start Map Output == 0",
        "Map Output Interval == 300", "ASC Map Output Interval == 0",
        "Map Cutoff Depth == 0.03", "CSV Time == Hours",
        r"Output Folder == results\2d", "Log Folder == Log",
    ]
    if demo_model:
        tcf[:0] = ["Demo Model == ON", "! 10-minute demo test only; full storm boundary files are retained."]
    runs.joinpath("model.tcf").write_text("\n".join(tcf) + "\n", encoding="utf-8")
    min_x, max_x, min_y, max_y = bbox
    width, height = columns * cell_size, rows * cell_size
    tgc = [
        f"Origin == {min_x}, {min_y}", f"Grid Size (X,Y) == {width}, {height}",
        f"Cell Size == {cell_size}", "Set Code == 0",
        r"Read GIS Code == shp\2D_BC_code.shp", "Set Zpt == 0",
        f"Read Grid Zpts == {os.path.relpath(rasterNames[0], model)}", "Set Mat == 1",
        f"Read GRID Mat == {os.path.relpath(rasterNames[1], model)}",
    ]
    model.joinpath("model.tgc").write_text("\n".join(tgc) + "\n", encoding="utf-8")
    tbc = [r"Read GIS BC == shp\2D_Edge_BC.shp", "Global Rainfall BC == rainfall"]
    if has_inflow:
        tbc.append("Read GIS BC == shp\\" + Path(inflow_BC_fn).name)
    model.joinpath("model.tbc").write_text("\n".join(tbc) + "\n", encoding="utf-8")
    model.joinpath("model.tmf").write_text(
        "".join(f"{material},{roughness}\n" for material, roughness in GLOBCOVER_ROUGHNESS.items()),
        encoding="utf-8",
    )
    executable = str(tuflow_executable or Path(__file__).parent.joinpath("Scripts", "Tuflow", "TUFLOW_iDP_w64.exe"))
    batch = (
        "@echo off\nsetlocal\n"
        f'if not exist "{executable}" (\n'
        '  echo TUFLOW executable not found. Regenerate with --tuflow-exe.\n'
        "  exit /b 1\n)\n"
        f'cd /d "{runs}"\n"{executable}" -b "model.tcf"\n'
        "exit /b %errorlevel%\n"
    )
    Path(wDir).joinpath("Model", "model.bat").write_text(batch, encoding="utf-8")
    return {
        "cell_size_m": cell_size, "grid_columns": columns, "grid_rows": rows,
        "grid_cell_count": columns * rows, "max_cells": max_cells,
        "demo_model": demo_model, "simulation_end_time_hrs": simulation_end_time,
        "full_simulation_end_time_hrs": end_time,
    }
