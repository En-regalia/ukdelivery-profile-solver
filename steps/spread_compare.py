"""Delivery spread and vehicle fill, before and after: the data behind the Results page's
"Spread and fill" tab, built at the end of planning_estimate.py.

Answers "how does the new plan reduce the spread and lift vehicle fill?" with the same routes the
customer report uses:
  Before = the real routes that ran (planning_estimate.actual_route_rows: route IDs in the orders file,
           Cancelled and pallet network orders left out), measured as straight-line loops through the
           delivery postcodes.
  After  = the planned vehicles of the new plan (planning_estimate.vehicle_rows) on the same week and weekday.
The orders on a weekday are not the same set before and after (the new plan moves postcode areas to new
days and depots), so each map shows the kg it carries; across a whole week both sides carry the same orders.

Fill is the customer report's: per vehicle the higher of its kg fill and pallet fill against its own type
(a real route counts as the smallest vehicle its load fits, as customer_report.actual_vehicles).

Measures per vehicle (all straight-line, km):
  Km between drops   stop-to-stop km / (drops - 1): how far a vehicle goes between one drop and the next
  Footprint km2      area of the shape drawn round the vehicle's delivery points (convex hull): its spread
  Furthest km        furthest delivery point from its depot
Per postcode district: vehicles visiting it that day (1 = one vehicle covers it; more = vehicles overlap).
Per drop: km from the depot that delivered it.

Written to <plan run folder>/Spread/:
  vehicles.csv, stops.csv, districts.csv, days.csv, depots.csv   (read by the app)
  Spread_and_fill_<stamp>.xlsx   headline measures for the quiet, typical and peak day and the whole sample
  <quiet|typical|peak>_<week>_<day>.png   side-by-side maps of those days, all depots
"""
from pathlib import Path

import numpy as np
import pandas as pd

import sys, pathlib  # noqa: E401
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))   # project root: common/, steps/, settings.py
from common.matrix_common import DAYS
from common.routing import DEPOT_KEY, area_of, vehicle_route
from settings import SETTINGS

VEHICLE_SPECS = SETTINGS["vehicles"]
FILL = SETTINGS.get("fill", {})
FILL_TARGET = float(FILL.get("target", SETTINGS["report"].get("fill_target", 0.90)))
FILL_STRETCH = float(FILL.get("stretch", 0.95))
# Same colours, in the same order, as the depot coverage map (assign_depot.DEPOT_COLOURS)
DEPOT_COLOURS = ["#1f5fa8", "#d9731a", "#2e8b57", "#a83279", "#7a5c2e", "#5a5a9e", "#c0392b", "#16a0a0"]
PLANS = ["Before", "After"]
PLAN_TITLE = {"Before": "Before: the routes that ran", "After": "After: the new plan"}
PICKS = [("Quiet", 0.10), ("Typical", 0.50), ("Peak", 0.90)]   # day picked at this percentile of daily kg
DIST_BINS = [0, 25, 50, 75, 100, 150, 200, np.inf]
DIST_LABELS = ["0-25", "25-50", "50-75", "75-100", "100-150", "150-200", "200+"]
VISIT_COLOURS = {1: "#b9d3ee", 2: "#5b8fc7", 3: "#1f4e8c"}      # one hue, light to dark: 1, 2, 3+ vehicles


# ---- Geometry -----------------------------------------------------------------------------
def hull_area(points):
    """Area (km2) of the convex hull round the points; 0 for fewer than 3 points or a straight line."""
    pts = np.unique(np.asarray(points, dtype=float), axis=0)
    if len(pts) < 3:
        return 0.0
    return float(hull_polygon(pts).area)


def hull_polygon(points):
    from shapely.geometry import MultiPoint
    return MultiPoint([tuple(p) for p in points]).convex_hull


def point_of(stop, coords):
    return coords.get(stop) or coords.get(area_of(stop))


