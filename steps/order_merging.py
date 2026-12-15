"""Order merging: what fewer delivery days do to order sizes, drops and vehicle fill.

With fewer delivery days, a customer can only receive on their postcode area's planned days, so orders
they would have placed for other days arrive together. This step puts a number on that, on a run's plan.
It changes nothing in the plan or the packing (planning_estimate.simulate() is used as it is).

For the same sample weeks as the planning estimate (pick_weeks), every weekday order is run twice on the
"after" plan:
  Orders as placed  every order is its own drop, on its area's planned day (the planning estimate's rule,
                    map_days: the nearest planned day, the earlier one on a tie).
  Orders merged     the same, then the orders of one customer that land on the same depot and day are
                    merged into one order: one drop, its weight added up, and its pallets built together,
                    so part pallets are combined. A merged order never grows past one 18t truck
                    ([vehicles] HGV); the next order then starts a new one.
Both sides use the same plan, packing, fleet, route caps and fill pass, so the difference is the merging.

Pallets: each order takes whole pallet spaces on a vehicle (a part pallet still takes a space), on both
sides. A merged order's spaces are its pallets added up and then rounded up. ([merging] whole_pallets =
false keeps part pallets as fractions, as the planning estimate does.) [merging] pallet_rule:
  "recorded" (default)  the orders file's pallets
  "kg"                  pallets worked out from weight, kg / kg_per_pallet (for data that records a whole
                        pallet for every order however small)

A customer is the delivery postcode plus the [merging] customer_columns found in the orders file (by
header name, e.g. dropoffContactName). A column that is not in the file is left out, and the run says so.
Orders in areas no plan holds go by pallet network on both sides and are not merged. Pallet network
orders (vehicleName "Pallet Network Vehicle") are treated as in the planning estimate: the after plan may
put them on vehicles, so they are merged like any other order.

Assumptions (also on the Notes sheet): customers do not order more because deliveries are bigger, and
waiting for (or receiving early on) the area's planned day is acceptable to them.

Run, for example:
  python main.py merging --plan "C:/.../Run_12-01_10-00/Sweep" --matrix built
Output: R_OUTPUT_DIR/Run_<stamp>/Order_merging_<stamp>.xlsx (or --out), with run_info.txt.
"""
import argparse
import math
import os
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # project root: common/, steps/, settings.py

PLACED = "Orders as placed"
MERGED = "Orders merged"
SIDES = [PLACED, MERGED]
ALL = "All depots"
DAYS_PER_WEEK = 5


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--plan", required=True, help="plan folder of a run (its Sweep or Anneal folder) or one plan file")
    p.add_argument("--orders", help="orders CSV (default: CONSOLIDATED_PATH in .env)")
    p.add_argument("--matrix", default="built",
                   help='"built" (MATRIX_OUT), "current" (MATRIX_CURRENT) or a path: the one the run used')
    p.add_argument("--out", help="output folder (default: R_OUTPUT_DIR in .env, else P_OUTPUT_DIR)")
    return p.parse_args(argv)


def merging_settings(SETTINGS):
    m = SETTINGS.get("merging", {})
    rule = str(m.get("pallet_rule", "recorded")).strip().lower()
    if rule not in ("recorded", "kg"):
        raise SystemExit(f'[merging] pallet_rule must be "recorded" or "kg", not {rule!r}')
    return {"customer_columns": [str(c).strip() for c in m.get("customer_columns", ["dropoffContactName"])
                                 if str(c).strip()],
            "pallet_rule": rule,
            "kg_per_pallet": float(m.get("kg_per_pallet", 500) or 500),
            "whole_pallets": bool(m.get("whole_pallets", True))}


WHOLE = True     # [merging] whole_pallets, set in main()


def spaces(pal_raw):
    """Pallet spaces an order takes: its pallets rounded up (0 stays 0). With whole_pallets = false,
    its pallets as they are (part pallets count as fractions, as in the planning estimate)."""
    if not WHOLE:
        return float(pal_raw)
    return float(math.ceil(pal_raw - 1e-9)) if pal_raw > 1e-9 else 0.0


