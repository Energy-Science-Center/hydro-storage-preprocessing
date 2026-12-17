"""
Reservoir Inflow Data Merger (Step 2 of the hydro-storage-preprocessing pipeline).

This script merges hourly inflow time series (produced by Step 1) with reservoir
metadata from res_names.xlsx into a single wide-format Excel file.

Workflow:
    1. Read res_names.xlsx — the "instruction manual" defining which reservoirs
       and years to process.
    2. Pre-process reservoir additions — e.g., add Orlegna's inflow into
       LoebbiaAGB, then remove Orlegna from the output.
    3. For each year, load the corresponding inflow file and validate:
       - Reservoirs missing from inflow data (Check 1)
       - Reservoirs in inflow data not defined in metadata (Check 2)
       - Time series length == 8760 hours (Check 3)
    4. Merge time series into a wide DataFrame, zero-filling any missing
       reservoirs.
    5. Save the result to a combined Excel file.
"""

import pandas as pd
import os
import logging
from pathlib import Path

from config_utils import load_config

logger = logging.getLogger(__name__)


# ==============================================================================
# Core functions
# ==============================================================================

def load_reservoir_metadata(res_info_file: str) -> pd.DataFrame:
    """
    Load the reservoir metadata file (res_names.xlsx).

    Parameters
    ----------
    res_info_file : str
        Path to the reservoir info Excel file

    Returns
    -------
    pd.DataFrame
        Reservoir metadata with columns including 'resname' and 'year'
    """
    print(f"Reading reservoir info from '{res_info_file}'...")
    df = pd.read_excel(res_info_file, engine='openpyxl')
    print(f"  ✓ Loaded {len(df)} reservoirs")
    return df


def prepare_reservoir_list(
    df_res: pd.DataFrame,
    reservoir_additions: dict
) -> tuple[pd.DataFrame, set]:
    """
    Filter out source reservoirs that will be merged into targets.

    Parameters
    ----------
    df_res : pd.DataFrame
        Full reservoir metadata
    reservoir_additions : dict
        Mapping of {source_reservoir: target_reservoir}

    Returns
    -------
    tuple[pd.DataFrame, set]
        Filtered DataFrame and set of source reservoir names
    """
    sources = set(reservoir_additions.keys())

    if sources:
        print("\nReservoir additions configured:")
        for source, target in reservoir_additions.items():
            print(f"  → Inflows from '{source}' will be added to '{target}'")
        print("  Source reservoirs will be excluded from the final output.")

    df_filtered = df_res[~df_res['resname'].isin(sources)].copy()
    return df_filtered, sources


