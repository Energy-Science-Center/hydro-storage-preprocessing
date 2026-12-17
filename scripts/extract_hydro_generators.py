"""
Extract Swiss Hydro Generator and Profile Data from Nexus-e Database
(Step 2b of the hydro-storage-preprocessing pipeline).

This script runs two extractions in sequence from the same source DB:

  Part A — Generators
    Reads the 'gens' sheet and extracts all columns for Swiss hydro units:
        Country == 'CH'  AND  UnitType == 'Hydro'  AND one of:
            (a) SubType in ['Dam', 'Pump-Open']            — always included
            (b) SubType == 'RoR'  AND  HydroDetailCH == 1
                                  AND  HydroAggCH == 0     — individually modelled RoR
    Output: hydro_generators_ch_<scenario>.csv

  Part B — Profiles
    Reads the 'profiles' sheet and extracts rows where:
        profiles["Profile Number"] == gens["idProfile"]
    Output: hydro_profiles_ch_<scenario>.csv
"""

import pandas as pd
import logging
from pathlib import Path

from config_utils import load_config
from hydro_corrections import apply_to_dataframe, load_corrections

logger = logging.getLogger(__name__)


# ==============================================================================
# Part A — Generator filtering
# ==============================================================================

def _mask_dam_and_pump(df: pd.DataFrame) -> pd.Series:
    """Mask for Dam and Pump-Open units (all CH hydro of these subtypes)."""
    return df['SubType'].isin(['Dam', 'Pump-Open'])


def _mask_ror(df: pd.DataFrame) -> pd.Series:
    """Mask for individually modelled run-of-river units."""
    return (
        (df['SubType'] == 'RoR') &
        (df['HydroDetailCH'] == 1) &
        (df['HydroAggCH'] == 0)
    )


def filter_hydro_generators(df_gens: pd.DataFrame) -> pd.DataFrame:
    """
    Apply the Swiss hydro generator filter to the full gens DataFrame.

    Selection criteria
    ------------------
    Country   == 'CH'
    UnitType  == 'Hydro'
    SubType   in ['Dam', 'Pump-Open']   → always included
    SubType   == 'RoR'                  → only if HydroDetailCH==1 and HydroAggCH==0

    Parameters
    ----------
    df_gens : pd.DataFrame
        Full contents of the 'gens' sheet

    Returns
    -------
    pd.DataFrame
        Filtered DataFrame preserving all original columns
    """
    mask_ch_hydro = (
        (df_gens['Country'] == 'CH') &
        (df_gens['UnitType'] == 'Hydro')
    )
    mask_subtypes = _mask_dam_and_pump(df_gens) | _mask_ror(df_gens)
    return df_gens[mask_ch_hydro & mask_subtypes].copy()


def print_generators_report(df_all: pd.DataFrame, df_filtered: pd.DataFrame) -> None:
    """Print a breakdown of extracted generators."""

    counts = df_filtered.groupby('SubType').size()
    print(f"\n  Total CH hydro generators extracted: {len(df_filtered)}")
    print(f"  (from {len(df_all)} total rows in 'gens' sheet)\n")
    print("  Breakdown by SubType:")
    for subtype, count in counts.items():
        print(f"    {subtype:<20} {count:>4} units")

    if 'RoR' in df_filtered['SubType'].values:
        df_ror = df_filtered[df_filtered['SubType'] == 'RoR']
        print(f"\n  RoR filter applied (HydroDetailCH==1, HydroAggCH==0):")
        print(f"    {len(df_ror)} RoR units pass the filter")
        df_ch_ror = df_all[
            (df_all['Country'] == 'CH') &
            (df_all['UnitType'] == 'Hydro') &
            (df_all['SubType'] == 'RoR')
        ]
        excluded = len(df_ch_ror) - len(df_ror)
        if excluded > 0:
            print(f"    {excluded} RoR units excluded "
                  f"(aggregated or not individually modelled)")


# ==============================================================================
# Part B — Profile filtering
# ==============================================================================