# ---- The two sides -------------------------------------------------------------------------------
def placed_orders(weekday, cfg, cust_cols):
    """Orders as placed: pallet spaces per order, and the customer key."""
    o = weekday.copy()
    o["pal_raw"] = (o["kg"] / cfg["kg_per_pallet"]) if cfg["pallet_rule"] == "kg" else o["pal"].astype(float)
    o["pal"] = o["pal_raw"].map(spaces)
    key = o["postcode"].astype(str) if "postcode" in o else o["stop"].astype(str)
    key = key.where(key.str.len() > 0, o["stop"].astype(str))          # no postcode: its stop
    for c in cust_cols:
        key = key + "|" + o[c].astype(str).str.casefold()
    o["customer"] = key
    o["merged_from"] = 1
    return o


def merge_orders(placed, pe, plans, cap_kg, cap_pal):
    """Orders merged: one customer's orders on the same depot and planned day become one order (in date
    order), never past one 18t of weight or pallet spaces. Returns (orders, merge rows for the sheet)."""
    import pandas as pd
    DAYS = pe.DAYS
    area_dep = pe.area_depots(plans)
    o = placed.copy()
    o["new_depot"] = [area_dep.get(a, pe.PALLET) for a in o["area"]]
    caches = {d: {} for d in plans}
    o["new_day"] = [pe.PALLET if nd == pe.PALLET else pe.target_day(r, plans[nd][0], plans[nd][1], caches[nd])
                    for nd, (_, r) in zip(o["new_depot"], o.iterrows())]
    keep = o[o["new_day"] == pe.PALLET]                 # areas in no plan: pallet network, not merged
    rest = o[o["new_day"] != pe.PALLET].sort_values(["date"], kind="stable")
    out, rows = [], []
    for (depot, day, cust, stop), g in rest.groupby(["new_depot", "new_day", "customer", "stop"], sort=False):
        if len(g) == 1:
            out.append(g.iloc[0].to_dict())
            continue
        groups, cur = [], None
        for _, r in g.iterrows():
            if cur is not None and (cur["kg"] + r["kg"] <= cap_kg
                                    and spaces(cur["pal_raw"] + r["pal_raw"]) <= cap_pal):
                cur["kg"] += r["kg"]
                cur["pal_raw"] += r["pal_raw"]
                cur["merged_from"] += 1
                cur["spaces_before"] += r["pal"]
                cur["days"].add(r["day"])
                cur["pallet_net"] = bool(cur.get("pallet_net", False)) and bool(r.get("pallet_net", False))
            else:
                cur = r.to_dict()
                cur["days"] = {r["day"]}
                cur["spaces_before"] = r["pal"]
                groups.append(cur)
        for m in groups:
            # the merged order is delivered on the planned day: its day and date move there
            m["date"] = m["date"] + pd.Timedelta(days=DAYS.index(day) - DAYS.index(m["day"]))
            m["day"] = day
            m["pal"] = spaces(m["pal_raw"])
            if m["merged_from"] > 1:
                rows.append({"Depot": depot, "Day": day, "Postcode": m.get("postcode", ""),
                             "District": m["area"], "Orders combined": m["merged_from"],
                             "Ordered for": ", ".join(d[:3] for d in DAYS if d in m["days"]),
                             "KG": round(m["kg"], 1), "Pallets": round(m["pal_raw"], 2),
                             "Pallet spaces as placed": int(m["spaces_before"]), "Pallet spaces merged": m["pal"]})
            m.pop("days", None)
            m.pop("spaces_before", None)
            out.append(m)
    merged = pd.concat([pd.DataFrame(out), keep], ignore_index=True) if out else keep.copy()
    merged = merged.drop(columns=["new_depot", "new_day"])
    return merged, rows


