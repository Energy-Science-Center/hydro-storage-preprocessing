# Swiss Hydropower Storage Inflow Data Preprocessing

A Python toolkit for extracting, merging, and integrating reservoir inflow time series from climate-driven NetCDF datasets into the [Nexus-e](https://nexus-e.org/) energy systems modeling framework.

## Overview

This repository provides a four-step pipeline to:

1. **Extract** hourly reservoir inflow data from NetCDF files, remap years to scenario targets, handle leap years, and convert units
2. **Merge** the extracted per-year inflow files with reservoir metadata into a single wide-format CSV file, with support for reservoir inflow additions and comprehensive validation
3. **Extract generators and profiles** — extract Swiss hydro generator parameters and their associated dispatch profiles from the Nexus-e database into CSV files
4. **Inject** the merged reservoir data as a `hydrores` tab into a Nexus-e database Excel file

## Context

Swiss hydropower storage plants (reservoirs) require inflow profiles as input to energy system optimization models. These inflow profiles are derived from hydrological simulations driven by climate model outputs (e.g., regional climate models under RCP scenarios). This pipeline bridges the gap between raw hydrological model output (NetCDF) and the tabular format required by Nexus-e.

For the companion run-of-river preprocessing pipeline, see [hydro-ror-preprocessing](https://github.com/Energy-Science-Center/hydro-ror-preprocessing).

## Installation

### Dependencies

```bash
pip install pandas numpy xarray openpyxl netCDF4 matplotlib
```

### Setup

1. Clone this repository:
   ```bash
   git clone https://github.com/Energy-Science-Center/hydro-storage-preprocessing.git
   cd hydro-storage-preprocessing
   ```

2. Install dependencies:
   ```bash
   pip install pandas numpy xarray openpyxl netCDF4 matplotlib
   ```

3. Create your configuration file:
   ```bash
   cp config_example.json config.json
   ```
   Then edit `config.json` for your setup (see [Configuration](#configuration) below).

4. Place your input data in the `data/` folder.

### Repository Structure

```
hydro-storage-preprocessing/
├── README.md
├── .gitignore
├── config_example.json                 # Template — copy to config.json
├── config.json                         # Your configuration (git-ignored)
├── config_<scenario>.json              # Optional per-scenario configs (git-ignored)
├── scripts/
│   ├── config_utils.py                 # Shared configuration loader
│   ├── ncfile_hydroinflows_with_yearremapping.py   # Step 1: Extract
│   ├── inflowmerger.py                 # Step 2: Merge
│   ├── extract_hydro_generators.py     # Step 3: Extract generators & profiles
│   ├── add_hydrores_tab.py             # Step 4: Inject
│   ├── hydro_corrections.py            # Optional manual generator corrections (Steps 3 & 4)
│   └── scale_hydrores_to_bfe.py        # 2025 calibration only: scale inflows to BFE
├── data/
│   ├── ds_reservoir_inflows_*.nc       # Input NetCDF files (git-ignored)
│   ├── res_names.xlsx                  # Reservoir metadata
│   ├── res_names_2025.xlsx             # Reservoir metadata for the 2025 calibration
│   ├── Nexuse_DB-Input.xlsx            # Original Nexus-e database (git-ignored, read-only)
│   └── rcp26/                          # All outputs for a given scenario
│       ├── hydrores.csv                # Step 2 output: reservoir timeseries
│       ├── gens.csv                    # Step 3 output: Swiss hydro generators
│       ├── profiles.csv                # Step 3 output: generator profiles
│       └── Nexuse_DB-Input_WITHHYDRO.xlsx  # Step 4 output: database with hydrores tab
└── reservoir_inflows_processed/        # Step 1 output (git-ignored)
    ├── rcp26/
    │   ├── data_hourly_inflows_all_2020.xlsx
    │   └── plots/
    ├── rcp45/
    └── rcp85/
```

## Usage

### Running the Full Pipeline

All scripts are run from the **repo root** directory:

```bash
# Step 1: Extract inflows from NetCDF
python scripts/ncfile_hydroinflows_with_yearremapping.py

# Step 2: Merge with reservoir metadata → data/<scenario>/hydrores.csv
python scripts/inflowmerger.py

# Step 3: Extract Swiss hydro generators and profiles
#         → data/<scenario>/gens.csv
#         → data/<scenario>/profiles.csv
python scripts/extract_hydro_generators.py

# Step 4: Inject hydrores tab into Nexus-e database
python scripts/add_hydrores_tab.py
```

### Running Multiple Scenarios

The `scenario` field in `config.json` places all outputs in a scenario-named subfolder under `data/`, keeping filenames simple and fixed across scenarios. To process multiple scenarios, only two fields need to change between runs:

```json
// Run 1: RCP 2.6
{
    "scenario": "rcp26",
    "extract": {
        "nc_file": "data/ds_reservoir_inflows_..._rcp26.nc",
        ...
    }
}

// Run 2: RCP 8.5
{
    "scenario": "rcp85",
    "extract": {
        "nc_file": "data/ds_reservoir_inflows_..._rcp85.nc",
        ...
    }
}
```

The scenario is automatically injected into all output paths as a subfolder:

| Output | Without scenario | With `"scenario": "rcp26"` |
|--------|-----------------|---------------------------|
| Step 1 output dir | `reservoir_inflows_processed/` | `reservoir_inflows_processed/rcp26/` |
| Step 2 output | `data/hydrores.csv` | `data/rcp26/hydrores.csv` |
| Step 3 generators | `data/gens.csv` | `data/rcp26/gens.csv` |
| Step 3 profiles | `data/profiles.csv` | `data/rcp26/profiles.csv` |
| Step 4 output | `data/Nexuse_DB-Input_WITHHYDRO.xlsx` | `data/rcp26/Nexuse_DB-Input_WITHHYDRO.xlsx` |

Input paths (`nc_file`, `res_names.xlsx`, `source_db`) are never modified. If `scenario` is set to `null` or omitted, paths behave as written in the config.

### Detailed Cascade vs Aggregated Hydro

Nexus-e can represent Swiss hydropower in two ways. The `gens` sheet marks each unit with `HydroDetailCH` (used in the detailed cascade representation) and `HydroAggCH` (used in the aggregated one). A unit can carry both flags.

- **Detailed cascade:** reservoirs and the plants between them are modelled as cascades. Units are linked to the reservoirs they draw from and release into (`idRes_up`, `idRes_low`), and each reservoir needs an inflow time series: the `hydrores` tab produced by this pipeline (Steps 1, 2 and 4).
- **Aggregated:** hydropower without the cascade structure.

Step 3 extracts the Swiss Dam and Pump-Open units of both representations, plus the RoR units flagged `HydroDetailCH = 1` and `HydroAggCH = 0`.

When running the detailed cascade, prepare the run-of-river profiles with [hydro-ror-preprocessing](https://github.com/Energy-Science-Center/hydro-ror-preprocessing) in its detailed cascade mode (the default). The run-of-river plants inside the cascades are then not also given standalone RoR profiles.

### Step 1: Extract Inflows

Reads the NetCDF file, extracts hourly inflow data for each source year, remaps timestamps to target scenario years, removes leap days, converts units from m³/s to m³/h, and saves per-year Excel files.

**Input:** NetCDF reservoir inflow file  
**Output:** One Excel file per target year in `reservoir_inflows_processed/<scenario>/`

### Step 2: Merge Inflows

Reads `res_names.xlsx` (reservoir metadata defining which reservoirs and years to process), loads the corresponding per-year Excel files from Step 1, performs reservoir inflow additions (e.g., adding Orlegna's inflow into LoebbiaAGB), validates data integrity, and produces a single wide-format CSV file where each row is a reservoir and the timeseries is spread across columns.

**Input:** `res_names.xlsx` + per-year inflow Excel files  
**Output:** `data/<scenario>/hydrores.csv`

Validation checks include:
- Reservoirs in metadata missing from inflow data (Check 1)
- Reservoirs in inflow data not defined in metadata (Check 2)
- Time series length verification — 8760 hours (Check 3)
- Zero-filling for missing reservoirs with warnings

### Step 3: Extract Generators and Profiles

Reads the original Nexus-e database and extracts two CSV files in a single pass:

**Generators (`gens.csv`)** — all columns for Swiss hydro units matching:
- `Country == 'CH'` and `UnitType == 'Hydro'`
- `SubType` in `['Dam', 'Pump-Open']` — always included
- `SubType == 'RoR'` with `HydroDetailCH == 1` and `HydroAggCH == 0` — individually modelled run-of-river only

**Profiles (`profiles.csv`)** — rows from the `profiles` sheet where `Profile Number` matches any `idProfile` value in the extracted generators.

**Input:** Original Nexus-e database (`source_db`)  
**Output:** `data/<scenario>/gens.csv`, `data/<scenario>/profiles.csv`

### Step 4: Inject into Database

Copies the original Nexus-e database to a new file (leaving the original untouched), then injects a `hydrores` tab with the merged reservoir data. All other existing tabs are preserved.

**Input:** `data/<scenario>/hydrores.csv` + original Nexus-e database  
**Output:** `data/<scenario>/Nexuse_DB-Input_WITHHYDRO.xlsx`

### 2025 Calibration: Scaling Inflows to BFE Statistics

`scripts/scale_hydrores_to_bfe.py` is **only used for the 2025 calibration** of the CentIv model, never for the climate scenarios (2030, 2040, 2050). The inflows come from a climate-model run, so even the climate year that best matches 2025 is not the weather actually observed in 2025. To calibrate against the observed year, the reservoir inflows of that climate year are scaled so that their monthly natural inflow energy matches the inflow energy back-calculated from the BFE statistics of 2025. `data/res_names_2025.xlsx` is the reservoir list used for this 2025 setup.

- BFE target per month: storage generation − η × pump consumption + change in reservoir energy content (monthly electricity balance [ogd35](https://www.bfe-ogd.ch/ogd35/ogd35_schweizerische_elektrizitaetsbilanz_monatswerte.csv); weekly reservoir content [ogd17](https://www.bfe-ogd.ch/ogd17/ogd17_fuellungsgrad_speicherseen.csv)); η = 0.78 by default.
- Model inflow energy: inflow volume × energy coefficient of each reservoir (P/Q of the storage turbines downstream; cascade RoR units are counted as run-of-river, as in the BFE statistics). Basins drained only by feeder pumps get the coefficient of the reservoir they pump into, minus η × the pumping energy (`feeders=net`, default; `gross` and `none` are also available).
- One factor for all reservoirs, varying smoothly in time, iterated until every month matches. Writes the scaled `hydrores.csv`, the monthly table, the daily factors and the per-reservoir energy coefficients; then run Step 4 to inject the scaled inflows.

```bash
python scripts/scale_hydrores_to_bfe.py <hydrores_in.csv> <gens.csv> <hydrores_out.csv> 2025 <bfe_ogd35.csv> <bfe_ogd17.csv> [eta=0.78] [feeders=net|gross|none]
```

## Configuration

All scripts share a single `config.json` file at the repo root (git-ignored). Copy `config_example.json` to get started. To keep one config per scenario, set the environment variable `HYDRO_STORAGE_CONFIG` to another config file, e.g. `HYDRO_STORAGE_CONFIG=config_myscenario.json python scripts/inflowmerger.py`; files named `config_*.json` other than the example are git-ignored too:

```json
{
    "scenario": "rcp26",

    "extract": {
        "nc_file": "data/ds_reservoir_inflows_<climate-model-chain>_<rcp>.nc",
        "year_remapping": {
            "<climate year for 2020>": 2020,
            "<climate year for 2030>": 2030,
            "<climate year for 2040>": 2040,
            "<climate year for 2050>": 2050
        },
        "variable_name": "inflows_all",
        "output_dir": "reservoir_inflows_processed",
        "create_plots": true,
        "plot_frequency": "monthly"
    },

    "merge": {
        "res_info_file": "data/res_names.xlsx",
        "inflow_data_dir": "reservoir_inflows_processed",
        "output_file": "data/hydrores.csv",
        "reservoir_additions": {
            "Orlegna": "LoebbiaAGB"
        },
        "expected_timeseries_length": 8760
    },

    "inject": {
        "hydrores_data_file": "data/hydrores.csv",
        "source_db": "data/Nexuse_DB-Input.xlsx",
        "output_db": "data/Nexuse_DB-Input_WITHHYDRO.xlsx",
        "tab_name": "hydrores"
    },

    "generators": {
        "output_file": "data/gens.csv",
        "profiles_output_file": "data/profiles.csv",
        "gens_sheet": "gens",
        "profiles_sheet": "profiles"
    }
}
```

> **Note:** JSON requires year remapping keys to be strings. They are automatically converted to integers at runtime. All paths are relative to the repo root and define *base* paths — the scenario subfolder is injected automatically at runtime. The `generators.source_db` path is always derived automatically from `inject.source_db` and does not need to be set manually.

### Configuration Reference

#### Top-level

| Parameter | Description | Default |
|-----------|-------------|---------|
| `scenario` | Scenario identifier (e.g., `"rcp26"`). All outputs are placed in `data/<scenario>/`. Set to `null` to disable. | `null` |

#### `extract` — Step 1

| Parameter | Description | Default |
|-----------|-------------|---------|
| `nc_file` | Path to input NetCDF file | — |
| `year_remapping` | `{climate year in the NetCDF: Nexus-e target year}`; required | — |
| `variable_name` | NetCDF variable (`"inflows_direct"`, `"inflows_all"`, or `null` for interactive) | `"inflows_direct"` |
| `output_dir` | Output directory for per-year Excel files | `"reservoir_inflows_processed"` |
| `create_plots` | Generate diagnostic plots | `true` |
| `plot_frequency` | Plot aggregation: `"weekly"` or `"monthly"` | `"monthly"` |

#### `merge` — Step 2

| Parameter | Description | Default |
|-----------|-------------|---------|
| `res_info_file` | Path to reservoir metadata Excel file | `"data/res_names.xlsx"` |
| `inflow_data_dir` | Directory containing Step 1 output files | `"reservoir_inflows_processed"` |
| `inflow_file_template` | Filename template with `{year}` placeholder — **auto-derived** from `extract.variable_name`, do not set manually | — |
| `output_file` | Base path for the merged output CSV | `"data/hydrores.csv"` |
| `reservoir_additions` | `{source: target}` for inflow additions | `{}` |
| `reservoir_renames` | `{name in climate dataset: name in res_info_file}` for reservoirs a dataset names differently; applied before validation | `{}` |
| `expected_timeseries_length` | Expected hourly rows per year | `8760` |

#### `inject` — Step 4

| Parameter | Description | Default |
|-----------|-------------|---------|
| `hydrores_data_file` | Path to merged reservoir data CSV (Step 2 output) | `"data/hydrores.csv"` |
| `source_db` | Path to the original Nexus-e database (read-only, never modified) | — |
| `output_db` | Base path for the new database with hydrores tab injected | `"data/Nexuse_DB-Input_WITHHYDRO.xlsx"` |
| `tab_name` | Name of the tab to create | `"hydrores"` |

#### `generators` — Step 3

| Parameter | Description | Default |
|-----------|-------------|---------|
| `output_file` | Base path for the generators output CSV | `"data/gens.csv"` |
| `profiles_output_file` | Base path for the profiles output CSV | `"data/profiles.csv"` |
| `gens_sheet` | Sheet name for generator data in the Nexus-e DB | `"gens"` |
| `profiles_sheet` | Sheet name for profile data in the Nexus-e DB | `"profiles"` |
| `corrections_file` | Optional CSV of manual generator corrections (`Gen_ID, start_year, column, old_value, new_value`), applied to `gens.csv` and to the gens sheet of the output DB; see `scripts/hydro_corrections.py` | `null` |

### Available NetCDF Variables

| Variable | Description |
|----------|-------------|
| `inflows_direct` | Reservoir inflows from direct sub-basin contributors only |
| `inflows_all` | Reservoir inflows from all sub-basin contributors |

## Input Data Requirements

### NetCDF File (Step 1)

The input NetCDF file is expected to have:
- A `time` dimension with hourly timestamps spanning the source years
- A spatial/location dimension (auto-detected as any non-time dimension)
- One or more data variables containing inflow rates in m³/s

### Reservoir Metadata (Step 2)

`res_names.xlsx` must contain at least:
- `resname` — Reservoir name (must match column names in the inflow Excel files)
- `year` — Target scenario year

### Nexus-e Database (Steps 3 & 4)

The Nexus-e database Excel file must contain:
- A `gens` sheet with columns `Country`, `UnitType`, `SubType`, `HydroDetailCH`, `HydroAggCH`, and `idProfile`
- A `profiles` sheet with a `Profile Number` column

## Data Availability

The following data files are **not included** in this repository due to size:

- `config.json` — User-specific configuration (create from `config_example.json`)
- `ds_reservoir_inflows_*.nc` — NetCDF reservoir inflow files
- `Nexuse_DB-Input*.xlsx` — Nexus-e database files

Contact the repository maintainer for information on obtaining these datasets.

## Related Repositories

- [hydro-ror-preprocessing](https://github.com/Energy-Science-Center/hydro-ror-preprocessing) — Run-of-river hydropower data preprocessing (WASTA ↔ Nexus-e integration)

## Citation

If you use this code in your research, please cite:

```
Haddad, Y. Y., Raycheva, E., Savelsberg, J., Sieber, P., Gudmundsson, L., and Seneviratne, S. I.:
HP-CatCH: linking hydropower infrastructure to their hydrological catchments in Switzerland,
Earth Syst. Sci. Data Discuss. [preprint], https://doi.org/10.5194/essd-2026-448, in review, 2026.
```

## Contact

Yasser Haddad / Elena Raycheva @ ETHZ
