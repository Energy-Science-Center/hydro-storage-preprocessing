"""
Shared configuration loader for the hydro-storage-preprocessing pipeline.

All scripts import load_config() from here to ensure consistent
config.json loading, path resolution, and default handling.

A top-level "scenario" field (e.g., "rcp85") is automatically injected
into output paths so that multiple climate scenarios can coexist without
overwriting each other.
"""

import json
import os
from pathlib import Path


# Repo root is the parent of the scripts/ directory
REPO_ROOT = Path(__file__).parent.parent
# Set HYDRO_STORAGE_CONFIG to use another config file (e.g. one per scenario)
CONFIG_FILE = Path(os.environ.get("HYDRO_STORAGE_CONFIG", REPO_ROOT / "config.json")).resolve()

DEFAULTS = {
    # Top-level scenario identifier — injected into all output paths
    "scenario": None,

    # Step 1: Extract inflows from NetCDF
    "extract": {
        "nc_file": "data/ds_reservoir_inflows_<climate-model-chain>_<rcp>.nc",
        # {climate year in the NetCDF: Nexus-e target year}; must be set in the config
        "year_remapping": {},
        "variable_name": "inflows_direct",
        "output_dir": "reservoir_inflows_processed",
        "create_plots": True,
        "plot_frequency": "monthly"
    },

    # Step 2: Merge inflows with reservoir metadata
    "merge": {
        "res_info_file": "data/res_names.xlsx",
        "inflow_data_dir": "reservoir_inflows_processed",
        "inflow_file_template": "data_hourly_inflows_direct_{year}.xlsx",
        "output_file": "data/hydrores.csv",
        "reservoir_additions": {
            "Orlegna": "LoebbiaAGB"
        },
        # {name in climate dataset: name in res_names.xlsx}, for reservoirs that a
        # climate dataset names differently
        "reservoir_renames": {},
        "expected_timeseries_length": 8760
    },

    # Step 2b: Extract hydro generators and profiles
    "generators": {
        "output_file": "data/gens.csv",
        "profiles_output_file": "data/profiles.csv",
        "gens_sheet": "gens",
        "profiles_sheet": "profiles",
        # Optional CSV of manual corrections to hydro generator values, applied to
        # gens.csv (Step 3) and to the gens sheet of the output database (Step 4)
        "corrections_file": None
    },

    # Step 3: Inject into Nexus-e database
    "inject": {
        "hydrores_data_file": "data/hydrores.csv",
        "source_db": "data/Nexuse_DB-Input.xlsx",
        "output_db": "data/Nexuse_DB-Input_WITHHYDRO.xlsx",
        "tab_name": "hydrores"
    }
}


def load_config(config_path: Path = CONFIG_FILE) -> dict:
    """
    Load configuration from config.json, falling back to defaults.

    If a top-level "scenario" field is set (e.g., "rcp85"), it is
    automatically injected into output paths:
      - Directories get a scenario subdirectory (e.g., reservoir_inflows_processed/rcp85/)
      - Files get a scenario suffix (e.g., res_names_with_timeseries_wide_rcp85.xlsx)

    All relative paths are resolved relative to the repo root.

    Parameters
    ----------
    config_path : Path
        Path to config.json

    Returns
    -------
    dict
        Configuration dictionary with resolved paths
    """

    config = _deep_copy_defaults()

    if config_path.exists():
        print(f"✓ Loading configuration from: {config_path}")
        with open(config_path, 'r') as f:
            user_config = json.load(f)

        # Top-level fields
        if "scenario" in user_config:
            config["scenario"] = user_config["scenario"]

        # Deep-merge: update each section individually to preserve defaults
        for section in ["extract", "merge", "inject", "generators"]:
            if section in user_config:
                config[section].update(user_config[section])
    else:
        print(f"⚠ No config.json found at {config_path}, using defaults")

    # Post-processing
    _convert_year_remapping(config)
    _derive_inflow_file_template(config)
    _inject_scenario(config)
    _resolve_paths(config, config_path.parent)

    scenario = config["scenario"]
    if scenario:
        print(f"✓ Scenario: '{scenario}' — output paths are scenario-specific")
    else:
        print("  No scenario set — output paths are generic")

    return config


