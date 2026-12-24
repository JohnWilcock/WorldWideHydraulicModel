# WorldWideHydraulicModel

Generate very basic TUFLOW hydraulic model inputs from consistently available
worldwide data. The study catchment uses direct rainfall; a connected upstream
catchment system is represented by one lumped inflow hydrograph.

These are screening models based on large assumptions, not calibrated flood
models. No additional site-specific data are required.

## Data and environment

The existing [Conda environment](WWM/environment.yml) declares Python, NumPy and
GDAL. Create it using Conda, then use `conda run -n wwm` for the commands below.
The exported environment contains old Windows-specific pins; an already
installed, compatible GDAL/NumPy Python environment can also run the scripts.
The fixes have been validated with Python 3.12, GDAL 3.10 and NumPy 1.26; the
original pinned Python 3.10/GDAL 3.4 environment has not been revalidated.

Keep the input folder layout described in [the data inventory](WWM/Hydrosheds/files.txt):

```text
data-root\
  Hydrosheds\
    Level1_all.shp (+ sidecars)
    Basins\hybas_<region>_lev12_v1c.shp (+ sidecars)
    Rivers\<region>_riv_15s.shp (+ sidecars)
    DTM\<continent>.tif
    LandCover\GLOBCOVER_L4_200901_200912_V2.3.tif
  AMAX\1dAMAX\<year>.tif
```

Use the supplied HydroSHEDS/HydroBASINS datasets and preprocessed annual maximum
rainfall grids. At least two annual rainfall grids are required. The local test
data contain all 18 supplied years, 1998-2015; the repository's example rainfall
archive alone does not contain all those years. Data coverage is checked, not
assumed: locations without the required files/coverage produce explicit errors.

