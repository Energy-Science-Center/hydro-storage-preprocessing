"""
Scale reservoir inflow time series (hydrores.csv) so that the monthly natural inflow ENERGY
matches the inflow energy back-calculated from BFE statistics.

Only used for the 2025 calibration of the CentIv model, never for the climate scenarios
(2030, 2040, 2050). The reservoir inflows come from a climate-model run: even the climate year that best
matches 2025 is not the weather actually observed in 2025. To calibrate against the observed
year, the reservoir inflows of that climate year are scaled to the BFE statistics of 2025.

BFE target per calendar month m (GWh):
    I_m = storage generation_m - ETA * pump consumption_m + change in reservoir energy content_m
    (ogd35 monthly balance; ogd17 weekly reservoir content, interpolated to month ends)

Model inflow energy: inflow volume of each reservoir x its energy coefficient (kWh/m3), i.e. P/QT
summed along the downstream cascade of storage units (Dam / Pump-Open) active in the year.
Cascade RoR units pass the water on but add nothing (BFE books them as run-of-river).
Basins drained only by feeder pumps (pump-only units, not the lower basin of a pumped-storage pair)
are valued according to FEEDERS:
    net   (default) coefficient of the reservoir they pump into minus ETA x pump energy per m3
          (|Pmin_database| / Qpump / 3.6). Consistent with the BFE back-calculation, which
          subtracts ETA x all storage pumping, feeder pumps included.  [conversion C]
    gross coefficient of the reservoir they pump into                 [conversion B]
    none  zero                                                         [conversion A]

Method: one factor for all reservoirs, varying smoothly in time (mid-month values, linearly
interpolated per day, cyclic over the year), iterated until every month matches its target.
Reservoir names, order, metadata and units (m3/h) are unchanged.

Usage (from hydro_storage/):
    python scripts/scale_hydrores_to_bfe.py <hydrores_in.csv> <gens.csv> <hydrores_out.csv> <year> \
        <bfe_ogd35.csv> <bfe_ogd17.csv> [eta=0.78] [feeders=net|gross|none]
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

FIRST_VALUE_COL = 7          # 'timeSeries' column holds hour 1, followed by 8759 unnamed columns


def bfe_inflow_energy(year, ogd35, ogd17, eta):
    b = pd.read_csv(ogd35, na_values="NULL")
    b = b[b.Jahr == year].set_index("Monat").reindex(range(1, 13))
    w = pd.read_csv(ogd17, parse_dates=["Datum"]).set_index("Datum")["TotalCH_speicherinhalt_gwh"]
    ends = pd.date_range(f"{year - 1}-12-31", f"{year}-12-31", freq="ME") + pd.Timedelta(days=1)
    content = w.reindex(w.index.union(ends)).interpolate(method="time").reindex(ends).to_numpy()
    d_content = np.diff(content)
    gen, pump = b.Erzeugung_Speicherwerk_GWh.to_numpy(float), b.Verbrauch_Speicherpumpen_GWh.to_numpy(float)
    return gen - eta * pump + d_content, gen, pump, d_content


def energy_coefficients(gens_csv, year, reservoirs, feeders="net", eta=0.78):
    assert feeders in ("net", "gross", "none"), feeders
    g = pd.read_csv(gens_csv, low_memory=False)
    g = g[(g.HydroDetailCH == 1) & (g.start_year <= year) & (g["end_year (50yrNucl)"] >= year)]
    turb = g[(g["Qturbine (m3/s)"] > 0) & (g["P_gen_max in 2015 (MW)"] > 0) & g.idRes_up.notna()].copy()
    turb["kwh_m3"] = turb["P_gen_max in 2015 (MW)"] / turb["Qturbine (m3/s)"] / 3.6
    turb["counts"] = turb.SubType.isin(["Dam", "Pump-Open"])
    pumps = g[(g["Qpump (m3/s)"] > 0) & (g["Qturbine (m3/s)"].fillna(0) == 0) & g.idRes_low.notna() & g.idRes_up.notna()]
    pumps = pumps[~pumps.idRes_low.isin(turb.idRes_low.dropna())].copy()
    pumps["e_pump"] = pumps["Pmin_database (MW)"].abs() / pumps["Qpump (m3/s)"] / 3.6   # kWh used per m3 lifted
    cache = {}

    def coef(r, depth=0):
        if r in cache:
            return cache[r]
        if depth > 25:
            return 0.0
        us = turb[turb.idRes_up == r]
        if not us.empty:
            v = [(u.kwh_m3 if u.counts else 0.0) + (coef(u.idRes_low, depth + 1) if pd.notna(u.idRes_low) else 0.0)
                 for u in us.itertuples()]
            c = float(np.average(v, weights=us["Qturbine (m3/s)"]))
        elif feeders != "none" and not pumps[pumps.idRes_low == r].empty:
            ps = pumps[pumps.idRes_low == r]
            v = [coef(p.idRes_up, depth + 1) - (eta * p.e_pump if feeders == "net" else 0.0) for p in ps.itertuples()]
            c = max(float(np.average(v, weights=ps["Qpump (m3/s)"])), 0.0)
        else:
            c = 0.0
        cache[r] = c
        return c

    return np.array([coef(r) for r in reservoirs])


def daily_factors(knots, year):
    mids = np.array([(pd.Timestamp(year, m, 1) + (pd.Timestamp(year, m, 1) + pd.offsets.MonthEnd(0) - pd.Timestamp(year, m, 1)) / 2).dayofyear - 1
                     for m in range(1, 13)], dtype=float)
    x = np.concatenate([mids - 365, mids, mids + 365])
    return np.interp(np.arange(365) + 0.5, x, np.concatenate([knots, knots, knots]))


def main(h_in, gens_csv, h_out, year, ogd35, ogd17, eta=0.78, feeders="net"):
    h = pd.read_csv(h_in, low_memory=False)
    h = h[h.year == year]
    vals = h.iloc[:, FIRST_VALUE_COL:].to_numpy(float)                 # reservoirs x 8760, m3/h
    assert vals.shape[1] == 8760, vals.shape
    coef = energy_coefficients(gens_csv, year, h.resname, feeders, eta)
    print(f"Feeder basins: {feeders}")
    month = pd.date_range(f"{year}-01-01", periods=8760, freq="h").month.to_numpy()
    e_hour = (vals * coef[:, None]).sum(0) / 1e6                        # GWh per hour
    base = np.bincount(month, weights=e_hour, minlength=13)[1:]

    target, gen, pump, d_content = bfe_inflow_energy(year, ogd35, ogd17, eta)
    knots = target / base
    for it in range(500):
        f_hour = np.repeat(daily_factors(knots, year), 24)
        e = np.bincount(month, weights=e_hour * f_hour, minlength=13)[1:]
        if np.abs(e / target - 1).max() < 1e-9:
            break
        knots = knots * target / e
    print(f"Converged after {it} iterations; max monthly error {np.abs(e / target - 1).max():.1e}")

    out = h.copy()
    out.iloc[:, FIRST_VALUE_COL:] = vals * f_hour[None, :]
    Path(h_out).parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(h_out, index=False)

    rep = pd.DataFrame({"Month": range(1, 13), "BFE_storage_gen_GWh": gen, "BFE_pumping_GWh": pump,
                        "BFE_content_change_GWh": d_content, f"BFE_inflow_energy_GWh(eta={eta})": target,
                        "model_inflow_energy_unscaled_GWh": base, "model_inflow_energy_scaled_GWh": e,
                        "mid_month_factor": knots,
                        "mean_daily_factor": pd.Series(daily_factors(knots, year), index=pd.date_range(f"{year}-01-01", periods=365)).groupby(lambda d: d.month).mean().values})
    rep.loc["Year"] = rep.sum(numeric_only=True)
    rep.loc["Year", ["Month", "mid_month_factor", "mean_daily_factor"]] = np.nan
    rep_path = Path(h_out).with_name("scaling_factors_and_monthly_inflow_energy.csv")
    rep.to_csv(rep_path, index=False)
    pd.Series(daily_factors(knots, year), index=pd.date_range(f"{year}-01-01", periods=365), name="factor").to_csv(
        Path(h_out).with_name("daily_scaling_factor.csv"))
    pd.DataFrame({"resid": h.resid.values, "resname": h.resname.values, f"kWh_per_m3(feeders={feeders},eta={eta})": coef.round(4),
                  "annual_inflow_unscaled_Mm3": vals.sum(1) / 1e6, "annual_inflow_scaled_Mm3": (vals * f_hour[None, :]).sum(1) / 1e6}
                 ).to_csv(Path(h_out).with_name("inflow_energy_coefficients_kwh_per_m3.csv"), index=False)
    print(rep.round(2).to_string())
    print(f"Reservoirs with energy coefficient > 0: {(coef > 0).sum()} of {len(coef)}")
    print(f"Wrote {h_out} and {rep_path}")


if __name__ == "__main__":
    if len(sys.argv) < 7:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5], sys.argv[6],
         float(sys.argv[7]) if len(sys.argv) > 7 else 0.78, sys.argv[8] if len(sys.argv) > 8 else "net")
