"""
Manual corrections to Swiss hydro generator parameters.

A corrections file is a CSV with one row per changed value:

    Gen_ID, start_year, column, old_value, new_value, source

Each row must match exactly one generator (Gen_ID + start_year, since some units
are split into several time periods). A correction is only applied if the current
value equals old_value, so a changed source database is reported instead of being
silently overwritten.

Used by Step 3 (gens.csv) and Step 4 (gens sheet of the output database), so both
outputs carry the same corrected values.
"""

import math

import pandas as pd

REQUIRED_COLUMNS = {"Gen_ID", "start_year", "column", "old_value", "new_value"}


def load_corrections(path: str | None) -> pd.DataFrame | None:
    """Load the corrections CSV, or return None if no file is configured."""
    if not path:
        return None
    # Read values as text so integers (e.g. years) are not turned into floats
    df = pd.read_csv(path, dtype={"old_value": str, "new_value": str})
    missing = REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(f"Corrections file '{path}' is missing columns: {sorted(missing)}")
    print(f"  ✓ Loaded {len(df)} hydro generator correction(s) from '{path}'")
    return df


def _parse(value):
    """Numbers come back as int when written without a decimal point (e.g. years), else float."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return value
    if f.is_integer() and "." not in str(value) and "e" not in str(value).lower():
        return int(f)
    return f


def _equal(a, b) -> bool:
    a, b = _parse(a), _parse(b)
    a = float(a) if isinstance(a, int) else a
    b = float(b) if isinstance(b, int) else b
    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) or math.isnan(b):
            return math.isnan(a) and math.isnan(b)
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    return str(a) == str(b)


def _label(c) -> str:
    return f"{c.Gen_ID} (start {int(c.start_year)}) '{c.column}'"


def apply_to_dataframe(df: pd.DataFrame, corrections: pd.DataFrame) -> int:
    """Apply corrections in place to a gens DataFrame. Returns the number applied."""
    applied = 0
    for _, c in corrections.iterrows():
        if c.column not in df.columns:
            print(f"    ⚠ {_label(c)}: column not found — skipped")
            continue
        mask = (df["Gen_ID"] == c.Gen_ID) & (df["start_year"] == c.start_year)
        if mask.sum() != 1:
            print(f"    ⚠ {_label(c)}: matches {int(mask.sum())} rows (expected 1) — skipped")
            continue
        current = df.loc[mask, c.column].item()
        if not _equal(current, c.old_value):
            print(f"    ⚠ {_label(c)}: current value {current!r} != expected old value {c.old_value!r} — skipped")
            continue
        df.loc[mask, c.column] = _parse(c.new_value)
        print(f"    ✓ {_label(c)}: {current} → {c.new_value}")
        applied += 1
    return applied


def apply_to_worksheet(ws, corrections: pd.DataFrame) -> int:
    """Apply corrections in place to an openpyxl 'gens' worksheet (header in row 1)."""
    header = [cell.value for cell in ws[1]]
    col = {h: i + 1 for i, h in enumerate(header) if h is not None}
    for needed in ("Gen_ID", "start_year"):
        if needed not in col:
            raise KeyError(f"Column '{needed}' not found in the gens sheet header")

    rows = {}
    for r in range(2, ws.max_row + 1):
        gid = ws.cell(row=r, column=col["Gen_ID"]).value
        sy = ws.cell(row=r, column=col["start_year"]).value
        try:
            rows.setdefault((gid, int(sy)), []).append(r)
        except (TypeError, ValueError):
            continue

    applied = 0
    for _, c in corrections.iterrows():
        if c.column not in col:
            print(f"    ⚠ {_label(c)}: column not found in gens sheet — skipped")
            continue
        matches = rows.get((c.Gen_ID, int(c.start_year)), [])
        if len(matches) != 1:
            print(f"    ⚠ {_label(c)}: matches {len(matches)} rows in gens sheet (expected 1) — skipped")
            continue
        cell = ws.cell(row=matches[0], column=col[c.column])
        if not _equal(cell.value, c.old_value):
            print(f"    ⚠ {_label(c)}: cell {cell.coordinate} = {cell.value!r} != expected old value {c.old_value!r} — skipped")
            continue
        old = cell.value
        cell.value = _parse(c.new_value)
        print(f"    ✓ {_label(c)} [{cell.coordinate}]: {old} → {c.new_value}")
        applied += 1
    return applied