def filter_hydro_profiles(
    df_profiles: pd.DataFrame,
    df_hydro: pd.DataFrame
) -> tuple[pd.DataFrame, set, set]:
    """
    Filter profiles to rows referenced by the hydro generators.

    Parameters
    ----------
    df_profiles : pd.DataFrame
        Full contents of the 'profiles' sheet
    df_hydro : pd.DataFrame
        Filtered hydro generators DataFrame (must contain 'idProfile')

    Returns
    -------
    tuple[pd.DataFrame, set, set]
        Filtered profiles, matched IDs, unmatched IDs
    """
    raw_ids = df_hydro['idProfile'].dropna()
    profile_ids = set(raw_ids.astype(int).unique())
    logger.debug(f"Profile IDs to match: {sorted(profile_ids)}")

    df_profiles = df_profiles.copy()
    df_profiles['Profile Number'] = df_profiles['Profile Number'].dropna().astype(int)

    available_ids = set(df_profiles['Profile Number'].unique())
    matched_ids = profile_ids & available_ids
    unmatched_ids = profile_ids - available_ids

    df_filtered = df_profiles[df_profiles['Profile Number'].isin(matched_ids)].copy()

    return df_filtered, matched_ids, unmatched_ids


def print_profiles_report(
    profile_ids: set,
    matched_ids: set,
    unmatched_ids: set,
    df_filtered: pd.DataFrame
) -> None:
    """Print a summary of profile extraction."""

    print(f"\n  idProfile values in generators:   {len(profile_ids)}")
    print(f"  Matched in profiles sheet:        {len(matched_ids)}")
    print(f"  Rows extracted:                   {len(df_filtered)}")

    if unmatched_ids:
        print(f"\n  [!] WARNING: {len(unmatched_ids)} idProfile value(s) not found "
              f"in the profiles sheet:")
        for pid in sorted(unmatched_ids):
            print(f"    - {pid}")
    else:
        print(f"\n  [✓] All idProfile values matched successfully.")


# ==============================================================================
# Main function
# ==============================================================================

