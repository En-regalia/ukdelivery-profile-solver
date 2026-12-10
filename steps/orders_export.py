"""Orders list with the new delivery depot: the input orders file given back to the customer, every row and
column as it came in, with the depot (and day) each order goes to under a finished run's plan.

Run it after a run has finished, from the app (Results > Orders with new depot) or the terminal:
    python main.py orders <run folder> [--orders <orders csv>] [--plan-source sweep|anneal]

The new depot and day follow exactly the planning estimate's "after" rule (planning_estimate.simulate):
- New delivery depot: the depot whose plan (Sweep or Anneal workbook, Districts sheet) holds the order's
  postcode district. Districts in no plan, and the plan's outliers, go to "Pallet network".
- New delivery day: the order's weekday kept if the district's new pattern has it, else the nearest
  pattern day (map_days), in the same week; New delivery date is that day's date.
The planning estimate also sends some orders to the pallet network when a depot-day is over its route cap or
fleet, but only for the sample weeks it simulates and by district, so that is not in this list (see Notes).

Every input row stays in the list: cancelled orders, weekend orders and orders that went by pallet network
before (vehicleName = "Pallet Network Vehicle") included; the Note column says when one is not planned.
With staged closures, "Depot after stage 1" comes from the run's <DEPOT_OUT>_stage1.csv (Assignment folder).

Outputs, in <run folder>/Orders_export/:
    Orders_new_depot_<stamp>.csv            the orders file + the new columns at the end
    Orders_new_depot_<stamp>_summary.xlsx   orders and kg from each current depot to each new depot, by day
"""
import argparse
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

def read_run_info(run):
    info = {}
    f = Path(run) / "run_info.txt"
    if f.is_file():
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                info[k.strip()] = v.strip()
    return info


def run_orders_file(run):
    """The orders file the run used (run_info.txt), else CONSOLIDATED_PATH; None if neither is a file."""
    info = read_run_info(run)
    for value in (info.get("Orders data"), info.get("Source data")):
        if value and Path(value).is_file():
            return Path(value)
    from common.run_info import consolidated_path
    p = consolidated_path()
    return p if p and p.is_file() else None


def plan_folder(run, plan_source):
    folder = Path(run) / ("Sweep" if plan_source == "sweep" else "Anneal")
    if not folder.is_dir():
        raise SystemExit(f"No {folder.name} folder in {run}: is this a finished run folder?")
    return folder


def plan_source_files(folder, plan_source):
    """The plan workbooks directly in the folder, else the newest Run_<stamp> subfolder that has them."""
    from steps.planning_estimate import PLAN_GLOB

    def keep(f):
        return not f.name.startswith("~$") and (plan_source == "sweep") == ("_Regional_Sweep_" in f.name)
    if any(keep(f) for f in folder.glob(PLAN_GLOB)):
        return folder
    subs = sorted((d for d in folder.glob("Run_*") if d.is_dir() and any(keep(f) for f in d.glob(PLAN_GLOB))),
                  key=lambda d: d.stat().st_mtime)
    if not subs:
        raise SystemExit(f"No {plan_source} plan workbooks ({PLAN_GLOB}) in {folder}")
    return subs[-1]


def stage1_depots(run):
    """district -> depot after stage 1, from the run's <DEPOT_OUT>_stage1.csv; {} without staged closures."""
    files = sorted(Path(run).rglob("*_stage1.csv"), key=lambda f: f.stat().st_mtime)
    if not files:
        return {}
    h = pd.read_csv(files[-1], dtype=str, keep_default_na=False, encoding="utf-8-sig")
    if "Postcode Area" not in h or "Depot" not in h:
        print(f"Note: {files[-1].name} has no Postcode Area / Depot columns, so no stage 1 depot")
        return {}
    print(f"Stage 1 depots from: {files[-1].name}")
    return dict(zip(h["Postcode Area"].str.strip().str.upper(), h["Depot"].str.strip()))


