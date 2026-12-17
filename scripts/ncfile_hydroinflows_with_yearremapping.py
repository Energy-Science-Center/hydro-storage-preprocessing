"""
Modified reservoir inflow extraction script with year remapping support.

This script:
1. Reads NetCDF files with reservoir inflow data for multiple years
2. Applies year remapping (climate year in the NetCDF -> Nexus-e target year)
3. Removes February 29th from leap years to ensure consistent 8760-hour output
4. Converts units from m³/s to hourly m³
5. Saves separate Excel files for each mapped year
6. Optionally creates plots for each year

Similar functionality to paper_match_wasta_nexuse_excelwithprofiles but for storage plants.
"""

import pandas as pd
import xarray as xr
import numpy as np
import os
import logging
import matplotlib.pyplot as plt
from pathlib import Path

from config_utils import load_config

logger = logging.getLogger(__name__)


def extract_year_data(
    ds: xr.Dataset,
    variable_name: str,
    year: int,
    location_dim_name: str = None
) -> tuple[pd.DataFrame | None, str]:
    """
    Extract data for a specific year from the NetCDF dataset.
    
    Parameters
    ----------
    ds : xr.Dataset
        Opened xarray Dataset
    variable_name : str
        Name of the variable to extract
    year : int
        Year to extract
    location_dim_name : str, optional
        Name of the spatial/location dimension
        
    Returns
    -------
    tuple[pd.DataFrame | None, str]
        DataFrame with extracted data and original units
    """
    
    try:
        print(f"  Extracting data for year {year}...")
        
        # Get original units
        original_units = ds[variable_name].attrs.get('units',
                         ds[variable_name].attrs.get('unit'))
        if original_units is None and variable_name in ['inflow', 'inflows_direct', 'inflows_all']:
            original_units = 'm3 s-1'  # Default format
        elif original_units is None:
            original_units = 'N/A'
        
        # Select data for the year
        data_array = ds[variable_name].sel(time=str(year))
        
        if not location_dim_name:
            df = data_array.to_dataframe()
            return df, original_units
        
        # Convert to long format
        long_df = data_array.to_dataframe()
        
        # Check for duplicate entries before aggregation
        index_counts = long_df.groupby(level=['time', location_dim_name]).size()
        duplicates = index_counts[index_counts > 1]
        if len(duplicates) > 0:
            logger.warning(
                f"Found {len(duplicates)} duplicate (time, location) entries for year {year}. "
                f"These will be summed. First few duplicates:\n{duplicates.head(5)}"
            )
            print(f"  ⚠ Warning: {len(duplicates)} duplicate entries found and summed (see log for details)")
        
        # Aggregate to handle potential duplicate entries
        aggregated_series = long_df[variable_name].groupby(
            level=['time', location_dim_name]
        ).sum()
        
        # Pivot to wide format (time × locations)
        df = aggregated_series.unstack(level=location_dim_name)
        
        return df, original_units
        
    except Exception as e:
        print(f"  ✗ Error extracting year {year}: {e}")
        return None, None


def remove_leap_day(df: pd.DataFrame, year: int) -> pd.DataFrame:
    """
    Remove February 29th from leap year data to ensure 8760 hours.

    Parameters
    ----------
    df : pd.DataFrame
        DataFrame with datetime index
    year : int
        Year being processed

    Returns
    -------
    pd.DataFrame
        DataFrame with Feb 29 removed if it was a leap year
    """

    initial_length = len(df)

    # Check if this is a leap year (8784 hours instead of 8760)
    if initial_length == 8784:
        print(f"  Leap year detected ({year}). Removing February 29th (24 hours)...")

        # Filter out Feb 29
        df = df[~((df.index.month == 2) & (df.index.day == 29))]

        final_length = len(df)
        removed = initial_length - final_length

        if final_length == 8760:
            print(f"  ✓ Successfully removed {removed} hours. Final length: {final_length} hours")
        else:
            print(f"  ⚠ Warning: After removing Feb 29, length is {final_length} (expected 8760)")

    elif initial_length != 8760:
        print(f"  ⚠ Warning: Data has {initial_length} hours (expected 8760 or 8784)")

    return df