def extract_hydro_generators_and_profiles(
    source_db: str,
    generators_output_file: str,
    profiles_output_file: str,
    gens_sheet: str = "gens",
    profiles_sheet: str = "profiles",
    corrections_file: str = None
) -> None:
    """
    Extract Swiss hydro generators and their profiles from the Nexus-e DB.

    Reads the source DB once, performs both extractions, applies the optional
    manual corrections (see hydro_corrections.py) to the generators, and saves
    two CSVs.

    Parameters
    ----------
    source_db : str
        Path to the Nexus-e DB Excel file (read-only)
    generators_output_file : str
        Path for the hydro generators output CSV
    profiles_output_file : str
        Path for the hydro profiles output CSV
    gens_sheet : str
        Name of the generators sheet (default: 'gens')
    profiles_sheet : str
        Name of the profiles sheet (default: 'profiles')
    """

    print("=" * 70)
    print("Extract Swiss Hydro Generators and Profiles from Nexus-e Database")
    print("=" * 70)

    # ------------------------------------------------------------------
    # Step 1: Read both sheets up front (single file open)
    # ------------------------------------------------------------------
    print(f"\nStep 1: Reading sheets from '{source_db}'...")

    try:
        df_gens = pd.read_excel(source_db, sheet_name=gens_sheet, engine='openpyxl')
        print(f"  ✓ '{gens_sheet}': {len(df_gens)} rows × {len(df_gens.columns)} columns")
    except FileNotFoundError:
        print(f"  ✗ ERROR: File not found: '{source_db}'")
        return
    except Exception as e:
        print(f"  ✗ ERROR reading '{gens_sheet}' sheet: {e}")
        return

    try:
        df_profiles_all = pd.read_excel(source_db, sheet_name=profiles_sheet, engine='openpyxl')
        print(f"  ✓ '{profiles_sheet}': {len(df_profiles_all)} rows × "
              f"{len(df_profiles_all.columns)} columns")
    except Exception as e:
        print(f"  ✗ ERROR reading '{profiles_sheet}' sheet: {e}")
        return

    # ------------------------------------------------------------------
    # Step 2: Validate required columns
    # ------------------------------------------------------------------
    print("\nStep 2: Validating required columns...")

    gens_required = ['Country', 'UnitType', 'SubType', 'HydroDetailCH', 'HydroAggCH', 'idProfile']
    missing_gens = [c for c in gens_required if c not in df_gens.columns]
    if missing_gens:
        print(f"  ✗ ERROR: Columns missing from '{gens_sheet}': {missing_gens}")
        return

    if 'Profile Number' not in df_profiles_all.columns:
        print(f"  ✗ ERROR: Column 'Profile Number' not found in '{profiles_sheet}' sheet.")
        return

    print(f"  ✓ All required columns present")

    # ------------------------------------------------------------------
    # Part A: Generators
    # ------------------------------------------------------------------
    print("\n--- Part A: Generators ---")
    print("Step 3: Filtering Swiss hydro generators...")

    df_hydro = filter_hydro_generators(df_gens)

    if df_hydro.empty:
        print("  ✗ WARNING: No generators matched the filter criteria.")
        print("    Check that Country, UnitType, SubType values match exactly.")
        return

    print(f"  ✓ {len(df_hydro)} generators selected")

    corrections = load_corrections(corrections_file)
    if corrections is not None:
        print("\nApplying manual hydro generator corrections...")
        n_applied = apply_to_dataframe(df_hydro, corrections)
        print(f"  {n_applied}/{len(corrections)} correction(s) applied")

    print(f"\nStep 4: Saving generators to '{generators_output_file}'...")
    gen_path = Path(generators_output_file)
    gen_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        df_hydro.to_csv(generators_output_file, index=False)
        print(f"  ✓ Saved {len(df_hydro)} rows × {len(df_hydro.columns)} columns")
    except Exception as e:
        print(f"  ✗ ERROR saving generators CSV: {e}")
        return

    # ------------------------------------------------------------------
    # Part B: Profiles
    # ------------------------------------------------------------------
    print("\n--- Part B: Profiles ---")
    print("Step 5: Matching profiles to generators...")

    df_profiles_filtered, matched_ids, unmatched_ids = filter_hydro_profiles(
        df_profiles_all, df_hydro
    )

    if df_profiles_filtered.empty:
        print("  ✗ ERROR: No matching profiles found. Check idProfile values.")
        return

    print(f"  ✓ {len(df_profiles_filtered)} profile rows matched")

    print(f"\nStep 6: Saving profiles to '{profiles_output_file}'...")
    prof_path = Path(profiles_output_file)
    prof_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        df_profiles_filtered.to_csv(profiles_output_file, index=False)
        print(f"  ✓ Saved {len(df_profiles_filtered)} rows × "
              f"{len(df_profiles_filtered.columns)} columns")
    except Exception as e:
        print(f"  ✗ ERROR saving profiles CSV: {e}")
        return

    # ------------------------------------------------------------------
    # Report
    # ------------------------------------------------------------------
    print("\n" + "=" * 70)
    print("                       Summary Report")
    print("=" * 70)

    print("\n  [ Generators ]")
    print_generators_report(df_gens, df_hydro)

    print("\n  [ Profiles ]")
    profile_ids = set(df_hydro['idProfile'].dropna().astype(int).unique())
    print_profiles_report(profile_ids, matched_ids, unmatched_ids, df_profiles_filtered)

    print(f"\n  Generators output: '{generators_output_file}'")
    print(f"  Profiles output:   '{profiles_output_file}'")
    print("\n✓ Operation completed successfully!")
    print("=" * 70)


# ==============================================================================
# Entry point
# ==============================================================================

if __name__ == "__main__":

    config = load_config()
    gen_cfg = config["generators"]

    extract_hydro_generators_and_profiles(
        source_db=gen_cfg["source_db"],
        generators_output_file=gen_cfg["output_file"],
        profiles_output_file=gen_cfg["profiles_output_file"],
        gens_sheet=gen_cfg.get("gens_sheet", "gens"),
        profiles_sheet=gen_cfg.get("profiles_sheet", "profiles"),
        corrections_file=gen_cfg.get("corrections_file")
    )