def new_depot_and_day(orders_path, plans, stage1=None):
    """The orders file (all rows, all columns, as text) with the new depot and day columns at the end."""
    from common.matrix_common import DAYS, map_days
    from steps import planning_estimate as pe

    raw = pd.read_csv(orders_path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    if raw.shape[1] <= max(pe.DATE_COL, pe.TEAM_COL, pe.AREA_COL):
        raise SystemExit(f"{Path(orders_path).name} has {raw.shape[1]} columns: not the raw orders layout "
                         f"(date in column I, team in Y, postcode district in AN)")
    cols = {c.strip(): c for c in raw.columns}
    date = pd.to_datetime(raw.iloc[:, pe.DATE_COL].str.strip(), format="%Y%m%d", errors="coerce")
    team = raw.iloc[:, pe.TEAM_COL].str.strip()
    area = raw.iloc[:, pe.AREA_COL].str.strip()
    state = raw[cols[pe.STATE_NAME]].str.strip() if pe.STATE_NAME in cols else pd.Series("", index=raw.index)

    area_dep = pe.area_depots(plans)
    current = team.map(pe.DEPOT_CODES).fillna("")
    day_now = date.dt.day_name().fillna("")
    new_depot, new_day, notes = [], [], []
    cache = {}
    for a, d, st in zip(area, day_now, state):
        dep = area_dep.get(a.upper(), area_dep.get(a))
        note = ""
        if dep is None:
            dep, nd = pe.PALLET, ""
            note = "blank postcode district" if not a else "district in no depot's plan: pallet network"
        else:
            new, pallet_areas = plans[dep]
            key = a if a in new or a in pallet_areas else a.upper()
            if key in pallet_areas or key not in new:
                dep, nd, note = pe.PALLET, "", "outlier in the plan: pallet network"
            elif d not in DAYS:
                nd = ""
                note = "no readable date" if not d else "weekend order: not in the day plan"
            else:
                pattern = tuple(new[key])
                if (d, pattern) not in cache:
                    cache[(d, pattern)] = map_days([d], list(pattern))[d]
                nd = cache[(d, pattern)]
        if st in pe.CANCELLED_STATES:
            note = "cancelled: not in the planning estimate" + (f"; {note}" if note else "")
        new_depot.append(dep)
        new_day.append(nd)
        notes.append(note)

    out = raw.copy()
    new_day = pd.Series(new_day, index=raw.index)
    monday = date - pd.to_timedelta(date.dt.weekday, unit="D")
    offset = new_day.map(lambda x: DAYS.index(x) if x in DAYS else None)
    new_date = [(m + timedelta(days=int(o))).strftime("%Y%m%d") if pd.notna(m) and o is not None and pd.notna(o)
                else "" for m, o in zip(monday, offset)]
    out["Current depot"] = current
    if stage1:
        out["Depot after stage 1"] = [stage1.get(a.upper(), "") for a in area]
    out["New delivery depot"] = new_depot
    out["Depot changed"] = ["Yes" if c and n != c else "" for c, n in zip(current, new_depot)]
    out["Delivery day now"] = day_now
    out["New delivery day"] = new_day
    out["New delivery date"] = new_date
    out["Day changed"] = ["Yes" if n and n != d else "" for d, n in zip(day_now, new_day)]
    out["Plan note"] = notes
    return out, {"kg": pe.num(raw.iloc[:, pe.KG_COL]), "state": state}


def summary_tables(out, extra):
    from common.matrix_common import DAYS
    from steps.planning_estimate import CANCELLED_STATES
    o = out.assign(KG=extra["kg"])[~extra["state"].isin(CANCELLED_STATES)]
    moves = (o.groupby(["Current depot", "New delivery depot"]).agg(Orders=("KG", "size"), KG=("KG", "sum"))
             .reset_index())
    moves["KG"] = moves["KG"].round(0)
    days = (o[o["New delivery day"] != ""].pivot_table(index="New delivery depot", columns="New delivery day",
                                                       values="KG", aggfunc="sum", fill_value=0))
    days = days[[d for d in DAYS if d in days.columns]].round(0).reset_index()
    return moves, days


def export(run, orders=None, plan_source="sweep", out_dir=None):
    """Write the orders list with the new depot for a finished run. Returns the CSV path."""
    run = Path(run)
    if not run.is_dir():
        raise SystemExit(f"Run folder not found: {run}")
    # planning_estimate reads its output folders at import; point them at this run (nothing is written there)
    for key, sub in (("A_OUTPUT_DIR", "Anneal"), ("S_OUTPUT_DIR", "Sweep"), ("P_OUTPUT_DIR", "Plan")):
        os.environ[key] = str(run / sub)
    from steps import planning_estimate as pe

    orders = Path(orders) if orders else run_orders_file(run)
    if not orders or not orders.is_file():
        raise SystemExit(f"Orders file not found ({orders}). Pass --orders <file>, or set CONSOLIDATED_PATH in .env.")
    source = plan_source_files(plan_folder(run, plan_source), plan_source)
    print(f"Run folder: {run}\nOrders: {orders}\nPlan: {plan_source} ({source})")
    plans = pe.load_plan(source)
    stage1 = stage1_depots(run)
    out, extra = new_depot_and_day(orders, plans, stage1)

    out_dir = Path(out_dir) if out_dir else run / "Orders_export"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%m-%d_%H-%M-%S")
    csv = out_dir / f"Orders_new_depot_{stamp}.csv"
    out.to_csv(csv, index=False, encoding="utf-8-sig")

    moves, days = summary_tables(out, extra)
    notes = pd.DataFrame({"Notes": [
        f"Run: {run.name}", f"Orders file: {orders}", f"Plan: {plan_source} ({source.name})",
        f"Rows: {len(out):,} (every row of the orders file, same columns, new columns at the end)",
        "New delivery depot: the depot whose plan holds the order's postcode district; districts in no plan "
        "and plan outliers: Pallet network.",
        "New delivery day: the order's weekday if the district's new pattern has it, else the nearest pattern "
        "day in the same week (as in the planning estimate). New delivery date is that day's date.",
        "Not in this list: orders the planning estimate sends to the pallet network on a sample week because a "
        "depot-day is over its route cap or fleet (Overflow sheet of the planning estimate).",
        "Tables leave out cancelled orders (they are in the list, with a note).",
    ] + (["Depot after stage 1: from the run's stage 1 depot file"] if stage1 else [])})
    xlsx = out_dir / f"Orders_new_depot_{stamp}_summary.xlsx"
    with pd.ExcelWriter(xlsx) as xl:
        moves.to_excel(xl, sheet_name="Depot moves", index=False)
        days.to_excel(xl, sheet_name="New depot kg by day", index=False)
        notes.to_excel(xl, sheet_name="Notes", index=False)

    n = len(out)
    changed = (out["Depot changed"] == "Yes").sum()
    pallet = (out["New delivery depot"] == pe.PALLET).sum()
    print(f"\nOrders: {n:,}; new depot differs from today: {changed:,}; pallet network: {pallet:,}; "
          f"day changed: {(out['Day changed'] == 'Yes').sum():,}")
    print(moves.to_string(index=False))
    print(f"\nSaved: {csv}\nSaved: {xlsx}")
    return csv


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("run")
    p.add_argument("--orders")
    p.add_argument("--plan-source", choices=["sweep", "anneal"], default="sweep")
    p.add_argument("--out")
    a = p.parse_args(argv)
    export(a.run, a.orders, a.plan_source, a.out)


if __name__ == "__main__":
    main()