def _deep_copy_defaults() -> dict:
    """Create a deep copy of DEFAULTS to avoid mutation."""
    import copy
    return copy.deepcopy(DEFAULTS)


def _convert_year_remapping(config: dict) -> None:
    """Convert year_remapping keys from strings to integers (JSON limitation)."""
    yr = config["extract"].get("year_remapping", {})
    if not yr:
        raise ValueError("extract.year_remapping is empty: set {climate year: target year} in the config file.")
    try:
        config["extract"]["year_remapping"] = {int(k): int(v) for k, v in yr.items()}
    except ValueError:
        raise ValueError(f"extract.year_remapping must map climate years to target years, got {yr}") from None


def _derive_inflow_file_template(config: dict) -> None:
    """
    Derive merge.inflow_file_template from extract.variable_name.

    Mirrors the filename logic in ncfile_hydroinflows_with_yearremapping.py:
        safe_var_name = variable_name.replace('/', '_per_')
        filename = f"data_hourly_{safe_var_name}_{year}.xlsx"

    This ensures Step 2 always looks for the files that Step 1 actually produced,
    without requiring manual synchronisation of these two config fields.

    Only overrides the template if variable_name is set; if variable_name is None
    (interactive mode), the template is left unchanged.
    """
    variable_name = config["extract"].get("variable_name")
    if variable_name is None:
        return
    safe_var_name = variable_name.replace('/', '_per_')
    config["merge"]["inflow_file_template"] = f"data_hourly_{safe_var_name}_{{year}}.xlsx"


def _inject_scenario(config: dict) -> None:
    """
    Inject scenario identifier into output paths.

    All output paths are placed inside a scenario-named subfolder,
    keeping filenames simple and fixed:

        data/hydrores.csv   -> data/rcp26/hydrores.csv
        data/gens.csv       -> data/rcp26/gens.csv
        data/profiles.csv   -> data/rcp26/profiles.csv
        reservoir_inflows_processed -> reservoir_inflows_processed/rcp26/

    Only output paths are modified. Input paths (nc_file, res_info_file,
    source_db) are left untouched.
    """
    scenario = config.get("scenario")
    if not scenario:
        return

    # --- All output directories: append scenario as subdirectory ---
    for section, key in [("extract", "output_dir"), ("merge", "inflow_data_dir")]:
        p = Path(config[section][key])
        config[section][key] = str(p / scenario)

    # --- All output files: place inside scenario subdirectory ---
    file_keys = [
        ("merge", "output_file"),
        ("inject", "hydrores_data_file"),
        ("inject", "output_db"),
        ("generators", "output_file"),
        ("generators", "profiles_output_file"),
    ]
    for section, key in file_keys:
        p = Path(config[section][key])
        config[section][key] = str(p.parent / scenario / p.name)

    # generators.source_db always mirrors the Step 3 output (inject.output_db)
    config["generators"]["source_db"] = config["inject"]["source_db"]

def _resolve_paths(config: dict, repo_root: Path) -> None:
    """Resolve all relative paths relative to repo root."""

    # Extract paths
    for key in ["nc_file", "output_dir"]:
        p = Path(config["extract"][key])
        if not p.is_absolute():
            config["extract"][key] = str(repo_root / p)

    # Merge paths
    for key in ["res_info_file", "inflow_data_dir", "output_file"]:
        p = Path(config["merge"][key])
        if not p.is_absolute():
            config["merge"][key] = str(repo_root / p)

    # Inject paths
    for key in ["hydrores_data_file", "source_db", "output_db"]:
        p = Path(config["inject"][key])
        if not p.is_absolute():
            config["inject"][key] = str(repo_root / p)

    # Generators paths (source_db is derived from inject.output_db, still needs resolving)
    for key in ["source_db", "output_file", "profiles_output_file", "corrections_file"]:
        if not config["generators"].get(key):
            continue
        p = Path(config["generators"][key])
        if not p.is_absolute():
            config["generators"][key] = str(repo_root / p)