def remap_index_year(df: pd.DataFrame, source_year: int, target_year: int) -> pd.DataFrame:
    """
    Remap the datetime index from the source year to the target year.

    This ensures that output files labeled with the target year actually
    contain timestamps of the target year, not of the original source year.

    Parameters
    ----------
    df : pd.DataFrame
        DataFrame with datetime index
    source_year : int
        Original year in the data
    target_year : int
        Desired year for the output

    Returns
    -------
    pd.DataFrame
        DataFrame with remapped datetime index
    """

    if source_year == target_year:
        return df

    print(f"  Remapping timestamps: {source_year} → {target_year}...")
    df.index = df.index.map(lambda t: t.replace(year=target_year))
    return df


def convert_units(df: pd.DataFrame, variable_name: str, units: str) -> pd.DataFrame:
    """
    Convert units if necessary.

    For inflow in m³/s, converts to hourly volume in m³.
    """

    logger.debug(f"convert_units called: variable='{variable_name}', units='{units}', shape={df.shape}")

    # Check if units represent m³/s (various formats)
    is_m3_per_second = units in ['m³/s', 'm3/s', 'm3 s-1', 'm³ s-1']

    if variable_name in ['inflows_direct', 'inflows_all'] and is_m3_per_second:
        print(f"  Converting inflow rate ({units}) to hourly volume (m³) [× 3600]...")
        df = df * 3600
        logger.debug(f"After conversion — Min: {df.min().min():.6f}, Max: {df.max().max():.6f}, Mean: {df.mean().mean():.6f}")
        return df
    else:
        print(f"  No unit conversion applied (variable='{variable_name}', units='{units}')")
        return df


def save_to_excel(
    df: pd.DataFrame,
    variable_name: str,
    year: int,
    output_dir: Path
) -> str:
    """
    Save DataFrame to Excel file.
    
    Returns the path to the saved file.
    """
    
    safe_var_name = variable_name.replace('/', '_per_')
    filename = f"data_hourly_{safe_var_name}_{year}.xlsx"
    output_path = output_dir / filename
    
    try:
        df.to_excel(output_path, engine='openpyxl')
        print(f"  ✓ Saved to: {output_path}")
        return str(output_path)
    except Exception as e:
        print(f"  ✗ Error saving Excel file: {e}")
        return None


def create_plot(
    df: pd.DataFrame,
    variable_name: str,
    year: int,
    output_dir: Path,
    frequency: str = "monthly",
    location_dim_name: str = None
) -> str:
    """
    Create and save a plot of the data.
    
    Parameters
    ----------
    df : pd.DataFrame
        Data to plot (hourly)
    variable_name : str
        Name of the variable
    year : int
        Year for the title
    output_dir : Path
        Directory to save plot
    frequency : str
        Resampling frequency: "weekly" or "monthly"
    location_dim_name : str, optional
        Name of location dimension for legend
        
    Returns
    -------
    str
        Path to saved plot
    """
    
    try:
        # Resample data
        if frequency == "weekly":
            resample_freq = 'W'
            time_period_str = 'Weekly'
        elif frequency == "monthly":
            resample_freq = 'MS'
            time_period_str = 'Monthly'
        else:
            print(f"  ✗ Invalid frequency: {frequency}")
            return None
        
        print(f"  Aggregating to {time_period_str.lower()} totals for plot...")
        resampled_df = df.resample(resample_freq).sum()
        
        # Create plot
        plt.figure(figsize=(15, 8))
        ax = plt.gca()
        resampled_df.plot(ax=ax, legend=False)
        plt.title(f"Total {time_period_str} {variable_name} for {year}", fontsize=16)
        plt.xlabel("Date", fontsize=12)
        plt.ylabel(f"Total Volume (m³)", fontsize=12)
        plt.grid(True, which='both', linestyle='--', linewidth=0.5)
        
        num_locations = len(df.columns)
        if num_locations > 15:
            ax.legend().set_visible(False)
        else:
            legend_title = location_dim_name if location_dim_name else "Location"
            plt.legend(title=legend_title, bbox_to_anchor=(1.05, 1), loc='upper left')
        
        plt.tight_layout(rect=[0, 0, 0.85, 1] if num_locations <= 15 else None)
        
        # Save plot
        safe_var_name = variable_name.replace('/', '_per_')
        plot_filename = f"{time_period_str.lower()}_{safe_var_name}_{year}.png"
        plot_path = output_dir / "plots" / plot_filename
        plot_path.parent.mkdir(parents=True, exist_ok=True)
        
        plt.savefig(plot_path)
        plt.close()
        
        print(f"  ✓ Plot saved to: {plot_path}")
        return str(plot_path)
        
    except Exception as e:
        print(f"  ✗ Error creating plot: {e}")
        return None