# ---- Measures ------------------------------------------------------------------------------------
def week_rows(side, wk, band, res, pe):
    """One row per depot (and all depots) for one week and side: weekly totals."""
    import pandas as pd
    V = pd.DataFrame([v for v in res["Vehicles"] if v["Plan"] == "After"])
    D = pd.DataFrame(res["Daily"])
    O = res["Orders"][0]
    on_plan = O[O["new_day"] != pe.PALLET]
    depots = sorted(set(D["Depot"]) if len(D) else set())
    rows = []
    for depot in [ALL] + depots:
        v = V if depot == ALL or V.empty else V[V["Depot"] == depot]
        d = D if depot == ALL else D[D["Depot"] == depot]
        o = on_plan if depot == ALL else on_plan[on_plan["new_depot"] == depot]
        if d.empty:
            continue
        if v.empty:
            peak = 0
        elif depot == ALL:      # vehicles do not move between depots: sum of each depot's busiest day
            peak = int(v.groupby(["Depot", "Day"]).size().groupby("Depot").max().sum())
        else:
            peak = int(v.groupby("Day").size().max())
        fill = v["Fill %"] if len(v) else pd.Series(dtype=float)
        part = (o["pal_raw"] % 1 > 1e-6) & (o["pal_raw"] > 1e-9)
        overflow = (d["Over route cap after KG"].sum() + d["Over fleet after KG"].sum()
                    + d.get("Fill target after KG", pd.Series(0)).sum())
        rows.append({
            "Side": side, "Band": band, "Week": wk, "Depot": depot,
            "Orders": len(o),
            "Customers": o["customer"].nunique(),
            "Drops": int(v["Drops"].sum()) if len(v) else 0,
            "Routes": len(v),
            "Vehicles needed": peak,
            "Route km": round(float(v["Route km"].sum()), 1) if len(v) else 0.0,
            "KG on vehicles": round(float(v["KG"].sum())) if len(v) else 0,
            "Pallet spaces": round(float(v["Pallets"].sum()), 1) if len(v) else 0.0,
            "Part pallets": int(part.sum()),
            "Vehicle fill": round(float(fill.mean()), 4) if len(v) else None,
            "KG fill": round(float(v["KG fill %"].mean()), 4) if len(v) else None,
            "Pallet fill": round(float(v["Pallet fill %"].mean()), 4) if len(v) else None,
            "Vehicles under fill target": int(v["Under fill target"].sum()) if len(v) else 0,
            "Pallet network KG": round(float(d["Pallet network KG"].sum() + overflow)),
        })
    return rows


# Weekly figures averaged over the sample weeks. (label, column, how, format)
MEASURES = [
    ("Orders per week", "Orders", "sum", "num0"),
    ("Drops per week", "Drops", "sum", "num0"),
    ("Drops per customer per week", None, "per_customer", "num2"),
    ("Drops per vehicle", None, "drops_per_vehicle", "num1"),
    ("Part pallets per week", "Part pallets", "sum", "num0"),
    ("Pallet spaces per week", "Pallet spaces", "sum", "num0"),
    ("Pallet fill (average per vehicle)", "Pallet fill", "mean", "pct"),
    ("KG fill (average per vehicle)", "KG fill", "mean", "pct"),
    ("Vehicle fill (higher of kg and pallet fill)", "Vehicle fill", "mean", "pct"),
    ("Vehicles under the fill target per week", "Vehicles under fill target", "sum", "num0"),
    ("Routes per day", None, "routes_per_day", "num1"),
    ("Vehicles needed (busiest day)", "Vehicles needed", "sum", "num1"),
    ("Route km per week", "Route km", "sum", "num0"),
    ("Pallet network KG per week", "Pallet network KG", "sum", "num0"),
]


def summarise(weeks_df, bands):
    """Summary: per band, depot and measure, the two sides averaged over the weeks, and the change."""
    import pandas as pd
    rows = []
    for band in ["All weeks"] + bands:
        b = weeks_df if band == "All weeks" else weeks_df[weeks_df["Band"] == band]
        for depot in [ALL] + sorted(d for d in b["Depot"].unique() if d != ALL):
            g = b[b["Depot"] == depot]
            if g.empty:
                continue
            vals = {}
            for side in SIDES:
                s = g[g["Side"] == side]
                wk = s.set_index("Week")
                out = {}
                for label, col, how, _ in MEASURES:
                    if how in ("sum", "mean"):
                        out[label] = wk[col].mean()
                    elif how == "per_customer":
                        out[label] = (wk["Drops"] / wk["Customers"].where(wk["Customers"] > 0)).mean()
                    elif how == "drops_per_vehicle":
                        out[label] = (wk["Drops"] / wk["Routes"].where(wk["Routes"] > 0)).mean()
                    elif how == "routes_per_day":
                        out[label] = (wk["Routes"] / DAYS_PER_WEEK).mean()
                vals[side] = out
            for label, _, _, fmt in MEASURES:
                a, m = vals[PLACED].get(label), vals[MERGED].get(label)
                ch = (m - a) if pd.notna(a) and pd.notna(m) else None
                rows.append({"Band": band, "Depot": depot, "Measure": label, "Format": fmt,
                             PLACED: a, MERGED: m, "Change": ch,
                             "Change %": (ch / a) if ch is not None and a else None})
    return pd.DataFrame(rows)


