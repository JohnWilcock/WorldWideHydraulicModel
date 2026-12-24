"""Command-line entry point for basic worldwide hydraulic model generation."""

import argparse
import logging
from pathlib import Path

from WWM_GetStudyArea import load_config, run_model


def main(argv: list[str] | None = None) -> int:
    """Load defaults and generate model inputs for the selected coordinate."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(Path(__file__).with_name("WWM_config.ini")))
    parser.add_argument("--latitude", type=float)
    parser.add_argument("--longitude", type=float)
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--tuflow-exe", type=Path)
    args = parser.parse_args(argv)
    config_path = Path(args.config).resolve()
    defaults = load_config(str(config_path))["hydrosheds"]

    def relative_path(value: str) -> Path:
        path = Path(value)
        return path if path.is_absolute() else config_path.parent.joinpath(path)

    latitude = args.latitude if args.latitude is not None else defaults.getfloat("latitude")
    longitude = args.longitude if args.longitude is not None else defaults.getfloat("longitude")
    if latitude is None or longitude is None:
        parser.error("Provide --latitude and --longitude, or configure both coordinates")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    run_model(
        latitude, longitude, str(args.output or relative_path(defaults.get("wDir", "model_output"))),
        str(args.data_root or relative_path(defaults.get("data_root", "."))),
        defaults.getfloat("AEP", 0.01), defaults.getfloat("storm_duration_hrs", 24),
        defaults.getfloat("runoff_fraction", 0.75), defaults.getfloat("hydrology_timestep_hrs", 0.1),
        defaults.getfloat("recession_hrs", 12),
        str(args.tuflow_exe) if args.tuflow_exe is not None else None,
        cell_size_m=defaults.getfloat("cell_size_m", 30),
        max_cells=defaults.getint("max_cells", 0) or None,
        demo_model=defaults.getboolean("demo_model", False),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