def select_variable_interactive(ds: xr.Dataset) -> tuple[str | None, str | None]:
    """
    Interactive variable selection.
    
    Returns (variable_name, location_dim_name)
    """
    
    print("\n--- Variable Selection ---")
    available_vars = list(ds.data_vars)
    
    if not available_vars:
        print("✗ No data variables found in dataset")
        return None, None
    
    print("Available data variables:")
    for i, var_name in enumerate(available_vars):
        units = ds[var_name].attrs.get('units', ds[var_name].attrs.get('unit', 'N/A'))
        print(f"  {i+1}: {var_name} (units: {units})")
    
    while True:
        try:
            choice_str = input("\nEnter the number of the variable to extract: ")
            choice = int(choice_str.strip())
            if 1 <= choice <= len(available_vars):
                selected_var_name = available_vars[choice-1]
                
                # Detect location dimension
                all_dims = ds[selected_var_name].dims
                spatial_dims = [dim for dim in all_dims if 'time' not in dim.lower()]
                location_dim_name = spatial_dims[0] if spatial_dims else None
                
                if location_dim_name:
                    print(f"Detected location dimension: '{location_dim_name}'")
                
                return selected_var_name, location_dim_name
            else:
                print("Error: Out of range.")
        except ValueError:
            print("Error: Invalid input.")