def notes_rows(args, orders_path, matrix_path, cfg, cust_cols, missing_cols, picks, n_part, n_orders, pe, took):
    rule = ("the orders file's pallets" if cfg["pallet_rule"] == "recorded"
            else f"weight / {cfg['kg_per_pallet']:g} kg per pallet")
    return [
        ("What this shows", "The same orders on the same new plan twice: each order as its own drop, and with "
                            "one customer's orders on the same delivery day merged into one drop."),
        ("Why orders merge", "With fewer delivery days a customer can only receive on their area's planned days, "
                             "so orders they would have placed for other days arrive together."),
        ("Assumption", "Customers do not order more because deliveries are bigger."),
        ("Assumption", "Receiving on the area's planned day (the nearest one, the earlier on a tie, as in the "
                       "planning estimate) is acceptable to the customer."),
        ("Assumption", "A merged order's pallets are built together, so part pallets combine: pallet spaces = "
                       "pallets added up, rounded up. A merged order never grows past one 18t truck."),
        ("Pallets", f"Pallets per order from {rule}; " + (
            "each order takes whole pallet spaces on a vehicle (a part pallet still takes a space), on both "
            "sides. So 'as placed' can need more vehicles and show higher pallet fill than the customer report, "
            "which counts part pallets as fractions; the change between the two sides is the result."
            if cfg["whole_pallets"] else
            "part pallets count as fractions, as in the customer report (whole_pallets = false), so merging "
            "shows in drops but hardly in pallet spaces.")),
        ("Orders with a part pallet (data)", f"{n_part:,} of {n_orders:,} weekday orders in the sample weeks"
                                             + (" - none: the file records whole pallets, so set [merging] "
                                                "pallet_rule = \"kg\" to see part pallets combine"
                                                if n_part == 0 else "")),
        ("Customer", "Delivery postcode" + (" + " + ", ".join(cust_cols) if cust_cols else "")
                     + (f" ({', '.join(missing_cols)} not in the orders file, left out)" if missing_cols else "")),
        ("Not merged", "Orders in areas no plan holds (pallet network on both sides)."),
        ("Pallet network orders", "Orders that went by pallet network before follow the planning estimate: the "
                                  "after plan may put them on vehicles, so they are merged like any other."),
        ("Sample weeks", f"{len(picks)} weeks: " + ", ".join(f"{wk} ({band})" for band, wk in picks)),
        ("Fill target", f"{pe.FILL_TARGET:.0%}; fill pass {'on' if pe.FILL_PASS else 'off'}, "
                        f"day move {pe.DAY_MOVE}"),
        ("Orders file", str(orders_path)),
        ("Plan", str(args.plan)),
        ("Matrix", str(matrix_path)),
        ("Run time", f"{took:.0f} s"),
    ]