# ---- Rows from the planning run -------------------------------------------------------------
def _rows(plan, week, depot, day, vehicle, vtype, kg, pal, drops, order, route_km, stop_km, district_drops,
          coords, depot_xy):
    """One vehicle row, its stop rows and its district rows."""
    spec = VEHICLE_SPECS[vtype]
    dx, dy = depot_xy[depot]
    stops = [s for s in order if s != DEPOT_KEY and point_of(s, coords)]
    xy = [point_of(s, coords) for s in stops]
    far = max((np.hypot(x - dx, y - dy) for x, y in xy), default=np.nan)
    fill = max(kg / spec["kg"], pal / spec["pallets"])
    key = {"Week": week, "Day": day, "Plan": plan, "Depot": depot, "Vehicle": str(vehicle)}
    v = {**key, "Type": vtype, "KG": round(kg), "Pallets": round(pal, 1), "Fill": round(fill, 3),
         "Drops": int(drops), "Route km": round(route_km, 1), "Stop km": round(stop_km, 1),
         "Km between drops": round(stop_km / (drops - 1), 2) if drops > 1 else np.nan,
         "Footprint km2": round(hull_area(xy), 1), "Furthest km": round(far, 1),
         "Districts": len(district_drops)}
    s = [{**key, "Seq": i, "Stop": st, "X": x, "Y": y} for i, (st, (x, y)) in enumerate(zip(stops, xy), start=1)]
    d = []
    for area, n in district_drops.items():
        p = coords.get(area)
        if p is None:                                   # no district centre: the middle of its stops
            own = [q for st, q in zip(stops, xy) if area_of(st) == area]
            p = tuple(np.mean(own, axis=0)) if own else None
        if p is None:
            continue
        d.append({**key, "Area": area, "X": p[0], "Y": p[1], "Drops": int(n),
                  "Km from depot": round(float(np.hypot(p[0] - dx, p[1] - dy)), 1)})
    return v, s, d


def collect(planned_vehicles, actual_routes, coords, depot_xy, weeks):
    """vehicles, stops, districts tables for both plans in the sample weeks."""
    V, S, D = [], [], []
    for r in actual_routes:
        if r["Week"] not in weeks or r["Day"] not in DAYS or r["Depot"] not in depot_xy:
            continue
        stops = r.get("_stops") or sorted(set(r["Areas"].split(", ")))
        order, km, stop_km, _ = vehicle_route(stops, coords, depot_xy[r["Depot"]])
        v, s, d = _rows("Before", r["Week"], r["Depot"], r["Day"], r["Route"], r["_fill_type"], r["KG"],
                        r["Pallets"], r["Drops"], order, km, stop_km, r.get("_area_drops", {}), coords, depot_xy)
        V.append(v), S.extend(s), D.extend(d)
    for p in planned_vehicles:
        if p["Week"] not in weeks or p["Depot"] not in depot_xy:
            continue
        n = {area: load[2] for area, load in p.get("Loads", {}).items()}
        v, s, d = _rows("After", p["Week"], p["Depot"], p["Day"], p["Vehicle"], p["Type"], p["KG"], p["Pallets"],
                        p["Drops"], p["Order"], p["Route km"], p["Stop km"], n, coords, depot_xy)
        V.append(v), S.extend(s), D.extend(d)
    return pd.DataFrame(V), pd.DataFrame(S), pd.DataFrame(D)


def day_table(V, band_of, daily, actual_orders):
    """One row per sample week and weekday: kg and pallet network kg before and after, and its pick label."""
    rows = []
    dd = pd.DataFrame(daily)
    pn_cols = [c for c in ("Pallet network KG", "Over fleet after KG", "Over route cap after KG",
                           "Fill target after KG") if c in dd]
    pn_after = dd.groupby(["Week", "Day"])[pn_cols].sum().sum(axis=1) if len(dd) and pn_cols else pd.Series(dtype=float)
    pn_before = pd.Series(dtype=float)
    if actual_orders is not None and "pallet_net" in actual_orders:
        pn = actual_orders[actual_orders["pallet_net"]]
        pn_before = pn.groupby(["wk", "day"])["kg"].sum()
    kg = V.groupby(["Week", "Day", "Plan"])["KG"].sum().unstack() if len(V) else pd.DataFrame()
    for wk in sorted(band_of):
        for day in DAYS:
            b = kg.loc[(wk, day), "Before"] if (wk, day) in kg.index and "Before" in kg else 0
            a = kg.loc[(wk, day), "After"] if (wk, day) in kg.index and "After" in kg else 0
            rows.append({"Week": wk, "Day": day, "Band": band_of[wk],
                         "KG on vehicles before": round(float(np.nan_to_num(b))),
                         "KG on vehicles after": round(float(np.nan_to_num(a))),
                         "Pallet network KG before": round(float(pn_before.get((wk, day), 0.0))),
                         "Pallet network KG after": round(float(pn_after.get((wk, day), 0.0)))})
    t = pd.DataFrame(rows)
    t["Pick"] = ""
    ok = t[(t["KG on vehicles before"] > 0) & (t["KG on vehicles after"] > 0)]
    if len(ok):
        for label, q in PICKS:
            target = ok["KG on vehicles before"].quantile(q)
            free = ok[t.loc[ok.index, "Pick"] == ""]
            if free.empty:
                break
            i = (free["KG on vehicles before"] - target).abs().idxmin()
            t.loc[i, "Pick"] = label
    return t


