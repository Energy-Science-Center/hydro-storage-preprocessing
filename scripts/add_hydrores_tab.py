"""
Inject Reservoir Data into Nexus-e Database (Step 3 of the hydro-storage-preprocessing pipeline).

This script:
    1. Reads the merged reservoir timeseries file (produced by Step 2)
    2. Copies the original Nexus-e database to a new output file (leaving the original untouched)
    3. Injects a 'hydrores' tab into the copy with the reservoir data

The original database is never modified.
"""

import pandas as pd
import shutil
from openpyxl import load_workbook
from openpyxl.utils.dataframe import dataframe_to_rows
import os
import logging
from pathlib import Path

from config_utils import load_config
from hydro_corrections import apply_to_worksheet, load_corrections

logger = logging.getLogger(__name__)


def add_hydrores_tab(
    hydrores_data_file: str,
    source_db: str,
    output_db: str,
    tab_name: str = "hydrores",
    corrections_file: str = None,
    gens_sheet: str = "gens"
) -> None:
    """
    Copy the Nexus-e database and inject a reservoir data tab.

    The original database file (source_db) is never modified.
    A copy is created at output_db with the hydrores tab added.

    Parameters
    ----------
    hydrores_data_file : str
        Path to the merged reservoir timeseries Excel file (Step 2 output)
    source_db : str
        Path to the original Nexus-e database Excel file (read-only)
    output_db : str
        Path for the new database file with hydrores tab injected
    tab_name : str
        Name of the tab to create (default: 'hydrores')
    """

    print("=" * 70)
    print("Inject Reservoir Data into Nexus-e Database")
    print("=" * 70)

    # Step 1: Read hydrores data
    print(f"\nStep 1: Reading reservoir data from '{hydrores_data_file}'...")

    if not os.path.exists(hydrores_data_file):
        print(f"  ✗ ERROR: File '{hydrores_data_file}' not found!")
        print("  Please run the merger script (Step 2) first.")
        return

    try:
        df_hydrores = pd.read_csv(hydrores_data_file)
        print(f"  ✓ Loaded {len(df_hydrores)} rows × {len(df_hydrores.columns)} columns")
    except Exception as e:
        print(f"  ✗ ERROR reading file: {e}")
        return

    # Step 2: Verify source database exists
    print(f"\nStep 2: Checking source database '{source_db}'...")

    if not os.path.exists(source_db):
        print(f"  ✗ ERROR: Source database '{source_db}' not found!")
        return

    # Step 3: Copy source database to output path
    print(f"\nStep 3: Copying database to '{output_db}'...")

    output_path = Path(output_db)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        shutil.copy2(source_db, output_db)
        print(f"  ✓ Copied '{Path(source_db).name}' → '{output_path.name}'")
    except Exception as e:
        print(f"  ✗ ERROR copying file: {e}")
        return

    # Step 4: Open the copy and inject the tab
    print(f"\nStep 4: Opening copy and injecting '{tab_name}' tab...")

    try:
        wb = load_workbook(output_db)
        print(f"  ✓ Opened workbook with {len(wb.sheetnames)} existing sheet(s)")
        logger.debug(f"Existing sheets: {wb.sheetnames}")
    except Exception as e:
        print(f"  ✗ ERROR opening copied file: {e}")
        return

    # Remove existing tab if present (e.g., re-running the script)
    if tab_name in wb.sheetnames:
        print(f"  Tab '{tab_name}' already exists in copy. Replacing...")
        wb.remove(wb[tab_name])

    ws = wb.create_sheet(tab_name)

    # Step 5: Write data
    print(f"\nStep 5: Writing {len(df_hydrores)} rows × {len(df_hydrores.columns)} columns...")

    try:
        for row in dataframe_to_rows(df_hydrores, index=False, header=True):
            ws.append(row)
        print(f"  ✓ Data written successfully")
    except Exception as e:
        print(f"  ✗ ERROR writing data: {e}")
        return

    # Step 5b: Apply manual hydro generator corrections to the gens sheet, so the
    # output database matches gens.csv from Step 3
    corrections = load_corrections(corrections_file)
    if corrections is not None:
        print(f"\nStep 5b: Applying hydro generator corrections to '{gens_sheet}' sheet...")
        n_applied = apply_to_worksheet(wb[gens_sheet], corrections)
        print(f"  {n_applied}/{len(corrections)} correction(s) applied")

    # Step 6: Save
    print(f"\nStep 6: Saving workbook...")

    try:
        wb.save(output_db)
        print(f"  ✓ Saved to '{output_db}'")
    except Exception as e:
        print(f"  ✗ ERROR saving file: {e}")
        return

    # Summary
    print("\n" + "=" * 70)
    print("SUMMARY")
    print("=" * 70)
    print(f"  Hydrores data:   {hydrores_data_file}")
    print(f"  Source database:  {source_db}  (unchanged)")
    print(f"  Output database:  {output_db}")
    print(f"  Tab name:         {tab_name}")
    print(f"  Data size:        {len(df_hydrores)} rows × {len(df_hydrores.columns)} columns")
    print(f"  All sheets:       {wb.sheetnames}")
    print("\n✓ Operation completed successfully!")
    print("=" * 70)


if __name__ == "__main__":

    config = load_config()
    inject_cfg = config["inject"]

    add_hydrores_tab(
        hydrores_data_file=inject_cfg["hydrores_data_file"],
        source_db=inject_cfg["source_db"],
        output_db=inject_cfg["output_db"],
        tab_name=inject_cfg.get("tab_name", "hydrores"),
        corrections_file=config["generators"].get("corrections_file"),
        gens_sheet=config["generators"].get("gens_sheet", "gens")
    )