# ---- Run ----------------------------------------------------------------------------------------
def main(argv=None):
    import pandas as pd
    from steps.scenario_reduction import prepare_environment, import_sources, RouteCache

    started = time.time()
    args = parse_args(argv)
    prepare_environment(args)
    matrix_common, pe, routing = import_sources()
    from common import postcodes
    from settings import SETTINGS
    cfg = merging_settings(SETTINGS)
    global WHOLE
    WHOLE = cfg["whole_pallets"]

    matrix_common.MATRIX_PATH = Path({"built": os.environ["MATRIX_OUT"],
                                      "current": os.environ["MATRIX_CURRENT"]}.get(args.matrix, args.matrix))
    if not matrix_common.MATRIX_PATH.exists():
        raise SystemExit(f"Matrix not found: {matrix_common.MATRIX_PATH}")
    orders_path = pe.check_csv(args.orders or pe.CONSOLIDATED_PATH or "")

    orders = pe.load_orders(orders_path, drop_cancelled=True, keep=cfg["customer_columns"])
    cust_cols = [c for c in cfg["customer_columns"] if c in orders.columns]
    missing_cols = [c for c in cfg["customer_columns"] if c not in orders.columns]
    print("Customer = delivery postcode" + (" + " + ", ".join(cust_cols) if cust_cols else "")
          + (f"; not in the orders file: {', '.join(missing_cols)}" if missing_cols else ""))
    plans = pe.load_plan(args.plan)
    coords, depot_xy = pe.load_grid_refs()
    postcodes.add_stops(orders, coords, "Orders")
    picks = pe.pick_weeks(orders)
    actual = pe.actual_route_rows(orders, coords, depot_xy)
    pe.ROUTE_CAP.update(pe.route_caps(actual))
    pe.vehicle_route = RouteCache(routing.vehicle_route)    # runtime memo only, same km
    hgv = pe.VEHICLE_TYPES["HGV"]

    week_list, merge_rows, check_rows = [], [], []
    n_part = n_orders = 0
    for band, wk in picks:
        wo = orders[orders["wk"] == wk]
        weekday = wo[wo["day"].isin(pe.DAYS)]
        placed = placed_orders(weekday, cfg, cust_cols)
        merged, rows = merge_orders(placed, pe, plans, hgv["kg"], hgv["pallets"])
        n_orders += len(placed)
        n_part += int(((placed["pal_raw"] % 1 > 1e-6) & (placed["pal_raw"] > 1e-9)).sum())
        for r in rows:
            r.update({"Band": band, "Week": wk})
        merge_rows += rows
        for side, o in ((PLACED, placed), (MERGED, merged)):
            print(f"{wk} ({band}): {side}, {len(o):,} orders")
            res = pe.simulate(wk, wk, o, plans, coords, depot_xy)
            week_list += week_rows(side, wk, band, res, pe)
        check_rows.append({"Band": band, "Week": wk, "Orders as placed": len(placed), "Orders merged": len(merged),
                           "KG as placed": round(placed["kg"].sum(), 1), "KG merged": round(merged["kg"].sum(), 1),
                           "KG match": abs(placed["kg"].sum() - merged["kg"].sum()) < 1e-6 * max(1.0, placed["kg"].sum())})
    if not all(r["KG match"] for r in check_rows):
        raise SystemExit("STOP: merging changed the total weight of a week (see the checks above)")

    weeks_df = pd.DataFrame(week_list)
    bands = list(dict.fromkeys(band for band, _ in picks))
    summary = summarise(weeks_df, bands)

    stamp = datetime.now().strftime("%m-%d_%H-%M")
    run_dir = Path(args.out_dir) / f"Run_{stamp}"
    run_dir.mkdir(parents=True, exist_ok=True)
    from common.run_info import write_run_info
    write_run_info(run_dir, "order_merging.py", [
        ("Source data", orders_path), ("Plan", args.plan), ("Matrix", matrix_common.MATRIX_PATH),
        ("Customer", "postcode" + (" + " + ", ".join(cust_cols) if cust_cols else "")),
        ("Pallet rule", cfg["pallet_rule"] + (f" ({cfg['kg_per_pallet']:g} kg per pallet)"
                                              if cfg["pallet_rule"] == "kg" else ""))])
    notes = notes_rows(args, orders_path, matrix_common.MATRIX_PATH, cfg, cust_cols, missing_cols, picks,
                       n_part, n_orders, pe, time.time() - started)
    out = run_dir / f"Order_merging_{stamp}.xlsx"
    merges = pd.DataFrame(merge_rows)
    if len(merges):
        merges = merges[["Band", "Week"] + [c for c in merges.columns if c not in ("Band", "Week")]]
    with pd.ExcelWriter(out) as xl:
        summary.drop(columns=["Format"]).to_excel(xl, sheet_name="Summary", index=False)
        weeks_df.to_excel(xl, sheet_name="Weeks", index=False)
        merges.to_excel(xl, sheet_name="Merged orders", index=False)
        pd.DataFrame(check_rows).to_excel(xl, sheet_name="Checks", index=False)
        pd.DataFrame(notes, columns=["Item", "Value"]).to_excel(xl, sheet_name="Notes", index=False)
    a = summary[(summary["Band"] == "All weeks") & (summary["Depot"] == ALL)].set_index("Measure")
    for label in ("Drops per week", "Part pallets per week", "Pallet fill (average per vehicle)",
                  "Vehicles needed (busiest day)", "Route km per week"):
        if label in a.index:
            r = a.loc[label]
            print(f"  {label}: {r[PLACED]:,.2f} -> {r[MERGED]:,.2f}")
    print(f"Saved {out}")
    return out


if __name__ == "__main__":
    main()