# ---- Measures (shared with the app) ---------------------------------------------------------
MEASURES = [  # key, label, format, lower is better
    ("vehicles", "Vehicles", "{:,.0f}", True),
    ("kg", "KG on vehicles", "{:,.0f}", None),
    ("drops", "Drops", "{:,.0f}", None),
    ("drops_veh", "Drops per vehicle", "{:,.1f}", False),
    ("fill", "Average vehicle fill", "{:.0%}", False),
    ("under", f"Vehicles under {FILL_TARGET:.0%} fill", "{:.0%}", True),
    ("km", "Total route km", "{:,.0f}", True),
    ("km_drop", "Km between drops", "{:,.1f}", True),
    ("footprint", "Area covered per vehicle (km2)", "{:,.0f}", True),
    ("visits", "Vehicles per postcode district", "{:,.2f}", True),
    ("multi", "Districts visited by 2+ vehicles", "{:.0%}", True),
    ("dist", "Average km from depot per drop", "{:,.0f}", None),
]


def measures(V, D):
    """Headline measures for one plan's vehicles V and district rows D (any scope: a day, a depot, all)."""
    if V.empty:
        return {k: np.nan for k, *_ in MEASURES}
    gaps = (V["Drops"] - 1).clip(lower=0)
    visits = D.groupby(["Week", "Day", "Area"])["Vehicle"].nunique() if len(D) else pd.Series(dtype=float)
    n_days = V[["Week", "Day"]].drop_duplicates().shape[0]
    return {"vehicles": len(V) / n_days, "kg": V["KG"].sum() / n_days, "drops": V["Drops"].sum() / n_days,
            "drops_veh": V["Drops"].mean(), "fill": V["Fill"].mean(), "under": (V["Fill"] < FILL_TARGET).mean(),
            "km": V["Route km"].sum() / n_days,
            "km_drop": V["Stop km"].sum() / gaps.sum() if gaps.sum() else np.nan,
            "footprint": V["Footprint km2"].mean(),
            "visits": visits.mean() if len(visits) else np.nan,
            "multi": (visits > 1).mean() if len(visits) else np.nan,
            "dist": np.average(D["Km from depot"], weights=D["Drops"]) if len(D) and D["Drops"].sum() else np.nan}


def measure_table(V, D, per_day=True):
    """Measure | Before | After | Change, formatted for showing."""
    m = {p: measures(V[V["Plan"] == p], D[D["Plan"] == p] if len(D) else D) for p in PLANS}
    rows = []
    for key, label, fmt, _ in MEASURES:
        b, a = m["Before"][key], m["After"][key]
        if not per_day and key in ("vehicles", "kg", "drops", "km"):
            label += " per day"
        pct = "%" in fmt
        ch = "" if pd.isna(b) or pd.isna(a) else (f"{(a - b) * 100:+.0f} pts" if pct else
                                                   f"{(a / b - 1):+.0%}" if b else "")
        rows.append({"Measure": label, "Before": "" if pd.isna(b) else fmt.format(b),
                     "After": "" if pd.isna(a) else fmt.format(a), "Change": ch, "_key": key,
                     "_b": b, "_a": a})
    return pd.DataFrame(rows)


def distance_bands(D):
    """Share of drops per km-from-depot band, before and after (index = band, columns = plans)."""
    out = {}
    for p in PLANS:
        d = D[D["Plan"] == p] if len(D) else D
        if d.empty:
            out[p] = pd.Series(0.0, index=DIST_LABELS)
            continue
        band = pd.cut(d["Km from depot"], DIST_BINS, labels=DIST_LABELS, right=False)
        s = d.groupby(band, observed=False)["Drops"].sum()
        out[p] = (s / s.sum() * 100).reindex(DIST_LABELS).fillna(0) if s.sum() else s.reindex(DIST_LABELS).fillna(0)
    t = pd.DataFrame(out)
    t.index.name = "Km from depot"
    return t