def load_and_validate_inflow_files(
    df_res_original: pd.DataFrame,
    df_res_filtered: pd.DataFrame,
    inflow_data_dir: str,
    inflow_file_template: str,
    reservoir_additions: dict,
    sources: set,
    expected_length: int,
    reservoir_renames: dict = None
) -> dict:
    """
    Load inflow files for each year, rename reservoirs, perform additions,
    validate, and cache.

    reservoir_renames maps {name in inflow file: name in metadata} for reservoirs
    that a climate dataset names differently; renaming happens before validation.

    Returns a dict with all validation results and cached data.
    """
    reservoir_renames = reservoir_renames or {}
    unique_years = sorted(df_res_original['year'].unique())

    missing_from_inflow = {}
    missing_from_metadata = {}
    missing_inflow_files = set()
    invalid_length_warnings = []
    additions_performed = {}
    inflow_data_cache = {}

    print("\nValidating and loading inflow data files...")

    for year in unique_years:
        inflow_path = os.path.join(inflow_data_dir, inflow_file_template.format(year=year))
        print(f"  → Processing year {year}...")

        metadata_names = set(
            df_res_original[df_res_original['year'] == year]['resname']
        )

        # Check file exists
        if not os.path.exists(inflow_path):
            print(f"    ⚠ WARNING: Inflow file not found: '{inflow_path}'")
            missing_inflow_files.add(year)
            missing_in_year = set(
                df_res_filtered[df_res_filtered['year'] == year]['resname']
            )
            if missing_in_year:
                missing_from_inflow[year] = missing_in_year
            continue
        print(f"    DEBUG inflow_path: '{inflow_path}'")
        df_inflow = pd.read_excel(inflow_path, engine='openpyxl')

        # Rename reservoirs that this climate dataset names differently
        for old_name, new_name in reservoir_renames.items():
            if old_name not in df_inflow.columns:
                continue
            if new_name in df_inflow.columns:
                print(f"    ⚠ WARNING: cannot rename '{old_name}' → '{new_name}': "
                      f"'{new_name}' already exists in '{inflow_path}'")
                continue
            df_inflow = df_inflow.rename(columns={old_name: new_name})
            print(f"    ✓ Renamed: '{old_name}' → '{new_name}' for year {year}")
            additions_performed.setdefault(year, []).append(
                f"'{old_name}' was renamed to '{new_name}'"
            )

        # Check 3: Time series length
        actual_length = len(df_inflow)
        if actual_length != expected_length:
            msg = (
                f"File '{inflow_path}' has {actual_length} rows, "
                f"expected {expected_length}."
            )
            invalid_length_warnings.append(msg)
            print(f"    ⚠ WARNING: {msg}")

        # Checks 1 & 2: Two-way name validation
        inflow_names = set(df_inflow.columns) - {'time'}

        # Check 1: Reservoirs in metadata but missing from inflow
        missing_data = metadata_names - inflow_names
        if missing_data:
            output_names_for_year = set(
                df_res_filtered[df_res_filtered['year'] == year]['resname']
            )
            relevant_missing = missing_data.intersection(output_names_for_year)
            if relevant_missing:
                missing_from_inflow[year] = relevant_missing

        # Check 2: Reservoirs in inflow but missing from metadata
        extra_data = inflow_names - metadata_names
        if extra_data:
            missing_from_metadata[year] = extra_data

        # Perform in-memory additions
        for source_res, target_res in reservoir_additions.items():
            if source_res in df_inflow.columns and target_res in df_inflow.columns:
                print(f"    ✓ Addition: '{source_res}' → '{target_res}' for year {year}")
                df_inflow[target_res] += df_inflow[source_res]
                additions_performed.setdefault(year, []).append(
                    f"'{source_res}' was added to '{target_res}'"
                )

        inflow_data_cache[year] = df_inflow

    return {
        'cache': inflow_data_cache,
        'missing_from_inflow': missing_from_inflow,
        'missing_from_metadata': missing_from_metadata,
        'missing_inflow_files': missing_inflow_files,
        'invalid_length_warnings': invalid_length_warnings,
        'additions_performed': additions_performed,
    }


def merge_timeseries(
    df_res: pd.DataFrame,
    inflow_data_cache: dict
) -> tuple[pd.DataFrame, set]:
    """
    Merge hourly time series into the reservoir metadata DataFrame.

    Missing reservoirs are zero-filled with a warning.

    Parameters
    ----------
    df_res : pd.DataFrame
        Filtered reservoir metadata
    inflow_data_cache : dict
        {year: DataFrame} of loaded inflow data

    Returns
    -------
    tuple[pd.DataFrame, set]
        Final merged DataFrame and set of zero-filled reservoir names
    """
    print("\nMerging time series data...")
    list_of_series = []
    zero_filled = set()

    for _, row in df_res.iterrows():
        res_name = row['resname']
        year = row['year']
        df_inflow_year = inflow_data_cache.get(year)

        if df_inflow_year is not None:
            if res_name in df_inflow_year.columns:
                list_of_series.append(df_inflow_year[res_name].tolist())
            else:
                num_zeros = len(df_inflow_year)
                list_of_series.append([0] * num_zeros)
                zero_filled.add(f"{res_name} (year {year})")
        else:
            list_of_series.append([])

    # Build wide DataFrame
    df_ts = pd.DataFrame(list_of_series)

    if not df_ts.empty:
        num_cols = df_ts.shape[1]
        df_ts.columns = ['timeSeries'] + [''] * (num_cols - 1)

    df_metadata = df_res.drop(columns=['timeSeries'], errors='ignore')
    final_df = pd.concat(
        [df_metadata.reset_index(drop=True), df_ts],
        axis=1
    )

    return final_df, zero_filled


