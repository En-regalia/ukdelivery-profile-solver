"""Reduction comparison: a reduced-volume run against a baseline (full-volume) run.

Reads the planning estimate workbook (Example_weeks_<stamp>.xlsx) of each run and writes
Reduction_comparison_<stamp>.xlsx:
  Summary  per depot and in total: weekly kg, orders, route km, pallet-network kg, average
           vehicles per day and the busiest day's vehicles (all, HGV, 26t, van)
  By day   per depot and weekday: kg, orders, route km and vehicles
Each figure is Baseline / Reduced / Change / % change, averaged per week over the example weeks
(the weeks both runs share, if any). Figures are the "after" plan (new depots and days).
Without a baseline, only the Reduced column is filled.

reduced_run.py calls it as its last step. On its own:
    python reduction_compare.py <reduced run folder or Example_weeks xlsx> [--baseline <folder or xlsx>]
Baseline default: the newest Example_weeks_*.xlsx under RUN_OUTPUT_DIR, else P_OUTPUT_DIR (.env).
"""
import argparse
import os
from datetime import datetime
from pathlib import Path

import pandas as pd

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
PLAN_FILE = "Example_weeks_*.xlsx"
TOTAL = "All depots"


def clean(text):
    return (text or "").strip().strip('"').strip("'")


def find_plan_workbook(path):
    """Newest Example_weeks_*.xlsx at path (the file itself, or anywhere under the folder), or None."""
    if not path:
        return None
    p = Path(clean(str(path)))
    if p.is_file():
        return p if p.suffix.lower() == ".xlsx" else None
    if not p.is_dir():
        return None
    files = [f for f in p.rglob(PLAN_FILE) if not f.name.startswith("~$")]
    return max(files, key=lambda f: f.stat().st_mtime) if files else None


def default_baseline(env=None):
    """Newest planning workbook under RUN_OUTPUT_DIR, else P_OUTPUT_DIR (values from env, default os.environ)."""
    env = os.environ if env is None else env
    for key in ("RUN_OUTPUT_DIR", "P_OUTPUT_DIR"):
        f = find_plan_workbook(clean(env.get(key)))
        if f:
            return f
    return None


def read_run(xlsx):
    """Per week, depot and day: kg, vehicles by type, orders, route km, pallet-network kg."""
    daily = pd.read_excel(xlsx, sheet_name="Daily")
    routes = pd.read_excel(xlsx, sheet_name="Routes")
    d = daily[["Week", "Depot", "Day"]].copy()
    d["KG"] = daily["KG after"]
    d["Vehicles"] = daily["Vehicles after"]
    for t, col in (("HGV", "HGVs after"), ("26t", "26t after"), ("Van", "Vans after")):
        d[f"{t} vehicles"] = daily[col] if col in daily else 0
    d["Pallet network KG"] = daily.get("Pallet network KG", 0)
    veh = routes[routes["Route"].astype(str) != "Pallet Network"]
    per = (veh.groupby(["Week", "Depot", "Day"])
           .agg(Orders=("Drops", "sum"), **{"Route km": ("Route km", "sum")}).reset_index())
    d = d.merge(per, on=["Week", "Depot", "Day"], how="left").fillna({"Orders": 0, "Route km": 0})
    return d


def weekly(d, weeks):
    """Average per week over the given weeks: depot x day table plus an all-depots total."""
    d = d[d["Week"].isin(weeks)]
    n = max(len(weeks), 1)
    cols = ["KG", "Vehicles", "HGV vehicles", "26t vehicles", "Van vehicles", "Pallet network KG",
            "Orders", "Route km"]
    by = d.groupby(["Depot", "Day"])[cols].sum() / n
    tot = d.groupby("Day")[cols].sum() / n
    tot.index = pd.MultiIndex.from_product([[TOTAL], tot.index], names=["Depot", "Day"])
    return pd.concat([by, tot])


def summary_figures(t):
    """Depot -> {metric: value} from a depot x day table."""
    out = {}
    for depot, g in t.groupby(level="Depot"):
        g = g.droplevel("Depot").reindex(DAYS).fillna(0)
        out[depot] = {
            "KG per week": g["KG"].sum(),
            "Orders per week (on vehicles)": g["Orders"].sum(),
            "Route km per week": g["Route km"].sum(),
            "Pallet network KG per week": g["Pallet network KG"].sum(),
            "Vehicles per day (average)": g["Vehicles"].mean(),
            "Vehicles on the busiest day": g["Vehicles"].max(),
            "HGVs on the busiest day": g["HGV vehicles"].max(),
            "26t on the busiest day": g["26t vehicles"].max(),
            "Vans on the busiest day": g["Van vehicles"].max(),
        }
    return out


def change_cols(base, red):
    if base is None or pd.isna(base):
        return None, None
    ch = red - base
    return ch, (round(100 * ch / base, 1) if base else None)