Original sources:
[HydroSHEDS / HydroBASINS](https://www.hydrosheds.org/),
[TRMM daily rainfall](https://disc.gsfc.nasa.gov/datasets/TRMM_3B42_Daily_7/summary).
Retain the original licence terms and source attributions for all local datasets.
HydroBASINS citation: Lehner and Grill (2013), *Hydrological Processes*,
27(15), 2171-2186.

## Generate a model

From the repository root, for example:

```powershell
conda run -n wwm python .\WWM\main.py `
  --latitude -20.337500 --longitude -56.078125 `
  --data-root C:\Temp\WebModel\WWM `
  --output .\model_output\headwater
```

Coordinates are explicit: importing a module never generates files. You can
also call `run_model(latitude, longitude, working_dir, data_root)` from
[WWM_GetStudyArea.py](WWM/WWM_GetStudyArea.py). The old script path remains an
entry point with the same command-line arguments.

Defaults are in [WWM_config.ini](WWM/WWM_config.ini). Relative configuration
paths are resolved against that file, not the current working directory.
The defaults retain AEP 0.01, a 24-hour storm and runoff fraction 0.75.
Hydrology uses a common 0.1-hour interval and adds 12 dry hours for drainage.
The preferred hydraulic cell size is 30 m and the hydraulic timestep is 8 seconds.
The wet/dry depth is set to 0.0002 m following TUFLOW Classic's direct-rainfall
guidance (warning 2317) for controlling initial-wetting mass errors.

The output includes `Model\model`, `Model\bc`, `Model\runs\model.tcf`,
`Model\model.bat`, and a `generation_summary.json` containing the actual
upstream area, connected path length, rainfall and runoff volume.
It also records the chosen cell size, grid dimensions/count, effective cell cap,
demo flag, actual run duration and full-storm run duration.

Generating inputs does **not** launch or license TUFLOW. To use a different
installed solver, supply `--tuflow-exe C:\path\to\TUFLOW_iDP_w64.exe`.
The generated batch file checks the executable and launches from the run folder.
Inspect solver warnings, mass balance and terrain/channel representation before
using any hydraulic results.

### Cell cap and licence-free demo mode

The supplied configuration enables:

```ini
cell_size_m = 30
max_cells = 20000
demo_model = true
```

The cell cap counts the **entire rectangular grid**, including inactive cells.
The preferred cell size is kept if it fits. Otherwise, the generator finds a
coarser cell size in 10 m increments, checking the rounded row/column product.
The catchment is never cropped, and terrain/land-cover source resolution is not
changed. For the approved cases this selects 100 m / 19,344 cells for the
headwater and retains 30 m / 5,700 cells for the single-inflow model.

`demo_model = true` writes `Demo Model == ON` to the TCF and enforces a maximum
of 20,000 cells even if `max_cells` is larger or disabled. The
[official free-demo guide](https://wiki.tuflow.com/New_User_Guide_Free_Demo_Version)
also limits simulation time to **10 minutes** (its currently documented cell
limits are higher; 20,000 is the requested conservative cap). Demo generation
therefore limits the TCF end time to 10 minutes, logs a warning, and retains the
complete rainfall/inflow files and their dry tails. This is a short test run,
**not a simulation of the full 24-hour storm**. Restrictions vary by executable
version; the generator does not bypass or alter TUFLOW licensing.

For a full-storm run with an appropriate licence, set `demo_model = false`.
The cell cap still applies independently; set `max_cells = 0` to disable it.
Python API defaults preserve the uncapped, non-demo behaviour; pass
`cell_size_m=30, max_cells=20000, demo_model=True` to opt in directly.

Both approved demos were run using the locally supplied TUFLOW 2023-03-AB
Classic executable. Both finished with no reported errors or warnings, and the
solver's reported row/column counts matched the generation summaries.
Final cumulative mass errors were 1.01% (headwater) and 7.89% (single inflow).
These short, initially dry runs verify setup and licence-free execution only;
they are not hydraulically validated results. The small model's mass error in
particular requires investigation before using quantitative results.

## Approved compact regression cases

| Case | Latitude | Longitude | Model basin ID | Nominal model area | Upstream basins |
|---|---:|---:|---:|---:|---|
| Headwater, Brazil | -20.337500 | -56.078125 | 6120711790 | 99.8 km2 | None |
| Single inflow, Brazil | -10.430217 | -61.623518 | 6120493280 | 2.4 km2 | 6121156050, 299.4 km2 |

Both have complete supplied terrain, land-cover and 18-year rainfall coverage.
Local terrain ranges are 136-278 m and 151-228 m respectively. The second model
has one river entry and one exit, and its sole upstream basin is a headwater.
Published basin areas are rounded; model hydrology uses projected polygon areas.

Build small, pixel-aligned fixtures from your **existing local files**:

```powershell
conda run -n wwm python .\tests\build_fixtures.py --source-data C:\Temp\WebModel\WWM
conda run -n wwm python -m pip install -r .\requirements-dev.txt
conda run -n wwm python -m pytest .\tests -q
```

The extractor writes to `test_data\generated`, which is excluded from Git.
It copies only the three required basin records, intersecting river features,
local continent lookup, native-grid DTM/land-cover windows and local windows of
every supplied rainfall year. Sources are opened read-only. The extracted data
can be used as `--data-root .\test_data\generated\headwater` or
`--data-root .\test_data\generated\single_inflow`.

The small synthetic tests always run. The two real-data tests explicitly skip
when their fixtures have not been extracted. With fixtures present, the tests
generate both models and regenerate the inflow model, checking basin selection,
metric upstream area/length, rainfall totals, runoff volume, complete inflow
times, boundary schemas, projection and output references.

For an existing OSGeo4W installation instead of Conda, use its configured
Python launcher for the same commands, for example:

```powershell
& C:\OSGeo4W\bin\python-qgis-ltr.bat -m pytest .\tests -q
```

Install pytest in the chosen environment or an isolated target directory; do not
modify another user's/shared GIS environment as an incidental test setup step.

## Correctness changes and assumptions

- Rainfall zonal maxima now use the actual feature, conventional X/Y order,
  raster-aligned masks, and explicit NoData/coverage checks. All touched coarse
  rainfall cells are considered. Spatial maxima are retained as a deliberately
  conservative approximation, not an areal rainfall estimate.
- The normalized 24-hour cumulative storm shape is stretched/compressed to the
  requested duration. Interval fractions conserve the total depth; this does
  **not** turn the supplied one-day AMAX grids into duration-specific statistics.
- Upstream inflows use the unbuffered upstream polygon area and a connected
  river length in metres. River endpoints are matched within 5 m; path choice
  uses connected length, not unique `UP_CELLS` values. Cycles, missing paths,
  ambiguous sites and multiple external river inlets are reported explicitly.
  Multiple-inlet boundaries/routing remain future work rather than silently
  placing several branches at one entry.
- Elevations retain their native floating-point/signed values and point CRSs
  are transformed before sampling. Nonpositive overall upstream slope is an
  explicit error requiring investigation, not an invented fallback slope.
- The SCS-shaped unit hydrograph has a zero start/end and exactly one millimetre
  of runoff volume over its stated area. Its response is applied to individual
  excess-rainfall intervals, rather than counting the entire storm duration
  again before convolution. Interval-end depths are aligned with pulse starts,
  without adding an extra timestep of lag. This intentionally corrects peak
  timing/volume.
- TUFLOW rainfall values remain **mm over the preceding interval**, not mm/hour.
  See the [TUFLOW rainfall boundary documentation](https://docs.tuflow.com/classic-hpc/manual/2025.0/Boundaries-InitialConditions-1.html).
  Full inflow timestamps and a zero-input drainage tail are written explicitly.
- Buffer polygons and boundary lines have their real geometry types. Boundary
  attributes are explicitly typed/ordered, with no positional field deletion.
  The order is `Type,Flags,Name,f,d,td,a,b`, with the automatic HQ slope in the
  eighth field, `b`, as specified in the
  [TUFLOW boundary attribute table](https://docs.tuflow.com/classic-hpc/manual/2025.0/Boundaries-InitialConditions-1.html#tab:tab-ConditionsAttribute).
  Headwater models retain the whole inset HQ perimeter; inflow gaps are only
  removed when an upstream inflow exists. The original 0.001 HQ slope and
  GlobCover roughness values are retained as crude assumptions.
- Raster reprojection transforms native pixel vectors at the study area to
  determine a local square-pixel resolution, rather than estimating resolution
  across a whole global raster or using a constant degrees-to-metres multiplier.
  Nearest-neighbour sampling preserves land-cover classes; valid zero elevations
  are not converted to NoData.
  Rasters are clipped around the hydraulic domain, not the much larger rainfall
  search buffer.
- Native terrain is approximately 90 m and basin/river topology approximately
  15 arc-seconds. A 30 m computational grid does not add source detail.
  Forest canopy effects, missing bathymetry and the applicability of Kirpich/SCS
  at these basin scales remain material limitations.

**Channel routing has not been added.** The current unit hydrograph contains a
lumped response lag. A later routing implementation must separate local basin
response from reach travel/storage to avoid double-counting that lag.