def process_reservoir_inflows(
    nc_file: str,
    year_remapping: dict,
    variable_name: str = None,
    output_dir: str = "reservoir_inflows_processed",
    create_plots: bool = True,
    plot_frequency: str = "monthly"
):
    """
    Main processing function with year remapping support.
    
    Parameters
    ----------
    nc_file : str
        Path to NetCDF file
    year_remapping : dict
        Dictionary mapping source years to target years
    variable_name : str, optional
        Variable to extract. If None, will prompt user.
    output_dir : str
        Directory for output files
    create_plots : bool
        Whether to create plots
    plot_frequency : str
        Plot frequency: "weekly" or "monthly"
    """
    
    print("=" * 70)
    print("Reservoir Inflow Data Extraction with Year Remapping")
    print("=" * 70)
    
    # Create output directory
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    
    # Open NetCDF file
    try:
        ds = xr.open_dataset(nc_file)
        print(f"\n✓ Successfully opened file: {os.path.basename(nc_file)}")
    except FileNotFoundError:
        print(f"✗ FATAL ERROR: File not found: {nc_file}")
        return
    except Exception as e:
        print(f"✗ Error opening file: {e}")
        return
    
    # Select variable
    if variable_name is None:
        variable_name, location_dim_name = select_variable_interactive(ds)
        if variable_name is None:
            return
    else:
        # Auto-detect location dimension
        all_dims = ds[variable_name].dims
        spatial_dims = [dim for dim in all_dims if 'time' not in dim.lower()]
        location_dim_name = spatial_dims[0] if spatial_dims else None
        print(f"\nUsing variable: '{variable_name}'")
        if location_dim_name:
            print(f"Detected location dimension: '{location_dim_name}'")
    
    # Get original units
    original_units = ds[variable_name].attrs.get('units',
                     ds[variable_name].attrs.get('unit'))
    if original_units is None and variable_name in ['inflow', 'inflows_direct', 'inflows_all']:
        original_units = 'm3 s-1'  # Default format
    elif original_units is None:
        original_units = 'N/A'
    
    print(f"Original units: {original_units}")
    
    # Check available years
    available_years = sorted(np.unique(ds.time.dt.year.values))
    print(f"\nAvailable years in dataset: {', '.join(map(str, available_years))}")
    
    # Validate year remapping
    source_years = list(year_remapping.keys())
    valid_source_years = [y for y in source_years if y in available_years]
    invalid_source_years = set(source_years) - set(valid_source_years)
    
    if invalid_source_years:
        print(f"[WARNING] The following source years are not in the dataset and will be skipped: {sorted(list(invalid_source_years))}")
    
    if not valid_source_years:
        print("✗ ERROR: None of the source years for remapping are available in the dataset.")
        return
    
    print(f"\nYear mapping to be used:")
    print("  Source Year -> Target Year")
    for source_year in valid_source_years:
        target_year = year_remapping[source_year]
        print(f"  {source_year:>11} -> {target_year}")
    
    print(f"\nProcessing {len(valid_source_years)} years...")
    print("=" * 70)
    
    # Process each year
    results = []
    
    for source_year in valid_source_years:
        target_year = year_remapping[source_year]
        
        print(f"\n--- Processing Source Year {source_year} (Target Year {target_year}) ---")
        
        # Extract data
        df, units = extract_year_data(ds, variable_name, source_year, location_dim_name)
        
        if df is None:
            continue

        initial_timesteps = len(df)
        print(f"  ✓ Extracted {initial_timesteps} timesteps for {len(df.columns)} locations")

        # Remove Feb 29 from leap years to ensure consistent 8760-hour length
        df = remove_leap_day(df, source_year)
        was_leap_year = (initial_timesteps == 8784)

        # Remap datetime index to target year
        df = remap_index_year(df, source_year, target_year)

        # Convert units
        df = convert_units(df, variable_name, units)

        # Save to Excel
        excel_path = save_to_excel(df, variable_name, target_year, output_path)

        # Create plot
        if create_plots and plot_frequency:
            plot_path = create_plot(
                df, variable_name, target_year, output_path,
                frequency=plot_frequency, location_dim_name=location_dim_name
            )
        else:
            plot_path = None

        results.append({
            'source_year': source_year,
            'target_year': target_year,
            'num_timesteps': len(df),
            'num_locations': len(df.columns),
            'was_leap_year': was_leap_year,
            'excel_path': excel_path,
            'plot_path': plot_path
        })
    
    # Close dataset
    ds.close()
    
    # Summary
    print("\n" + "=" * 70)
    print("PROCESSING COMPLETE - SUMMARY")
    print("=" * 70)
    print(f"Variable processed: {variable_name}")
    print(f"Original units: {original_units}")
    print(f"Years processed: {len(results)}")
    print(f"Output directory: {output_path}")
    
    if results:
        # Check if any years had Feb 29 removed
        leap_years = [r for r in results if r['was_leap_year']]
        if leap_years:
            print(f"\nLeap years processed (Feb 29 removed): {', '.join(str(r['source_year']) for r in leap_years)}")

        print("\nFiles created:")
        for result in results:
            leap_note = " [Leap year - Feb 29 removed]" if result['was_leap_year'] else ""
            print(f"\n  Target Year {result['target_year']} (from source {result['source_year']}){leap_note}:")
            print(f"    Timesteps: {result['num_timesteps']}")
            print(f"    Locations: {result['num_locations']}")
            print(f"    Excel: {result['excel_path']}")
            if result['plot_path']:
                print(f"    Plot:  {result['plot_path']}")
    
    print("\n" + "=" * 70)
    print("Script finished.")
    print("=" * 70)


# ==============================================================================
# --- MAIN SCRIPT EXECUTION ---
# ==============================================================================
if __name__ == "__main__":
    
    config = load_config()
    extract_cfg = config["extract"]
    
    process_reservoir_inflows(
        nc_file=extract_cfg["nc_file"],
        year_remapping=extract_cfg["year_remapping"],
        variable_name=extract_cfg.get("variable_name"),
        output_dir=extract_cfg["output_dir"],
        create_plots=extract_cfg["create_plots"],
        plot_frequency=extract_cfg["plot_frequency"]
    )