def compare(reduced_xlsx, baseline_xlsx, out_dir, stamp=None):
    """Write Reduction_comparison_<stamp>.xlsx in out_dir. Returns its path."""
    stamp = stamp or datetime.now().strftime("%m-%d_%H-%M")
    summary, by_day, notes = comparison_tables(reduced_xlsx, baseline_xlsx)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"Reduction_comparison_{stamp}.xlsx"
    with pd.ExcelWriter(out) as xl:
        summary.to_excel(xl, sheet_name="Summary", index=False)
        by_day.to_excel(xl, sheet_name="By day", index=False)
        notes.to_excel(xl, sheet_name="Notes", index=False)
    return out


def comparison_tables(reduced_xlsx, baseline_xlsx):
    """(Summary, By day, Notes) tables: the comparison without writing it (the app shows these)."""
    red = read_run(reduced_xlsx)
    base = read_run(baseline_xlsx) if baseline_xlsx else None
    red_weeks = sorted(red["Week"].unique())
    if base is not None:
        common = sorted(set(red_weeks) & set(base["Week"].unique()))
        base_weeks = common or sorted(base["Week"].unique())
        red_weeks = common or red_weeks
        weeks_note = (f"Weeks both runs share: {', '.join(map(str, common))}" if common else
                      f"No shared weeks: baseline {', '.join(map(str, base_weeks))}; "
                      f"reduced {', '.join(map(str, red_weeks))}")
    else:
        weeks_note = f"Reduced run weeks: {', '.join(map(str, red_weeks))}"
    t_red = weekly(red, red_weeks)
    t_base = weekly(base, base_weeks) if base is not None else None

    s_red = summary_figures(t_red)
    s_base = summary_figures(t_base) if t_base is not None else {}
    depots = sorted(set(s_red) | set(s_base), key=lambda d: (d == TOTAL, d))
    rows = []
    for depot in depots:
        for metric in next(iter(s_red.values())):
            b = s_base.get(depot, {}).get(metric) if s_base else None
            r = s_red.get(depot, {}).get(metric, 0.0)
            ch, pct = change_cols(b, r)
            rows.append({"Depot": depot, "Measure": metric,
                         "Baseline": None if b is None else round(b, 1), "Reduced": round(r, 1),
                         "Change": None if ch is None else round(ch, 1), "% change": pct})
    summary = pd.DataFrame(rows)

    day_rows = []
    measures = [("KG", "KG"), ("Orders", "Orders (on vehicles)"), ("Route km", "Route km"),
                ("Vehicles", "Vehicles")]
    for depot in depots:
        for day in DAYS:
            for col, label in measures:
                r = t_red[col].get((depot, day), 0.0)
                b = t_base[col].get((depot, day), 0.0) if t_base is not None else None
                ch, pct = change_cols(b, r)
                day_rows.append({"Depot": depot, "Day": day, "Measure": label,
                                 "Baseline": None if b is None else round(b, 1), "Reduced": round(r, 1),
                                 "Change": None if ch is None else round(ch, 1), "% change": pct})
    by_day = pd.DataFrame(day_rows)

    notes = pd.DataFrame([
        ("Reduced run", str(reduced_xlsx)),
        ("Baseline run", str(baseline_xlsx) if baseline_xlsx else
         "none found: reduced figures only (give one with --baseline)"),
        ("Weeks", weeks_note),
        ("Basis", "Average per week over those weeks, 'after' plan (new depots and days), from the planning "
                  "estimate's Daily and Routes sheets. Orders = drops on vehicles (pallet network not counted). "
                  "Busiest day = the weekday with the most vehicles on average."),
    ], columns=["Item", "Value"])
    return summary, by_day, notes


def main(argv=None):
    from dotenv import load_dotenv
    load_dotenv()
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("reduced", help="reduced run folder, or its Example_weeks_*.xlsx")
    p.add_argument("--baseline", help="baseline run folder, or its Example_weeks_*.xlsx "
                                      "(default: newest under RUN_OUTPUT_DIR, else P_OUTPUT_DIR)")
    p.add_argument("--out", help="folder for the comparison (default: the reduced run folder)")
    a = p.parse_args(argv)
    red = find_plan_workbook(a.reduced)
    if not red:
        raise SystemExit(f"No {PLAN_FILE} found at {a.reduced}")
    base = find_plan_workbook(a.baseline) if a.baseline else default_baseline()
    if a.baseline and not base:
        raise SystemExit(f"No {PLAN_FILE} found at baseline {a.baseline}")
    out_dir = a.out or (Path(a.reduced) if Path(a.reduced).is_dir() else Path(a.reduced).parent)
    out = compare(red, base, out_dir)
    print(f"Baseline: {base or 'none (reduced figures only)'}")
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