# ---- Maps ---------------------------------------------------------------------------------------
def depot_colours(depots):
    return {d: DEPOT_COLOURS[i % len(DEPOT_COLOURS)] for i, d in enumerate(depots)}


def draw_pair(V, S, D, depots, week, day, depot=None, view="Footprints", outline=None, title=None):
    """Two maps side by side for one week and weekday: before (left) and after (right), same view and scale.

    V, S, D: vehicles, stops, districts tables (both plans). depots: DataFrame Depot, X, Y (km), in colour
    order. depot: one depot's own routes, or None for all depots.
    view: "Footprints" (shaded area round each vehicle's drops), "Routes" (each vehicle's loop) or
    "Vehicles per district" (each district coloured by how many vehicles visit it that day).
    Returns a matplotlib figure.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch, Polygon

    sel = lambda t: t[(t["Week"] == week) & (t["Day"] == day) & ((t["Depot"] == depot) if depot else True)]  # noqa: E731
    V, S, D = sel(V), sel(S), sel(D)
    colour = depot_colours(list(depots["Depot"]))
    dxy = depots.set_index("Depot")[["X", "Y"]]
    xs = list(S["X"]) + list(dxy.loc[dxy.index.isin(V["Depot"]), "X"])
    ys = list(S["Y"]) + list(dxy.loc[dxy.index.isin(V["Depot"]), "Y"])
    if not xs:
        xs, ys = list(dxy["X"]), list(dxy["Y"])
    half = max(max(xs) - min(xs), max(ys) - min(ys)) * 0.55 + 10
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2

    fig, axes = plt.subplots(1, 2, figsize=(13, 7.6))
    table = measure_table(V, D).set_index("_key")
    for ax, plan in zip(axes, PLANS):
        if outline is not None:                      # outline in metres (EPSG 27700); our points are km
            outline.plot(ax=ax, color="#e4e4e4", edgecolor="white", linewidth=0.3)
        k = 1000.0
        v, s, d = V[V["Plan"] == plan], S[S["Plan"] == plan], D[D["Plan"] == plan]
        if view == "Vehicles per district" and len(d):
            vis = d.groupby("Area").agg(X=("X", "first"), Y=("Y", "first"), n=("Vehicle", "nunique"),
                                        drops=("Drops", "sum"))
            c = vis["n"].clip(upper=3).map(VISIT_COLOURS)
            size = 8 + 60 * np.sqrt(vis["drops"] / max(D["Drops"].max(), 1))
            ax.scatter(vis["X"] * k, vis["Y"] * k, s=size, c=c, linewidths=0.3, edgecolors="white", zorder=3)
        else:
            for (dep, veh), g in s.groupby(["Depot", "Vehicle"], sort=False):
                g = g.sort_values("Seq")
                col = colour.get(dep, "#777777")
                pts = g[["X", "Y"]].to_numpy() * k
                if view == "Routes":
                    loop = np.vstack([dxy.loc[dep].to_numpy() * k, pts, dxy.loc[dep].to_numpy() * k])
                    ax.plot(loop[:, 0], loop[:, 1], color=col, linewidth=0.8, alpha=0.75, zorder=2)
                else:
                    if len(np.unique(pts, axis=0)) >= 3:
                        hull = hull_polygon(pts)
                        if hull.geom_type == "Polygon":
                            ax.add_patch(Polygon(np.asarray(hull.exterior.coords), closed=True, facecolor=col,
                                                 alpha=0.16, edgecolor=col, linewidth=0.7, zorder=2))
                ax.scatter(pts[:, 0], pts[:, 1], s=5, color=col, linewidths=0, zorder=3)
        used = [x for x in dxy.index if x in set(v["Depot"])]
        ax.scatter(dxy.loc[used, "X"] * k, dxy.loc[used, "Y"] * k, marker="*", s=230, zorder=6,
                   color=[colour[x] for x in used], edgecolors="black", linewidths=0.6)
        ax.set_xlim((cx - half) * k, (cx + half) * k)
        ax.set_ylim((cy - half) * k, (cy + half) * k)
        ax.set_aspect("equal")
        ax.set_axis_off()
        ax.set_title(PLAN_TITLE[plan], fontsize=12, fontweight="bold")
        t = table[plan]
        foot = (f"{t['vehicles']} vehicles, {t['kg']} kg, {t['drops_veh']} drops per vehicle\n"
                f"Fill {t['fill']} average, {t['under']} under {FILL_TARGET:.0%}\n"
                f"{t['km']} route km, {t['km_drop']} km between drops\n"
                f"{t['footprint']} km² covered per vehicle, {t['visits']} vehicles per district")
        ax.text(0.5, -0.02, foot, transform=ax.transAxes, ha="center", va="top", fontsize=9, linespacing=1.5)
    if view == "Vehicles per district":
        handles = [Line2D([], [], marker="o", linestyle="", color=c, markersize=8,
                          label=f"{n}{'+' if n == 3 else ''} vehicle{'s' if n > 1 else ''}")
                   for n, c in VISIT_COLOURS.items()]
        note = "Dot = postcode district (size = drops), colour = vehicles visiting it that day"
    else:
        shown = [x for x in depots["Depot"] if x in set(V["Depot"])]
        handles = [Patch(facecolor=colour[x], alpha=0.6, label=x) for x in shown]
        note = ("Shaded = area covered by each vehicle's drops" if view == "Footprints"
                else "Line = each vehicle's loop from its depot")
    fig.legend(handles=handles, loc="lower center", ncol=min(len(handles), 6), fontsize=9, frameon=False,
               bbox_to_anchor=(0.5, 0.0))
    scope = depot or "All depots"
    fig.suptitle(title or f"{scope}, {day} week {week}", fontsize=13, fontweight="bold")
    fig.text(0.5, 0.045, f"{note}. Stars = depots. Straight-line distances.", ha="center", fontsize=8,
             color="#555555")
    fig.tight_layout(rect=(0, 0.13, 1, 0.96))
    return fig


# ---- Build ----------------------------------------------------------------------------------------
def build(run_dir, stamp, band_of, planned_vehicles, actual_routes, coords, depot_xy, daily, actual_orders=None,
          outline=None, map_dpi=150):
    """Write <run_dir>/Spread/. Returns the summary workbook path, or None when there is nothing to compare."""
    weeks = set(band_of)
    V, S, D = collect(planned_vehicles, actual_routes, coords, depot_xy, weeks)
    if V.empty or not set(PLANS) <= set(V["Plan"]):
        print("Spread and fill: no real routes or no planned vehicles to compare, skipped")
        return None
    out = Path(run_dir) / "Spread"
    out.mkdir(parents=True, exist_ok=True)
    days = day_table(V, band_of, daily, actual_orders)
    depots = pd.DataFrame([{"Depot": d, "X": x, "Y": y} for d, (x, y) in depot_xy.items()])
    for name, t in [("vehicles", V), ("stops", S), ("districts", D), ("days", days), ("depots", depots)]:
        t.to_csv(out / f"{name}.csv", index=False)

    picks = days[days["Pick"] != ""]
    with pd.ExcelWriter(out / f"Spread_and_fill_{stamp}.xlsx") as xl:
        blocks = [("Whole sample", V, D, False)]
        for _, p in picks.iterrows():
            f = lambda t: t[(t["Week"] == p["Week"]) & (t["Day"] == p["Day"])]  # noqa: E731
            blocks.append((f"{p['Pick']} day ({p['Day']} {p['Week']})", f(V), f(D), True))
        summary = None
        for name, v, d, per_day in blocks:
            t = measure_table(v, d, per_day).set_index("Measure")[["Before", "After", "Change"]]
            t.columns = pd.MultiIndex.from_product([[name], t.columns])
            summary = t if summary is None else summary.join(t)
        summary.to_excel(xl, sheet_name="Summary")
        distance_bands(D).round(1).to_excel(xl, sheet_name="Km from depot")
        days.to_excel(xl, sheet_name="Days", index=False)
        V.to_excel(xl, sheet_name="Vehicles", index=False)

    import matplotlib.pyplot as plt
    for _, p in picks.iterrows():
        fig = draw_pair(V, S, D, depots, p["Week"], p["Day"], outline=outline,
                        title=f"{p['Pick']} day: {p['Day']} week {p['Week']}, all depots")
        fig.savefig(out / f"{p['Pick'].lower()}_{p['Week']}_{p['Day'][:3]}.png", dpi=map_dpi)
        plt.close(fig)
    print(f"Spread and fill Saved to: {out}")
    return out / f"Spread_and_fill_{stamp}.xlsx"