def print_report(
    validation: dict,
    sources: set,
    zero_filled: set,
    inflow_file_template: str,
    expected_length: int
) -> None:
    """Print a comprehensive validation and action report."""

    missing_from_inflow = validation['missing_from_inflow']
    missing_from_metadata = validation['missing_from_metadata']
    missing_inflow_files = validation['missing_inflow_files']
    invalid_length_warnings = validation['invalid_length_warnings']
    additions_performed = validation['additions_performed']

    print("\n" + "=" * 70)
    print("                     Data Integrity Report")
    print("=" * 70)

    # Report 0: Reservoir renames and additions
    if additions_performed:
        print("\n[✓] ACTION: Reservoir renames/additions performed")
        print("-" * 40)
        for year in sorted(additions_performed):
            print(f"  → Year {year}:")
            for msg in additions_performed[year]:
                print(f"    - {msg}")

    # Report 1: Reservoirs missing from inflow files
    if not missing_from_inflow:
        print("\n[✓] Check 1: All reservoirs in metadata have corresponding inflow data.")
    else:
        print("\n[!] Check 1: Reservoirs in metadata MISSING from inflow files:")
        for year in sorted(missing_from_inflow):
            if year in missing_inflow_files:
                print(f"  → Year {year} (file not found):")
            else:
                print(f"  → Year {year}:")
            for name in sorted(missing_from_inflow[year]):
                print(f"    - {name}")

    # Report 2: Extra reservoirs in inflow files
    if not missing_from_metadata:
        print("\n[✓] Check 2: All reservoirs in inflow files are defined in metadata.")
    else:
        print("\n[!] Check 2: Reservoirs in inflow files NOT in metadata:")
        for year in sorted(missing_from_metadata):
            print(f"  → Year {year}:")
            for name in sorted(missing_from_metadata[year]):
                note = " (expected — merged into another reservoir)" if name in sources else ""
                print(f"    - {name}{note}")

    # Report 3: Time series length
    if not invalid_length_warnings:
        print(f"\n[✓] Check 3: All inflow files have {expected_length} rows.")
    else:
        print("\n[!] Check 3: Inflow files with incorrect row count:")
        for warning in invalid_length_warnings:
            print(f"  - {warning}")

    # Report 4: Zero-filling
    if zero_filled:
        print("\n" + "-" * 40)
        print("         ACTION: Zero-filling applied")
        print("-" * 40)
        print("[!] The following reservoirs were filled with ZEROS:")
        for name in sorted(zero_filled):
            print(f"  - {name}")

    print("\n" + "=" * 70)


# ==============================================================================
# Main pipeline
# ==============================================================================

def merge_reservoir_inflows(
    res_info_file: str,
    inflow_data_dir: str,
    inflow_file_template: str,
    output_file: str,
    reservoir_additions: dict = None,
    expected_timeseries_length: int = 8760,
    reservoir_renames: dict = None
) -> None:
    """
    Main function: merge hourly inflow time series with reservoir metadata.

    Parameters
    ----------
    res_info_file : str
        Path to res_names.xlsx
    inflow_data_dir : str
        Directory containing per-year inflow Excel files
    inflow_file_template : str
        Filename template with {year} placeholder
    output_file : str
        Path for the output CSV file
    reservoir_additions : dict, optional
        {source_reservoir: target_reservoir} for inflow additions
    expected_timeseries_length : int
        Expected number of hourly rows per file (default: 8760)
    """
    if reservoir_additions is None:
        reservoir_additions = {}

    print("=" * 70)
    print("Reservoir Inflow Data Merger")
    print("=" * 70)

    # Step 1: Load metadata
    df_res_original = load_reservoir_metadata(res_info_file)

    # Step 2: Prepare reservoir list (filter out merge sources)
    df_res, sources = prepare_reservoir_list(df_res_original, reservoir_additions)

    # Step 3: Load, validate, and modify inflow data
    validation = load_and_validate_inflow_files(
        df_res_original, df_res,
        inflow_data_dir, inflow_file_template,
        reservoir_additions, sources,
        expected_timeseries_length,
        reservoir_renames
    )

    # Step 4: Merge time series
    final_df, zero_filled = merge_timeseries(df_res, validation['cache'])

    # Step 5: Save output
    output_path = Path(output_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"\nSaving merged data to '{output_file}'...")
    final_df.to_csv(output_file, index=False)
    print(f"  ✓ Saved {len(final_df)} reservoirs")

    # Step 6: Report
    print_report(
        validation, sources, zero_filled,
        inflow_file_template, expected_timeseries_length
    )

    print(f"\nScript finished. Output: '{output_file}'")
    print("=" * 70)


# ==============================================================================
# Entry point
# ==============================================================================

if __name__ == "__main__":

    config = load_config()
    merge_cfg = config["merge"]

    merge_reservoir_inflows(
        res_info_file=merge_cfg["res_info_file"],
        inflow_data_dir=merge_cfg["inflow_data_dir"],
        inflow_file_template=merge_cfg["inflow_file_template"],
        output_file=merge_cfg["output_file"],
        reservoir_additions=merge_cfg.get("reservoir_additions", {}),
        expected_timeseries_length=merge_cfg.get("expected_timeseries_length", 8760),
        reservoir_renames=merge_cfg.get("reservoir_renames", {})
    )
