"""Customer reporting workbook, built at the end of planning_estimate.py.

One workbook, Customer_report_<stamp>.xlsx, in the planning run folder:
  Customer summary   front sheet in plain words: before, after and change
  Summary            bottom, middle and top 10 weeks: average kg and pallets per weekday
  Origin split       weight each depot takes from other depots' regions
  Order sizes        order sizes, and how postcode-area visits change
  Fill               average vehicle fill per depot and weekday against the target
  Detail - ...       analyst working sheets behind the front sheets

Before = what actually ran: the real routes (route IDs) in the orders file (CONSOLIDATED_PATH),
Cancelled orders left out, in the same sample weeks. Vehicles = real routes; drops = orders;
fill = each route's kg and pallets against the vehicle it needed (van, 18t or 26t); km = the
straight-line loop through the route's delivery postcodes, as for "after".
After = every order on the depot whose plan holds its postcode area, on the area's new day,
packed by planning_estimate.pack. Closing depots stay in "before" as a comparator.
If no actual routes are passed (CONSOLIDATED_PATH not set), "before" falls back to the planning
orders packed the same way as "after".

Fleet: on each "after" day where orders did not fit the fleet (fleet overflow, sent to the
pallet network), planning_estimate packs the day again with 1, 2 ... extra 18t trucks. The
report sets the pallets sent to the network ([cost] pallet_rate per pallet) against the extra
trucks ([cost] extra_vehicle_day per truck per day).

Settings: settings.toml [report], [cost], [data], [depots], [fleet], [vehicles].
Each step's own Excel output (assignment, anneal, sweep, Example_weeks) is unchanged.
"""
import calendar
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import sys, pathlib  # noqa: E401
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))   # project root: common/, steps/, settings.py
from common.matrix_common import DAYS
from common import pallet_network
from settings import (SETTINGS, SETTINGS_PATH, CLOSING_DEPOTS, LOCKED_DEPOTS,
                      fleet_caps, is_active)

R = SETTINGS["report"]
C = SETTINGS["cost"]
PALLET = "Pallet network"
VEHICLE_COLUMN = SETTINGS["data"].get("vehicle_column", "vehicleName")
PALLET_VEHICLE = SETTINGS["data"].get("pallet_network_vehicle", "Pallet Network Vehicle")
BANDS = ["Bottom 10", "Middle 10", "Top 10"]
ALL = "All depots"
TYPES = ["Van", "HGV", "26t"]
TRUCKS = ["HGV", "26t"]
TYPE_NAME = {"Van": "Vans", "HGV": "18t HGVs", "26t": "26t HGVs"}
FILL = SETTINGS.get("fill", {})
FILL_TARGET = float(FILL.get("target", R.get("fill_target", 0.90)))
FILL_STRETCH = float(FILL.get("stretch", 0.95))
PALLET_RATE = C.get("pallet_rate", 70.0)          # cost per pallet sent on the pallet network
VEHICLE_DAY = C.get("extra_vehicle_day", 550.0)   # cost of running one extra vehicle for a day
VEHICLE_SPECS = SETTINGS["vehicles"]


# ---- Data views -------------------------------------------------------------------------
def depot_status(depot):
    if depot in CLOSING_DEPOTS:
        return "Closing (comparator)"
    if not is_active(depot):
        return "Not active"
    return "Active, locked areas" if depot in LOCKED_DEPOTS else "Active"


def order_view(O, plan):
    """Orders as delivered in one plan: Week, Depot, Day, area, kg, pal.

    Before: actual depot and day (O is then the actual orders). After: new depot and day;
    pallet-network orders left out.
    """
    if plan == "Before":
        v = O[O["day"].isin(DAYS)].rename(columns={"depot": "Depot", "day": "Day"})
    else:
        v = O[O["new_day"] != PALLET].rename(columns={"new_depot": "Depot", "new_day": "Day"})
    return v[["Week", "Depot", "Day", "area", "kg", "pal"]]


def drop_table(V):
    """One row per drop: a postcode area on one vehicle (Week, Plan, Depot, Day, Vehicle, area, kg, pal, orders)."""
    rows = []
    for w, p, d, day, veh, loads in zip(V["Week"], V["Plan"], V["Depot"], V["Day"], V["Vehicle"], V["Loads"]):
        for area, (kg, pal, n) in loads.items():
            rows.append((w, p, d, day, veh, area, kg, pal, n))
    return pd.DataFrame(rows, columns=["Week", "Plan", "Depot", "Day", "Vehicle", "area", "kg", "pal", "orders"])


def old_patterns(orders_all):
    """area -> set of weekdays carrying at least old_pattern_min_share of its weekday kg (whole order file)."""
    wd = orders_all[orders_all["day"].isin(DAYS)]
    kg = wd.groupby(["area", "day"])["kg"].sum().unstack(fill_value=0.0)
    share = kg.div(kg.sum(axis=1).replace(0, np.nan), axis=0).fillna(0)
    return {a: {d for d in kg.columns if share.at[a, d] >= R["old_pattern_min_share"]} for a in kg.index}


def col(d, name):
    """A Daily column, or zeros when the planning run is older than that column."""
    return d[name].fillna(0) if name in d else pd.Series(0.0, index=d.index)


# ---- Measures -------------------------------------------------------------------------------
class Measures:
    """Service and efficiency measures for one scope (all depots or one depot) and plan."""

    def __init__(self, O, V, drops, D, patterns, n_weeks, O_before=None, actual=False, pn_before=None):
        self.pn_before = pn_before          # real pallet network orders before (vehicle column), or None
        self.O, self.V, self.drops, self.D = O, V, drops, D
        self.O_before = O if O_before is None else O_before
        self.patterns, self.n_weeks, self.actual = patterns, n_weeks, actual

    def scope(self, plan, depot=None):
        ov = order_view(self.O_before if plan == "Before" else self.O, plan)
        v = self.V[self.V["Plan"] == plan]
        dr = self.drops[self.drops["Plan"] == plan]
        if depot is not None:
            ov, v, dr = ov[ov["Depot"] == depot], v[v["Depot"] == depot], dr[dr["Depot"] == depot]
        return ov, v, dr

    def get(self, plan, depot=None):
        ov, v, dr = self.scope(plan, depot)
        n_days = self.n_weeks * len(DAYS)
        m = {}
        m["kg_week"] = v["KG"].sum() / self.n_weeks
        m["pal_week"] = v["Pallets"].sum() / self.n_weeks
        m["days_covered"] = ov.groupby(["Week", "area"])["Day"].nunique().mean() if not ov.empty else np.nan
        in_old = [d in self.patterns.get(a, set()) for a, d in zip(ov["area"], ov["Day"])]
        m["stability"] = (ov.loc[in_old, "kg"].sum() / ov["kg"].sum()) if ov["kg"].sum() else np.nan
        m["veh_day"] = len(v) / n_days
        m["veh_week"] = len(v) / self.n_weeks
        tonnes = v["KG"].sum() / 1000
        m["km_tonne"] = v["Route km"].sum() / tonnes if tonnes else np.nan
        m["km_week"] = v["Route km"].sum() / self.n_weeks
        fill = np.maximum(v["KG fill %"], v["Pallet fill %"])
        m["fill"] = fill.mean() if len(v) else np.nan
        m["kg_fill"] = v["KG fill %"].mean() if len(v) else np.nan
        m["pal_fill"] = v["Pallet fill %"].mean() if len(v) else np.nan
        size = v["Type"].map(lambda t: VEHICLE_SPECS[t]["kg"]) if len(v) else v["Type"]
        m["fill_fleet"] = (fill * size).sum() / size.sum() if len(v) else np.nan
        m["under_target"] = (fill < FILL_TARGET).mean() if len(v) else np.nan
        m["under_stretch"] = (fill < FILL_STRETCH).mean() if len(v) else np.nan
        m["drops_veh"] = v["Drops"].mean() if len(v) else np.nan
        visits = dr.groupby(["Week", "Depot", "Day", "area"])["Vehicle"].nunique()
        m["multi_share"] = (visits > 1).mean() if len(visits) else np.nan
        m["dup_week"] = (visits - 1).clip(lower=0).sum() / self.n_weeks
        d = self.D if depot is None else self.D[self.D["Depot"] == depot]
        sfx = "before" if plan == "Before" else "after"
        real = plan == "Before" and self.actual     # actual routes: nothing was left over
        m["fleet_overflow_kg_week"] = np.nan if real else d[f"Over fleet {sfx} KG"].sum() / self.n_weeks
        m["routecap_overflow_kg_week"] = np.nan if real else d[f"Over route cap {sfx} KG"].sum() / self.n_weeks
        if plan == "After":                 # areas in no plan, plus orders over the fleet or the route cap
            m["pn_kg_week"] = (d["Pallet network KG"].sum() + d["Over fleet after KG"].sum()
                               + d["Over route cap after KG"].sum() + col(d, "Fill target after KG").sum()
                               ) / self.n_weeks if len(d) else 0.0
        elif real:
            pb = self.pn_before
            if pb is not None and depot is not None:
                pb = pb[pb["depot"] == depot]
            m["pn_kg_week"] = (pb.loc[pb["day"].isin(DAYS), "kg"].sum() / self.n_weeks) if pb is not None else np.nan
        else:
            m["pn_kg_week"] = ((d["Over fleet before KG"].sum() + d["Over route cap before KG"].sum()) / self.n_weeks
                               if len(d) else 0.0)
        return m


MEASURES = [  # key, label, kind (pct / num / int), decimals, plain explanation
    ("days_covered", "Delivery days per postcode area per week", "num", 2,
     "How many weekdays each postcode area receives a delivery, on average"),
    ("stability", "Volume delivered on one of the area's usual days", "pct", 1,
     "Share of kg delivered on a weekday the area already had in its pattern (service stability)"),
    ("veh_day", "Vehicles per day", "num", 1,
     "Average vehicles per working day, all depots. Before = real routes run"),
    ("veh_week", "Vehicles per week", "num", 1, "Vehicle-days per week (one vehicle used on one day = 1)"),
    ("km_tonne", "Kilometres per tonne", "num", 1,
     "Straight-line route km per tonne delivered, same estimate before and after (lower is better)"),
    ("fill", "Average vehicle fill", "pct", 1,
     "Per vehicle, the higher of its kg fill and pallet fill; target shown below"),
    ("fill_fleet", "Fill across the whole fleet", "pct", 1,
     "The same fill, with each vehicle counted by its size: a 26t counts more than a van"),
    ("under_target", f"Vehicles under {FILL_TARGET:.0%} full", "pct", 1,
     "Share of vehicles below the fill target (lower is better)"),
    ("under_stretch", f"Vehicles under {FILL_STRETCH:.0%} full", "pct", 1,
     "Share of vehicles below the stretch target (lower is better)"),
    ("drops_veh", "Drops per vehicle", "num", 1, "Orders delivered per vehicle; every order is a drop"),
    ("multi_share", "Area-days served by more than one vehicle", "pct", 1,
     "Share of postcode-area days where two or more vehicles visit the same area"),
    ("dup_week", "Duplicate vehicle visits per week", "num", 1,
     "Extra visits to an area on a day it is already served by another vehicle"),
    ("kg_week", "Weight delivered by vehicle per week (kg)", "int", 0,
     "Actual kg. After excludes the pallet network"),
    ("pal_week", "Pallets delivered by vehicle per week", "int", 0, "Excludes the pallet network"),
    ("km_week", "Route km per week", "int", 0, "Straight-line km, depot to each delivery postcode and back"),
    ("pn_kg_week", "Pallet network kg per week", "int", 0,
     "Weight sent by pallet network, not on vehicles. Before = orders on the 'Pallet Network Vehicle'"),
]


def change(before, after, kind=None):
    if before is None or after is None or pd.isna(before) or pd.isna(after):
        return None
    return after - before


# ---- Cost -------------------------------------------------------------------------------------
def working_days(year, month=None):
    hols = {date.fromisoformat(h) for h in C.get("bank_holidays", [])}
    months = [month] if month else range(1, 13)
    n = 0
    for m in months:
        for d in range(1, calendar.monthrange(year, m)[1] + 1):
            day = date(year, m, d)
            if day.weekday() < 5 and day not in hols:
                n += 1
    return n


def sample_dates(weeks):
    out = []
    for wk in weeks:
        y, w = wk.split("-W")
        out += [date.fromisocalendar(int(y), int(w), d) for d in range(1, 6)]
    return out


def sample_budget(weeks):
    """Budget for the sample's working days, or None if no budget is set. Returns (amount, method text)."""
    dates = sample_dates(weeks)
    year = int(C.get("budget_year") or dates[0].year)
    if C.get("mode", "annual") == "monthly":
        monthly = C.get("monthly", {})
        names = list(calendar.month_abbr)[1:]
        if not any(monthly.get(n, 0) for n in names):
            return None, "No monthly budget entered in settings.toml [cost.monthly]"
        total = sum(monthly.get(names[d.month - 1], 0) / working_days(year, d.month) for d in dates)
        return total, (f"Monthly budget: each of the {len(dates)} sample days gets its month's figure "
                       f"divided by that month's working days in {year}")
    annual = C.get("annual_total", 0)
    if not annual:
        return None, "No annual budget entered in settings.toml [cost] annual_total"
    wd = working_days(year)
    return annual / wd * len(dates), (f"Annual budget {C.get('currency', '£')}{annual:,.0f} / {wd} working days "
                                      f"in {year} x {len(dates)} working days in the sample")


def cost_rows(mb, ma, weeks):
    """Cost per kg and per pallet, before and after. After = budget scaled by vehicle-days and km."""
    budget, method = sample_budget(weeks)
    if budget is None:
        return None, method
    vs = C.get("vehicle_share", 0.7)
    ratio = (vs * (ma["veh_week"] / mb["veh_week"] if mb["veh_week"] else 1)
             + (1 - vs) * (ma["km_week"] / mb["km_week"] if mb["km_week"] else 1))
    n = len(weeks)
    cost_b, cost_a = budget, budget * ratio
    kg_b, kg_a = mb["kg_week"] * n, ma["kg_week"] * n
    pal_b, pal_a = mb["pal_week"] * n, ma["pal_week"] * n
    rows = {"cost_sample": (cost_b, cost_a),
            "cost_kg": (cost_b / kg_b if kg_b else np.nan, cost_a / kg_a if kg_a else np.nan),
            "cost_pallet": (cost_b / pal_b if pal_b else np.nan, cost_a / pal_a if pal_a else np.nan)}
    method += (f". After = before x ({vs:.0%} x vehicle-days ratio + {1 - vs:.0%} x km ratio) "
               f"= x {ratio:.3f}. An estimate, not a quote.")
    return rows, method


# ---- Fleet --------------------------------------------------------------------------------------
def extra_vehicle_table(D, days):
    """Per active depot, after: days orders did not fit the fleet, what went to the pallet network,
    the extra 18t trucks that would have carried it, and which is cheaper.

    Per day: pallet network = fleet-overflow pallets x PALLET_RATE; extra trucks = trucks needed x
    VEHICLE_DAY (only where planning_estimate found a number of extra trucks that clears the day).
    Best mix = the cheaper of the two on each day. Orders over the route cap are listed apart: an
    extra truck does not help them, as they are too far for any truck within the cap.
    """
    rows = []
    n_days = len(days)
    if D.empty:
        return pd.DataFrame()
    D = D.copy()
    for col in ["Over fleet after pallets", "Over route cap after pallets", "Extra trucks needed after"]:
        if col not in D.columns:
            D[col] = np.nan
    for depot in sorted(D["Depot"].unique()):
        if not is_active(depot):
            continue
        d = D[D["Depot"] == depot]
        short = d[d["Over fleet after orders"] > 0]
        tight = d[(d["Fleet unresolved after"] > 0) & (d["Over fleet after orders"] == 0)]
        pal = short["Over fleet after pallets"].fillna(0)
        extra = short["Extra trucks needed after"]
        cleared = extra.notna()
        cost_pal = (short["Over fleet after cost"].fillna(0) if "Over fleet after cost" in short
                    else pal * PALLET_RATE)            # charging matrix, else the flat rate
        cost_veh = extra.fillna(0) * VEHICLE_DAY
        veh_cheaper = cleared & (cost_veh < cost_pal)
        best = np.where(veh_cheaper, cost_veh, cost_pal)
        counts = extra[cleared].astype(int).value_counts().sort_index()
        need = ", ".join(f"{k} extra on {v} day{'s' if v != 1 else ''}" for k, v in counts.items())
        if (~cleared).any():
            n = int((~cleared).sum())
            need += (", " if need else "") + f"more than {EXTRA_MAX} on {n} day{'s' if n != 1 else ''}"
        rows.append({
            "Depot": depot,
            "Days with orders left over": len(short),
            "Days %": len(short) / n_days if n_days else None,
            "Weeks affected": short["Week"].nunique(),
            "Extra 18t trucks needed": need or "None",
            "Extra truck-days (sample)": int(extra.fillna(0).sum()),
            "KG to pallet network (fleet)": round(short["Over fleet after KG"].sum()),
            "Pallets to pallet network (fleet)": round(pal.sum(), 1),
            "Pallet network cost (£)": round(cost_pal.sum()),
            "Extra trucks cost (£)": round(cost_veh[cleared].sum() + cost_pal[~cleared].sum()),
            "Days an extra truck is cheaper": int(veh_cheaper.sum()),
            "Best mix cost (£)": round(best.sum()),
            "Best mix per week (£)": round(best.sum() / max(d["Week"].nunique(), 1)),
            "Tight days (all fitted)": len(tight),
            "KG over route cap (pallet network)": round(d["Over route cap after KG"].sum()),
            "Pallets over route cap": round(d["Over route cap after pallets"].fillna(0).sum(), 1),
        })
    return pd.DataFrame(rows)


EXTRA_MAX = R.get("max_extra_vehicles", 3)
OVERFLOW_RULE = str(C.get("overflow_rule", "cost")).strip().lower()
PN_NOTE = "charging matrix by postcode and pallet size, else the flat [cost] pallet_rate"


def overflow_rule_table(D):
    """Per active depot: pallet network cost of the fleet overflow under the rule in use and the other rule."""
    need = {"Over fleet after cost", "Over fleet after cost, other rule"}
    if D.empty or not need <= set(D.columns):
        return pd.DataFrame()
    other = "smallest_first" if OVERFLOW_RULE == "cost" else "cost"
    cur = C.get("currency", "£")
    rows = []
    for depot in sorted(D["Depot"].unique()):
        if not is_active(depot):
            continue
        d = D[D["Depot"] == depot]
        a, b = d["Over fleet after cost"].sum(), d["Over fleet after cost, other rule"].sum()
        if not a and not b:
            continue
        weeks = max(d["Week"].nunique(), 1)
        rows.append({"Depot": depot, f"Rule '{OVERFLOW_RULE}', in use ({cur})": round(a),
                     f"Rule '{other}' ({cur})": round(b), f"Difference ({cur})": round(a - b),
                     f"Difference per week ({cur})": round((a - b) / weeks)})
    if rows:
        t = pd.DataFrame(rows)
        tot = {c: t[c].sum() for c in t.columns if c != "Depot"}
        rows.append({"Depot": ALL, **tot})
    return pd.DataFrame(rows)


def extra_summary(row, n_days, n_weeks):
    """Plain-words cells for the customer summary depot table, from one extra_vehicle_table row."""
    if row is None or not row["Days with orders left over"]:
        return "Fits the fleet every day", "None", ""
    need = (f"{row['Extra 18t trucks needed']} (of {n_days} days, in {row['Weeks affected']} "
            f"of {n_weeks} weeks)")
    sent = f"{row['Pallets to pallet network (fleet)']:,.0f} pallets / {row['KG to pallet network (fleet)']:,.0f} kg"
    cur = C.get("currency", "£")
    if row["Days an extra truck is cheaper"] == 0:
        cheaper = f"Pallet network ({cur}{row['Pallet network cost (£)']:,.0f} over the sample)"
    elif row["Days an extra truck is cheaper"] == row["Days with orders left over"]:
        cheaper = f"Extra truck ({cur}{row['Extra trucks cost (£)']:,.0f} against {cur}{row['Pallet network cost (£)']:,.0f} pallets)"
    else:
        cheaper = (f"Extra truck on {row['Days an extra truck is cheaper']} days, pallets on the rest "
                   f"({cur}{row['Best mix cost (£)']:,.0f} over the sample)")
    return need, sent, cheaper


def fleet_tables(V, D, n_weeks, extra=None):
    """Fleet allocation per active depot and type, with flags for review; plus the total fleet.

    PXX used: the vehicles used on the XXth percentile day (allocation_spare_pct): XX% of the sample
    days needed that many or fewer. "Spare" when the cap is at least one above it.
    "Short" (trucks): days on which some orders did not fit the fleet and went to the pallet network.
    """
    caps = fleet_caps()
    after = V[V["Plan"] == "After"]
    days = [(w, d) for w in sorted(V["Week"].unique()) for d in DAYS]
    ex = extra.set_index("Depot") if extra is not None and not extra.empty else None
    rows = []
    depots = sorted(set(after["Depot"]) | {d for d in caps if is_active(d)})
    pname = f"P{int(R['allocation_spare_pct'] * 100)} used"
    for depot in depots:
        if not is_active(depot):
            continue
        dd = D[D["Depot"] == depot]
        short_days = int((dd["Over fleet after orders"] > 0).sum())
        short_share = short_days / len(days) if days else 0
        for t in TYPES:
            cap = caps.get(depot, {}).get(t)
            used = (after[(after["Depot"] == depot) & (after["Type"] == t)]
                    .groupby(["Week", "Day"]).size().reindex(days, fill_value=0))
            if cap is None and used.sum() == 0:
                continue
            q = float(used.quantile(R["allocation_spare_pct"]))
            spare = (cap - int(np.ceil(q))) if cap is not None else None
            if cap is None:
                flag = "No cap set"
            elif t in TRUCKS and short_days:
                need = ex.at[depot, "Extra 18t trucks needed"] if ex is not None and depot in ex.index else ""
                flag = f"Short on {short_days} days ({short_share:.0%}): {need}"
            elif spare is not None and spare >= 1 and (t != "Van" or cap > 0):
                flag = f"Spare: {spare} could be released"
            else:
                flag = "Within allocation"
            rows.append({"Depot": depot, "Vehicle type": TYPE_NAME[t], "Cap per day": cap,
                         "Average used": round(used.mean(), 2), pname: round(q, 1),
                         "Most used": int(used.max()), "Days at cap %": (used >= cap).mean() if cap else None,
                         "Days with orders left over %": short_share if t in TRUCKS else None,
                         "Flag (for review, not applied)": flag})
    alloc = pd.DataFrame(rows)

    # Total fleet: sum of caps over active depots (closing excluded); before comparator includes them
    tot = []
    before = V[V["Plan"] == "Before"]
    for t in TYPES:
        cap_after = sum(caps.get(d, {}).get(t, 0) for d in caps if is_active(d))
        before_depots = sorted(before["Depot"].unique())
        uncapped = [d for d in before_depots if caps.get(d, {}).get(t) is None]
        cap_before = sum(caps.get(d, {}).get(t, 0) for d in before_depots)
        ub = before[before["Type"] == t].groupby(["Week", "Day"]).size().reindex(days, fill_value=0)
        ua = after[after["Type"] == t].groupby(["Week", "Day"]).size().reindex(days, fill_value=0)
        tot.append({"Vehicle type": TYPE_NAME[t],
                    "Fleet before (depots operating)": cap_before,
                    "No cap set before": ", ".join(uncapped),
                    "Fleet after (active depots)": cap_after,
                    "Average used before": round(ub.mean(), 2), "Most used before": int(ub.max()),
                    "Average used after": round(ua.mean(), 2), "Most used after": int(ua.max())})
    return alloc, pd.DataFrame(tot)


def actual_vehicles(actual_routes, actual_orders):
    """Real routes as vehicle rows (Plan "Before"), in the same columns as planning_estimate.vehicle_rows."""
    lo = actual_orders[actual_orders["day"].isin(DAYS)]
    g = (lo.groupby(["wk", "depot", "day", "route", "area"])
         .agg(kg=("kg", "sum"), pal=("pal", "sum"), n=("kg", "size")))
    loads = {}
    for (wk, dep, day, route, area), kg, pal, n in zip(g.index, g["kg"], g["pal"], g["n"]):
        loads.setdefault((wk, dep, day, route), {})[area] = (kg, pal, int(n))
    rows = []
    for r in actual_routes:
        t = r["_fill_type"]
        sp = VEHICLE_SPECS[t]
        rows.append({"Week": r["Week"], "Depot": r["Depot"], "Day": r["Day"], "Plan": "Before",
                     "Vehicle": r["Route"], "Type": t, "KG": r["KG"], "Pallets": r["Pallets"],
                     "KG fill %": r["KG"] / sp["kg"], "Pallet fill %": r["Pallets"] / sp["pallets"],
                     "Route km": r["Route km"], "Drops": r["Drops"],
                     "Loads": loads.get((r["Week"], r["Depot"], r["Day"], r["Route"]), {})})
    return rows


# ---- Workbook helpers -----------------------------------------------------------------------------
HEAD_FILL = PatternFill("solid", fgColor="1F4E79")
SUB_FILL = PatternFill("solid", fgColor="D9E2F3")
NOTE_FONT = Font(italic=True, color="595959", size=9)


class Sheet:
    """Writes titled tables down an openpyxl sheet."""

    def __init__(self, wb, title, tab=None, first=False):
        self.ws = wb.active if first else wb.create_sheet()
        self.ws.title = title[:31]
        if tab:
            self.ws.sheet_properties.tabColor = tab
        self.row = 1
        self.widths = {}

    def title(self, text, size=14):
        c = self.ws.cell(self.row, 1, text)
        c.font = Font(bold=True, size=size, color="1F4E79")
        self.row += 2 if size >= 14 else 1

    def text(self, text, italic=False, bold=False):
        c = self.ws.cell(self.row, 1, text)
        c.font = NOTE_FONT if italic else Font(bold=bold)
        c.alignment = Alignment(wrap_text=False)
        self.row += 1

    def gap(self, n=1):
        self.row += n

    def table(self, df, pct=(), num1=(), num2=(), money=(), heading=None, row_formats=None):
        """row_formats: {first-column value: number format} for tables whose rows differ in kind
        (e.g. the monthly view: counts, kg and money in one table)."""
        if heading:
            c = self.ws.cell(self.row, 1, heading)
            c.font = Font(bold=True, size=11)
            self.row += 1
        if df is None or df.empty:
            self.text("No data", italic=True)
            self.gap()
            return
        for j, col in enumerate(df.columns, start=1):
            c = self.ws.cell(self.row, j, str(col))
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = HEAD_FILL
            c.alignment = Alignment(wrap_text=True, vertical="top")
            self.widths[j] = max(self.widths.get(j, 8), min(len(str(col)) * 0.9 + 2, 30))
        self.row += 1
        cur = money_fmt()
        for rec in df.itertuples(index=False):
            for j, (col, val) in enumerate(zip(df.columns, rec), start=1):
                if isinstance(val, (np.floating, float)) and np.isnan(val):
                    val = None
                if isinstance(val, np.generic):
                    val = val.item()
                c = self.ws.cell(self.row, j, val)
                key = rec[list(df.columns).index("Measure")] if "Measure" in df.columns else rec[0]
                rf = row_formats.get(key) if row_formats and col != "Measure" and j > 1 else None
                if isinstance(val, str) and val == "-":
                    c.alignment = Alignment(horizontal="right")
                elif rf and isinstance(val, (int, float)):
                    c.number_format = rf
                elif col in pct:
                    c.number_format = "0.0%"
                elif col in money:
                    c.number_format = cur
                elif col in num2:
                    c.number_format = "#,##0.00"
                elif col in num1:
                    c.number_format = "#,##0.0"
                elif isinstance(val, (int, float)):
                    c.number_format = "#,##0"
                if isinstance(val, str):
                    self.widths[j] = max(self.widths.get(j, 8), min(len(val) + 2, 70))
                else:
                    self.widths[j] = max(self.widths.get(j, 8), 11)
            self.row += 1
        self.gap()

    def finish(self, freeze=None):
        for j, w in self.widths.items():
            self.ws.column_dimensions[get_column_letter(j)].width = w
        if freeze:
            self.ws.freeze_panes = freeze


def money_fmt():
    cur = C.get("currency", "£")
    return f'"{cur}"#,##0.000'


# ---- Sheets ----------------------------------------------------------------------------------------
def band_summary(O, band_of, O_before=None):
    """Average kg and pallets per weekday, by band, depot and plan. Before from O_before (actual orders)."""
    rows = []
    for plan in ["Before", "After"]:
        ov = order_view(O if plan == "After" or O_before is None else O_before, plan)
        if plan == "After":   # show the pallet network as its own line
            pn = O[O["new_day"] == PALLET].rename(columns={"depot": "Depot", "day": "Day"})
            pn = pn.assign(Depot=PALLET)[["Week", "Depot", "Day", "area", "kg", "pal"]]
            ov = pd.concat([ov, pn])
        ov = ov.assign(Band=ov["Week"].map(band_of))
        for band in BANDS:
            b = ov[ov["Band"] == band]
            n = b["Week"].nunique() or 1
            depots = [ALL] + sorted(d for d in b["Depot"].unique() if d != PALLET) + \
                     ([PALLET] if (b["Depot"] == PALLET).any() else [])
            for depot in depots:
                g = b if depot == ALL else b[b["Depot"] == depot]
                if depot == ALL:
                    g = g[g["Depot"] != PALLET]
                for col, label in [("kg", "Weight kg"), ("pal", "Pallets")]:
                    per = g.groupby("Day")[col].sum().reindex(DAYS, fill_value=0) / n
                    rows.append({"Band": band, "Weeks": n, "Depot": depot, "Plan": plan, "Measure": label,
                                 **{d: round(per[d], 0 if col == "kg" else 1) for d in DAYS},
                                 "Week total": round(per.sum(), 0 if col == "kg" else 1)})
    df = pd.DataFrame(rows)
    order = df.assign(_b=df["Band"].map(BANDS.index),
                      _d=df["Depot"].map(lambda d: 0 if d == ALL else 2 if d == PALLET else 1),
                      _p=df["Plan"].map({"Before": 0, "After": 1}))
    return (order.sort_values(["_b", "Measure", "_d", "Depot", "_p"], kind="stable")
            .drop(columns=["_b", "_d", "_p"]))


def origin_split(O, n_weeks):
    """Weight each depot receives from other depots' regions, as % of the originating depot's volume."""
    origin_total = O.groupby("depot")["kg"].sum()
    moved = O[(O["new_depot"] != O["depot"]) & (O["new_depot"] != PALLET)]
    g = (moved.groupby(["new_depot", "depot"]).agg(kg=("kg", "sum"), pal=("pal", "sum"), orders=("kg", "size"))
         .reset_index())
    t1 = pd.DataFrame({
        "Receiving depot": g["new_depot"], "From depot (origin)": g["depot"],
        "Origin status": g["depot"].map(depot_status),
        "KG per week": (g["kg"] / n_weeks).round(0), "Pallets per week": (g["pal"] / n_weeks).round(1),
        "Orders per week": (g["orders"] / n_weeks).round(1),
        "Origin depot KG per week": (g["depot"].map(origin_total) / n_weeks).round(0),
        "% of origin depot's volume": g["kg"] / g["depot"].map(origin_total)})
    t1 = t1.sort_values(["Receiving depot", "KG per week"], ascending=[True, False])

    # Where each depot's volume goes (rows: origin; columns: destination), % of origin volume
    dest = O["new_depot"].where(O["new_depot"] != PALLET, PALLET)
    ct = O.assign(dest=dest).pivot_table(index="depot", columns="dest", values="kg", aggfunc="sum", fill_value=0)
    cols = sorted(c for c in ct.columns if c != PALLET) + ([PALLET] if PALLET in ct.columns else [])
    ct = ct[cols]
    pct = ct.div(ct.sum(axis=1), axis=0)
    t2 = pct.reset_index().rename(columns={"depot": "From depot"})
    t2.insert(1, "KG per week", (ct.sum(axis=1).values / n_weeks).round(0))
    return t1, t2, cols


def size_table(O, drops, n_weeks):
    """Order sizes, and area-visit sizes before and after: how condensing changes small deliveries.

    An area visit is all of one postcode area's orders on one vehicle (each order is still its own drop).
    """
    edges = [0] + list(R["order_size_bands_kg"]) + [np.inf]
    labels = [f"{int(a):,} to {int(b):,} kg" if b != np.inf else f"Over {int(a):,} kg"
              for a, b in zip(edges, edges[1:])]
    labels[0] = f"Up to {int(edges[1]):,} kg"

    def bands(kg):
        return pd.cut(kg, edges, labels=labels, right=True, include_lowest=True)

    t = pd.DataFrame({"Size (kg)": labels})
    o = O[O["day"].isin(DAYS)]
    oc = bands(o["kg"]).value_counts().reindex(labels, fill_value=0)
    t["Orders per week"] = (oc.values / n_weeks).round(1)
    t["Orders %"] = oc.values / max(oc.sum(), 1)
    for plan in ["Before", "After"]:
        d = drops[drops["Plan"] == plan]
        dc = bands(d["kg"]).value_counts().reindex(labels, fill_value=0)
        t[f"Area visits per week {plan.lower()}"] = (dc.values / n_weeks).round(1)
        t[f"Area visits % {plan.lower()}"] = dc.values / max(dc.sum(), 1)
    small = R["small_order_kg"]
    summary = []
    for plan in ["Before", "After"]:
        d = drops[drops["Plan"] == plan]
        summary.append({"Plan": plan, "Area visits per week": round(len(d) / n_weeks, 1),
                        "Orders per area visit": round(d["orders"].sum() / len(d), 2) if len(d) else None,
                        "Average area visit kg": round(d["kg"].mean(), 0) if len(d) else None,
                        f"Area visits up to {small:,} kg %": (d["kg"] <= small).mean() if len(d) else None})
    return t, pd.DataFrame(summary)


def fill_table(V):
    rows = []
    V = V.assign(Fill=np.maximum(V["KG fill %"], V["Pallet fill %"]))
    for depot in [ALL] + sorted(V["Depot"].unique()):
        g = V if depot == ALL else V[V["Depot"] == depot]
        for plan in ["Before", "After"]:
            p = g[g["Plan"] == plan]
            if p.empty:
                continue
            per = p.groupby("Day")["Fill"].mean().reindex(DAYS)
            avg = p["Fill"].mean()
            size = p["Type"].map(lambda t: VEHICLE_SPECS[t]["kg"])
            rows.append({"Depot": "National average" if depot == ALL else depot, "Plan": plan,
                         **{d: per[d] for d in DAYS}, "Average fill": avg,
                         "Fleet fill": (p["Fill"] * size).sum() / size.sum(),
                         "KG fill": p["KG fill %"].mean(), "Pallet fill": p["Pallet fill %"].mean(),
                         "Target": FILL_TARGET, "Gap to target": avg - FILL_TARGET,
                         f"Under {FILL_TARGET:.0%}": (p["Fill"] < FILL_TARGET).mean(),
                         f"Under {FILL_STRETCH:.0%}": (p["Fill"] < FILL_STRETCH).mean(),
                         "Vehicles": len(p)})
    return pd.DataFrame(rows)


def locked_message(path):
    return (f"WARNING: could not open {path}: it is locked, usually because it is open in Excel or "
            "OneDrive is still syncing it. Close it in Excel (or wait for OneDrive) and run again to "
            "include it. The report carries on without it.")


def step_outputs(plan_source):
    """Key figures from each step's own output, for the detail sheet. Missing files are skipped."""
    out = {}
    from common.run_info import depot_file
    assigned = depot_file()                 # DEPOT_OUT (old name DEPOT_ASSIGNED still read)
    if assigned and Path(assigned).exists():
        a = pd.read_csv(assigned, dtype=str, keep_default_na=False, encoding="utf-8-sig")
        if {"Current depot", "Depot"} <= set(a.columns):
            ct = pd.crosstab(a["Current depot"].replace("", "(none)"), a["Depot"])
            out["Depot assignment: postcode areas, current depot (rows) to new depot (columns)"] = \
                ct.reset_index().rename(columns={"Current depot": "Current depot"})
            if "Review" in a.columns:
                rv = a[a["Review"].str.strip() != ""]
                if not rv.empty:
                    out["Depot assignment: areas flagged for review"] = rv[
                        [c for c in ["Postcode Area", "Current depot", "Depot", "Km to depot", "Review"] if c in a.columns]]
    src = Path(plan_source) if plan_source else None
    if src and src.exists():
        from steps import planning_estimate as pe
        try:
            files = list(pe.plan_files(src).values())     # newest plan file per depot
        except PermissionError as e:
            print(locked_message(e.filename))
            files = []
        summ = []
        for f in files:
            try:
                s = pd.read_excel(f, sheet_name="Summary")
                s.insert(0, "File", f.name)
                summ.append(s)
            except PermissionError:
                print(locked_message(f))
            except Exception as e:   # a damaged file should not stop the report
                print(f"Could not read {f.name} Summary: {e}")
        if summ:
            out["Day plan (anneal or sweep) per depot: Summary sheets"] = pd.concat(summ, ignore_index=True)
        folder = src if src.is_dir() else src.parent
        # Sweep comparison: Sweep_<stamp>.xlsx (Sweep_comparison_<stamp>.xlsx in older runs), newest one
        cmp_files = [f for f in folder.glob("Sweep_*.xlsx") if not f.name.startswith("~$")]
        for f in sorted(cmp_files, key=lambda f: f.stat().st_mtime)[-1:]:
            try:
                out[f"Sweep comparison ({f.name})"] = pd.read_excel(f, sheet_name="Summary")
            except PermissionError:
                print(locked_message(f))
    return out


def settings_rows(d=None, prefix=""):
    d = SETTINGS if d is None else d
    rows = []
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and not (prefix.startswith("fleet") or prefix.startswith("vehicles")):
            rows += settings_rows(v, key + ".")
        else:
            rows.append({"Setting": key, "Value": str(v)})
    return rows


# ---- Monthly view --------------------------------------------------------------------------------
VEH_ROWS = ["Total routes", "Deliveries", "Total KG delivered", "Total KM"]
PN_ROWS = ["Pallet network deliveries", "Pallet network pallets", "Pallet network KG",
           "  pallets: area in no plan", "  pallets: over the fleet", "  pallets: over route cap or too big",
           "  pallets: truck under fill target (cheaper by pallet network)"]
INFO_ROWS = ["Sample days in the month"]     # not scaled: how many planned days the month rests on
COST_ROWS = ["Operating cost", "Operating cost per load", "Operating cost per delivery", "Operating cost per KG",
             "Pallet network cost", "Pallet network cost per KG", "Total cost (vehicles + pallet network)",
             "Total cost per KG (all KG)"]
QTY_ROWS = INFO_ROWS + VEH_ROWS + PN_ROWS
MONTH_ROWS = QTY_ROWS + COST_ROWS


def month_budget(year, month):
    """The month's delivery budget ([cost] monthly figure, or annual_total split by working days), or None."""
    if C.get("mode", "annual") == "monthly":
        v = C.get("monthly", {}).get(calendar.month_abbr[month], 0)
        return v or None
    annual = C.get("annual_total", 0)
    return annual / working_days(year) * working_days(year, month) if annual else None


def monthly_view(V, D, O, weeks, actual, pn_before, depot=None):
    """Before and after by calendar month, in the layout of the monthly KPI table: routes, deliveries,
    kg on vehicles and km; the pallet network (orders, pallets, kg); and the estimated cost.

    Only the sample weeks are planned, so each month is the sample days that fall in it, scaled up to the
    month's working days in the budget year (working days / sample days). A month with no sample day shows
    "-" and the total covers the months that have data.
    Vehicle cost: the month's budget makes a cost per route (vehicle_share of it / all depots' routes before)
    and a cost per km (the rest / all depots' km before); cost = routes x cost per route + km x cost per km.
    For all depots that is the budget before and budget x (vehicle_share x routes ratio + rest x km ratio)
    after, as on Detail - Cost; for one depot (depot=...) it shares the budget by its routes and km.
    Pallet network cost = each order's charge (common/pallet_network.py). Pallet network orders count at their own depot.
    Pallet network after = orders whose area is in no plan or that did not fit the fleet or the route cap.
    Returns ([before, after, change] DataFrames with Measure, Jan..Dec, Total), notes."""
    dates = sample_dates(weeks)
    year = int(C.get("budget_year") or dates[0].year)
    day_no = {d: i + 1 for i, d in enumerate(DAYS)}
    rate = C.get("pallet_rate", 0) or 0

    def month_of(week, day):
        y, w = str(week).split("-W")
        return date.fromisocalendar(int(y), int(w), day_no[day]).month

    def months_col(df, day_col="Day"):
        return df.assign(Month=[month_of(w, x) for w, x in zip(df["Week"], df[day_col])]) if len(df) else \
            df.assign(Month=pd.Series(dtype=int))

    v = months_col(V)
    # Sample days = weekdays of the sample weeks that have deliveries (all depots, before), so a bank holiday
    # or a day missing from the orders file is not counted as a day with nothing delivered.
    worked = v[v["Plan"] == "Before"][["Week", "Day", "Month"]].drop_duplicates()
    sample_days = (worked["Month"].value_counts().to_dict() if len(worked)
                   else pd.Series([d.month for d in dates]).value_counts().to_dict())
    d = months_col(D)
    po = O[(O["new_day"] == PALLET) & O["day"].isin(DAYS)] if len(O) else O
    po = months_col(po, "day")                       # orders sent to the pallet network by the plan
    known_before = pn_before is not None and actual  # real routes: pallet network orders from the vehicle column
    pb = months_col(pn_before[pn_before["day"].isin(DAYS)], "day") if known_before else None
    vall = v
    if depot is not None:
        v, d = v[v["Depot"] == depot], d[d["Depot"] == depot] if len(d) else d
        po = po[po["depot"] == depot] if len(po) else po
        pb = pb[pb["depot"] == depot] if pb is not None and len(pb) else pb
    vs = C.get("vehicle_share", 0.7)
    months = [m for m in range(1, 13) if sample_days.get(m)]

    def charge(df):
        """Pallet network charge per order row (charging matrix by district and pallet size)."""
        return pd.Series([pallet_network.order_cost(a, k, p_) for a, k, p_ in zip(df["area"], df["kg"], df["pal"])],
                         index=df.index, dtype=float) if len(df) else pd.Series(dtype=float)
    po = po.assign(_cost=charge(po))
    if pb is not None:
        pb = pb.assign(_cost=charge(pb))
    has_cost_cols = {"Over fleet after cost", "Over route cap after cost"} <= set(d.columns)
    raw = {"Before": {}, "After": {}}
    for m in months:
        scale = working_days(year, m) / sample_days[m]
        dm = d[d["Month"] == m]
        pm = po[po["Month"] == m]
        for plan in raw:
            x = v[(v["Plan"] == plan) & (v["Month"] == m)]
            why = (np.nan, np.nan, np.nan, np.nan)    # pallets by reason, after only
            pn_cost = np.nan
            if plan == "After":
                pn_cost = (pm["_cost"].sum() + dm["Over fleet after cost"].sum() + dm["Over route cap after cost"].sum()
                           + col(dm, "Fill target after cost").sum() if has_cost_cols else np.nan)
                why = (pm["pal"].sum(), dm["Over fleet after pallets"].sum(), dm["Over route cap after pallets"].sum(),
                       col(dm, "Fill target after pallets").sum())
                pn = (len(pm) + dm["Over fleet after orders"].sum() + dm["Over route cap after orders"].sum()
                      + col(dm, "Fill target after orders").sum(),
                      sum(why),
                      pm["kg"].sum() + dm["Over fleet after KG"].sum() + dm["Over route cap after KG"].sum()
                      + col(dm, "Fill target after KG").sum())
            elif actual and not known_before:
                pn = (np.nan, np.nan, np.nan)   # no vehicle column: what went by pallet network is unknown
            elif known_before:
                bm = pb[pb["Month"] == m]
                pn = (len(bm), bm["pal"].sum(), bm["kg"].sum())
                pn_cost = bm["_cost"].sum()
            else:
                pn = (dm["Over fleet before orders"].sum() + dm["Over route cap before orders"].sum(), np.nan,
                      dm["Over fleet before KG"].sum() + dm["Over route cap before KG"].sum())
            q = {"Total routes": len(x), "Deliveries": x["Drops"].sum(), "Total KG delivered": x["KG"].sum(),
                 "Total KM": x["Route km"].sum(), "Pallet network deliveries": pn[0],
                 "Pallet network pallets": pn[1], "Pallet network KG": pn[2],
                 "  pallets: area in no plan": why[0], "  pallets: over the fleet": why[1],
                 "  pallets: over route cap or too big": why[2],
                 "  pallets: truck under fill target (cheaper by pallet network)": why[3], "_pn_cost": pn_cost}
            raw[plan][m] = {k: val * scale for k, val in q.items()}
            raw[plan][m]["Sample days in the month"] = sample_days[m]
        budget = month_budget(year, m)
        allb = vall[(vall["Plan"] == "Before") & (vall["Month"] == m)]
        routes_all, km_all = len(allb) * scale, allb["Route km"].sum() * scale
        if budget and routes_all and km_all:
            per_route, per_km = vs * budget / routes_all, (1 - vs) * budget / km_all
            for q in (raw["Before"][m], raw["After"][m]):
                q["Operating cost"] = q["Total routes"] * per_route + q["Total KM"] * per_km

    def costs(q):
        """Cost rows from the quantities (and Operating cost, if a budget is set)."""
        op = q.get("Operating cost", np.nan)
        pn = q.get("_pn_cost", np.nan)
        if pd.isna(pn) and rate and pd.notna(q["Pallet network pallets"]):
            pn = q["Pallet network pallets"] * rate             # no cost columns (older run): flat rate

        def div(x, y):
            return x / y if y and pd.notna(x) and pd.notna(y) else np.nan
        total = op + (pn if pd.notna(pn) else 0) if pd.notna(op) else np.nan
        all_kg = q["Total KG delivered"] + (q["Pallet network KG"] if pd.notna(q["Pallet network KG"]) else 0)
        return {"Operating cost": op, "Operating cost per load": div(op, q["Total routes"]),
                "Operating cost per delivery": div(op, q["Deliveries"]),
                "Operating cost per KG": div(op, q["Total KG delivered"]),
                "Pallet network cost": pn, "Pallet network cost per KG": div(pn, q["Pallet network KG"]),
                "Total cost (vehicles + pallet network)": total, "Total cost per KG (all KG)": div(total, all_kg)}

    tables = {}
    for plan, data in raw.items():
        cols = {}
        for m in range(1, 13):
            q = data.get(m)
            cols[calendar.month_abbr[m]] = ([q[k] for k in QTY_ROWS] + list(costs(q).values())
                                            if q else [np.nan] * len(MONTH_ROWS))
        tot = {k: (sum(data[m][k] for m in months) if months else np.nan) for k in QTY_ROWS}
        if months and all("Operating cost" in data[m] for m in months):
            tot["Operating cost"] = sum(data[m]["Operating cost"] for m in months)
        tot["_pn_cost"] = sum(data[m].get("_pn_cost", np.nan) for m in months) if months else np.nan
        cols["Total"] = [tot[k] for k in QTY_ROWS] + list(costs(tot).values())
        tables[plan] = pd.DataFrame(cols, index=MONTH_ROWS).astype(float)
    tables["Change"] = tables["After"] - tables["Before"]
    total_name = "Total PA" if len(months) == 12 else f"Total ({len(months)} months)"
    out = []
    for t in tables.values():
        t = t.astype(object)
        for m in range(1, 13):
            if m not in months:
                t[calendar.month_abbr[m]] = "-"          # no sample day in that month
        out.append(t.rename(columns={"Total": total_name}).rename_axis("Measure").reset_index())
    missing = [calendar.month_name[m] for m in range(1, 13) if m not in months]
    has_cost = any(month_budget(year, m) for m in months)
    notes = [f"Only the {len(weeks)} sample weeks are planned. Each month is the sample days in it, scaled up to "
             f"that month's working days in {year} (working days / sample days with deliveries, so days missing from the orders file or bank holidays do not pull a month down). The figures are estimates for "
             "comparing before and after; the sample takes the lightest, middle and busiest weeks.",
             "Routes = vehicles out (one vehicle on one day). Deliveries = orders on vehicles. KG delivered = kg on "
             "vehicles. KM = straight-line route km, as on the summary.",
             "Pallet network after = orders whose postcode area is in no depot's plan, plus orders that did not fit "
             "the fleet or were over the route cap (or too big for a 26t); the 'pallets:' rows split it by reason. "
             "A month resting on few sample days is scaled up more, so one busy day or one very large order moves it "
             "a lot: check 'Sample days in the month', and the Overflow sheet of the Example_weeks workbook for "
             "the orders behind it.",
             (f"Operating cost: before = the month's delivery budget ([cost] in settings.toml); after = that budget x "
              f"({vs:.0%} x routes ratio + {1 - vs:.0%} x km ratio). Cost per load = operating cost / routes."
              if has_cost else "No delivery budget in settings.toml [cost], so the operating cost rows are empty."),
             pallet_network.describe() + ". All costs are estimates, not quotes."]
    if actual and not known_before:
        notes.append(f"Before pallet network is blank: the orders file has no {VEHICLE_COLUMN} column. So 'Total "
                     "cost' before is the vehicles only, and its change includes the whole pallet network cost after.")
    elif actual:
        notes.append(f"Pallet network before = orders whose {VEHICLE_COLUMN} is '{PALLET_VEHICLE}' in the orders "
                     "file; they are not counted as routes.")
    elif len(D):
        notes.append("Before pallet network pallets and cost are blank: only kg and orders are kept for 'before'.")
    if missing:
        notes.append(f"- = no sample days in that month ({', '.join(missing)}). The total covers the "
                     f"{len(months)} months with data.")
    return out, notes


# ---- Build ---------------------------------------------------------------------------------------------
def build(run_dir, stamp, band_of, vehicles, orders_sim, daily, orders_all, plan_source,
          actual_routes=None, actual_orders=None):
    """Write Customer_report_<stamp>.xlsx. Returns its path.

    actual_routes / actual_orders: real routes (planning_estimate.actual_route_rows) and orders of the
    raw orders file in the sample weeks. Given, they are "before"; else the simulated before is used.
    """
    V = pd.DataFrame(vehicles)
    actual = actual_routes is not None and actual_orders is not None and len(actual_routes) > 0
    O_before = None
    if actual:
        V = pd.concat([V[V["Plan"] == "After"], pd.DataFrame(actual_vehicles(actual_routes, actual_orders))],
                      ignore_index=True)
        O_before = actual_orders.rename(columns={"wk": "Week"})
        pn_before = O_before[O_before["pallet_net"]] if "pallet_net" in O_before else None
        O_before = O_before[~O_before["pallet_net"]] if "pallet_net" in O_before else O_before
    if not actual:
        pn_before = None
    O = orders_sim.copy()
    D = pd.DataFrame(daily)
    weeks = sorted(band_of)
    n_weeks = len(weeks)
    n_days = n_weeks * len(DAYS)
    drops = drop_table(V)
    patterns = old_patterns(orders_all)
    M = Measures(O, V, drops, D, patterns, n_weeks, O_before, actual, pn_before)
    mb, ma = M.get("Before"), M.get("After")
    cost, cost_method = cost_rows(mb, ma, weeks)
    extra = extra_vehicle_table(D, [(w, d) for w in weeks for d in DAYS])
    alloc, total_fleet = fleet_tables(V, D, n_weeks, extra)
    t_origin, t_dest, dest_cols = origin_split(O, n_weeks)
    before_source = ("Before = the real routes that ran (raw orders file, Cancelled orders left out)."
                     if actual else
                     "Before = the planning orders packed onto vehicles (no orders file set, CONSOLIDATED_PATH).")

    wb = Workbook()

    # ---- 1. Customer summary (front) ----
    s = Sheet(wb, "Customer summary", tab="2E7D32", first=True)
    s.title("Delivery plan: before and after")
    s.text(R["scenario"])
    dates = sample_dates(weeks)
    s.text(f"Order data as at {SETTINGS['data']['source_date']}. "
           f"Sample: {n_weeks} weeks ({min(dates):%d %b %Y} to {max(dates):%d %b %Y}): the 10 lightest, "
           f"10 middle and 10 busiest weeks by weight. {before_source}", italic=True)
    s.gap()

    rows = []
    for key, label, kind, dec, note in MEASURES:
        b, a = mb[key], ma[key]
        rows.append({"Measure": label, "Before": b, "After": a, "Change": change(b, a, kind), "What it means": note,
                     "_kind": kind})
    rows.insert(6, {"Measure": "Fill target", "Before": FILL_TARGET, "After": FILL_TARGET, "Change": None,
                    "What it means": f"Working target {FILL_TARGET:.0%}, stretch {FILL_STRETCH:.0%}", "_kind": "pct"})
    if cost:
        cur = C.get("currency", "£")
        for key, label in [("cost_kg", f"Cost per kg ({cur})"), ("cost_pallet", f"Cost per pallet ({cur})")]:
            b, a = cost[key]
            rows.append({"Measure": label, "Before": b, "After": a, "Change": a - b,
                         "What it means": "Estimate from the delivery budget; see Detail - Cost", "_kind": "money"})
    df = pd.DataFrame(rows)
    _write_measure_table(s, df, "Key measures (all depots)")

    # depot table
    caps = fleet_caps()
    ex = {r["Depot"]: r for r in extra.to_dict("records")} if not extra.empty else {}
    drow = []
    for depot in sorted(set(V["Depot"])):
        b, a = M.get("Before", depot), M.get("After", depot)
        cap = caps.get(depot)
        need, sent, cheaper = extra_summary(ex.get(depot), n_days, n_weeks) if is_active(depot) else ("", "", "")
        drow.append({"Depot": depot, "Status": depot_status(depot),
                     "KG per week before": round(b["kg_week"]), "KG per week after": round(a["kg_week"]),
                     "Change %": (a["kg_week"] / b["kg_week"] - 1) if b["kg_week"] else None,
                     "Vehicles per day before": round(b["veh_day"], 1),
                     "Vehicles per day after": round(a["veh_day"], 1),
                     "Fleet per day": sum(cap.values()) if cap and is_active(depot) else None,
                     "Drops per vehicle before": round(b["drops_veh"], 1) if pd.notna(b["drops_veh"]) else None,
                     "Drops per vehicle after": round(a["drops_veh"], 1) if pd.notna(a["drops_veh"]) else None,
                     "Fill before": b["fill"], "Fill after": a["fill"],
                     "Pallet network kg per week before": (round(b["pn_kg_week"]) if pd.notna(b["pn_kg_week"])
                                                           else None),
                     "Pallet network kg per week after": round(a["pn_kg_week"]),
                     "Extra vehicles needed (after)": need,
                     "Sent to pallet network (fleet, sample)": sent,
                     f"Cheaper: pallet network or {C.get('currency', '£')}{VEHICLE_DAY:,.0f}/truck-day": cheaper})
    s.table(pd.DataFrame(drow), pct=("Change %", "Fill before", "Fill after"),
            num1=("Vehicles per day before", "Vehicles per day after",
                  "Drops per vehicle before", "Drops per vehicle after"),
            heading="By depot")

    s.title("In plain words", size=11)
    for line in plain_words(M, mb, ma, t_dest, dest_cols, n_weeks, cost, extra):
        s.text("• " + line)
    s.gap()
    s.title("How these figures are measured", size=11)
    for line in [
        "Before: the real routes that ran in the sample weeks, from the raw orders file, Cancelled orders left out "
        "(vehicles = routes, actual kg, drops = orders). After: each order on its new depot and the postcode "
        "area's new day, packed onto vehicles by the planner.",
        "Every order is a drop: three orders in SA3 on one vehicle are three drops. Days per area and "
        "duplicate visits are measured by postcode area.",
        "Kilometres are straight-line distances, depot to each delivery postcode and back, worked out the same "
        "way before and after. Road distances are longer; use the figures to compare, not as mileage.",
        f"Extra vehicles: on days where orders did not fit the fleet, the day was planned again with up to "
        f"{EXTRA_MAX} extra 18t trucks. Cost compares the pallet network charge (see Detail - Cost) "
        f"against {C.get('currency', '£')}{VEHICLE_DAY:,.0f} per extra truck per day.",
        f"Fill is the higher of each vehicle's weight fill and pallet fill. Target {FILL_TARGET:.0%}, stretch "
        f"{FILL_STRETCH:.0%}. In the new plan, vehicles under the target were first merged with others or moved to a "
        f"smaller vehicle; a truck still under it went by pallet network only where that was cheaper than "
        f"{C.get('currency', '£')}{VEHICLE_DAY:,.0f} a truck-day.",
        f"A postcode area's usual days are the weekdays that carried at least {R['old_pattern_min_share']:.0%} "
        "of its weight across the order file.",
        "Closing depots appear in 'before' only, as a comparator. Volume to the pallet network is not on vehicles.",
        "Detail sheets behind this one are working figures for the planning team.",
    ]:
        s.text(line, italic=True)
    s.ws.column_dimensions["A"].width = 48
    s.finish()

    # ---- 1b. Monthly view ----
    s = Sheet(wb, "Monthly view", tab="2E7D32")
    s.title("Month by month: before and after")
    (mv_b, mv_a, mv_c), mv_notes = monthly_view(V, D, O, weeks, actual, pn_before)
    cur = C.get("currency", "£")
    fmts = {k: "#,##0" for k in QTY_ROWS}
    fmts.update({k: f'"{cur}"#,##0' for k in COST_ROWS})
    fmts.update({k: f'"{cur}"0.000' for k in COST_ROWS if k.endswith("per KG") or k.endswith("(all KG)")})
    s.table(mv_b, heading="Before", row_formats=fmts)
    s.table(mv_a, heading="After", row_formats=fmts)
    s.table(mv_c, heading="Change (after - before)", row_formats=fmts)
    for line in mv_notes:
        s.text(line, italic=True)
    s.text("By depot: see the Monthly view by depot sheet (filter on Depot and Plan).", italic=True)
    s.finish(freeze="B1")
    s.ws.column_dimensions["A"].width = 30

    # one long table, every depot (and all depots), for filtering in Excel and the depot picker in the app
    s = Sheet(wb, "Monthly view by depot", tab="2E7D32")
    s.title("Month by month by depot: before and after")
    long = []
    for dep in [None] + sorted(set(V["Depot"])):
        tabs, _ = monthly_view(V, D, O, weeks, actual, pn_before, depot=dep)
        for plan, t in zip(["Before", "After", "Change"], tabs):
            long.append(t.assign(Depot=dep or ALL, Plan=plan))
    long = pd.concat(long, ignore_index=True)
    long = long[["Depot", "Plan"] + [c for c in long.columns if c not in ("Depot", "Plan")]]
    first = s.row
    s.table(long, row_formats=fmts)
    s.ws.auto_filter.ref = f"A{first}:{get_column_letter(len(long.columns))}{first + len(long)}"
    s.text("A depot's operating cost is its share of the budget: its routes x the cost per route plus its km x the "
           "cost per km, both from all depots' 'before' that month. Pallet network orders count at the depot whose "
           "area they are in (before) or that could not carry them (after, over fleet or route cap). Notes as on "
           "the Monthly view sheet.", italic=True)
    s.finish(freeze=f"D{first + 1}")

    # ---- 2. Summary by band ----
    s = Sheet(wb, "Summary", tab="1F4E79")
    s.title("Average weight and pallets per weekday: lightest, middle and busiest 10 weeks")
    s.text("Averages per week within each band. After = new depot and new day; the pallet network is shown "
           "as its own line and is not in 'All depots'.", italic=True)
    s.gap()
    s.table(band_summary(O, band_of, O_before))
    s.finish(freeze="A4")

    # ---- 3. Origin split ----
    s = Sheet(wb, "Origin split", tab="1F4E79")
    s.title("Weight taken from other regions")
    s.text("Per receiving depot: weight it takes on from other depots' current areas, as a share of the "
           "originating depot's total volume (sample weeks, weekdays).", italic=True)
    s.gap()
    s.table(t_origin, pct=("% of origin depot's volume",), heading="By receiving depot")
    s.table(t_dest, pct=tuple(dest_cols), heading="Where each depot's current volume goes (share of its volume)")
    s.finish()

    # ---- 4. Order sizes ----
    s = Sheet(wb, "Order sizes", tab="1F4E79")
    sizes, size_sum = size_table(O, drops, n_weeks)
    s.title("Order sizes, and how condensing changes them")
    s.text("Orders are unchanged by the plan, and each order is a drop. An area visit is all of one postcode "
           "area's orders on one vehicle: with fewer delivery days, small orders combine into larger visits.",
           italic=True)
    s.gap()
    s.table(sizes, pct=("Orders %", "Area visits % before", "Area visits % after"))
    s.table(size_sum, pct=tuple(c for c in size_sum.columns if c.endswith("%")), num2=("Orders per area visit",))
    s.finish()

    # ---- 5. Fill ----
    s = Sheet(wb, "Fill", tab="1F4E79")
    s.title(f"Average vehicle fill per day against the {FILL_TARGET:.0%} target")
    s.text("Fill per vehicle = the higher of its kg fill and pallet fill (as in the planning sheets). "
           "Averaged over every vehicle on that weekday in the sample. As high as possible is better. "
           "Fleet fill counts each vehicle by its size, so a near-empty van weighs less than a near-empty 26t. "
           f"Under {FILL_TARGET:.0%} / {FILL_STRETCH:.0%}: share of vehicles below the target and the stretch target.",
           italic=True)
    s.gap()
    ft = fill_table(V)
    s.table(ft, pct=tuple(DAYS) + ("Average fill", "Fleet fill", "KG fill", "Pallet fill", "Target", "Gap to target",
                                   f"Under {FILL_TARGET:.0%}", f"Under {FILL_STRETCH:.0%}"))
    s.finish()

    # ---- Detail sheets ----
    s = Sheet(wb, "Detail - Measures by depot", tab="808080")
    s.title("DETAIL (working): service and efficiency measures per depot")
    rows = []
    for depot in [None] + sorted(set(V["Depot"])):
        b, a = M.get("Before", depot), M.get("After", depot)
        for key, label, kind, dec, note in MEASURES + [
                ("kg_fill", "KG fill", "pct", 1, ""), ("pal_fill", "Pallet fill", "pct", 1, ""),
                ("fleet_overflow_kg_week", "KG per week over fleet (to pallet network)", "int", 0, ""),
                ("routecap_overflow_kg_week", "KG per week over route cap (to pallet network)", "int", 0, "")]:
            rows.append({"Depot": depot or ALL, "Measure": label, "Before": b[key], "After": a[key],
                         "Change": change(b[key], a[key], kind), "_kind": kind})
    _write_measure_table(s, pd.DataFrame(rows), None, depot_col=True)
    s.finish(freeze="A3")

    s = Sheet(wb, "Detail - Fleet allocation", tab="808080")
    s.title("DETAIL (working): fleet allocation, for review")
    s.text("Flags suggest where vehicles could move between depots. Nothing is moved automatically: "
           "moves are a planning decision.", italic=True)
    pname = f"P{int(R['allocation_spare_pct'] * 100)}"
    s.text(f"{pname} used: the vehicles used on the {R['allocation_spare_pct']:.0%} day, i.e. on "
           f"{R['allocation_spare_pct']:.0%} of the {n_days} sample days the depot used this many or fewer. "
           f"Spare: the cap is at least one vehicle above it, so one could be released.", italic=True)
    s.text("Short: days on which some orders did not fit the trucks available and went to the pallet network. "
           "The planner never plans more vehicles than the cap, so 'after' vehicles always look within the cap; "
           "the orders that did not fit are what this measures.", italic=True)
    s.gap()
    s.table(total_fleet, heading="Total fleet: sum of per-depot caps (closing depots excluded after)")
    s.table(alloc, pct=("Days at cap %", "Days with orders left over %"), heading="By depot and vehicle type (after)")
    cur = C.get("currency", "£")
    s.title("Extra vehicles or pallet network", size=11)
    s.text(f"Each day with orders left over was planned again with 1 to {EXTRA_MAX} extra 18t trucks; the fewest "
           f"that carry everything is the extra trucks needed. Pallet network: its charge for those orders ({PN_NOTE}); "
           f"extra truck {cur}{VEHICLE_DAY:,.0f} per day ([cost] extra_vehicle_day). Best mix takes the "
           f"cheaper on each day. A day {EXTRA_MAX} extra trucks do not clear is costed at the pallet network.",
           italic=True)
    s.text("Tight days: the trucks only fitted after stretching the added-km limit or merging trucks; nothing "
           "was left over. Orders over the route cap are too far for any truck within the cap, so an extra truck "
           "does not help them; they are listed apart.", italic=True)
    s.table(extra, pct=("Days %",), heading="By depot (after, sample weeks)")
    s.finish()

    s = Sheet(wb, "Detail - Cost", tab="808080")
    s.title("DETAIL (working): cost per kg and per pallet")
    s.text(cost_method, italic=True)
    if cost:
        cur = C.get("currency", "£")
        crow = [{"Item": f"Budget for the sample ({cur})", "Before": cost["cost_sample"][0], "After": cost["cost_sample"][1]},
                {"Item": f"Cost per kg ({cur})", "Before": cost["cost_kg"][0], "After": cost["cost_kg"][1]},
                {"Item": f"Cost per pallet ({cur})", "Before": cost["cost_pallet"][0], "After": cost["cost_pallet"][1]}]
        qrow = [{"Item": "KG on vehicles in the sample", "Before": mb["kg_week"] * n_weeks, "After": ma["kg_week"] * n_weeks},
                {"Item": "Pallets on vehicles in the sample", "Before": mb["pal_week"] * n_weeks, "After": ma["pal_week"] * n_weeks},
                {"Item": "Vehicle-days per week", "Before": mb["veh_week"], "After": ma["veh_week"]},
                {"Item": "Route km per week", "Before": mb["km_week"], "After": ma["km_week"]}]
        s.text(before_source, italic=True)
        s.gap()
        s.table(pd.DataFrame(crow), money=("Before", "After"))
        s.table(pd.DataFrame(qrow), num1=("Before", "After"), heading="Basis")
    if not extra.empty:
        s.table(extra[["Depot", "Days with orders left over", "Extra truck-days (sample)",
                       "Pallets to pallet network (fleet)", "Pallet network cost (£)", "Extra trucks cost (£)",
                       "Best mix cost (£)", "Best mix per week (£)"]],
                heading=f"Orders that did not fit the fleet (after): pallet network charge against "
                        f"{cur}{VEHICLE_DAY:,.0f} per extra truck-day; see Detail - Fleet allocation")
    rule_cmp = overflow_rule_table(D)
    if not rule_cmp.empty:
        s.text(f"Which orders go to the pallet network when a depot's trucks are full: [cost] overflow_rule = "
               f"{OVERFLOW_RULE!r}. 'cost' keeps the orders that cost most on the network per share of a truck on "
               "the trucks and sends the cheapest; 'smallest_first' places the smallest orders again first, so the "
               "largest are sent. Both are worked out on the same days; the rule in use sets every other figure.",
               italic=True)
        s.table(rule_cmp, heading="Pallet network cost of orders over the fleet, by rule (after, sample weeks)")
    s.text(pallet_network.describe(), italic=True)
    s.finish()

    s = Sheet(wb, "Detail - Step outputs", tab="808080")
    s.title("DETAIL (working): figures from each step's own output")
    s.text(f"Plan used: {plan_source}", italic=True)
    s.gap()
    for heading, t in step_outputs(plan_source).items():
        s.table(t, heading=heading)
    s.finish()

    s = Sheet(wb, "Detail - Settings", tab="808080")
    s.title("DETAIL (working): settings used for this run")
    s.text(f"From {SETTINGS_PATH}", italic=True)
    s.gap()
    s.table(pd.DataFrame(settings_rows()))
    s.finish()

    out = Path(run_dir) / f"Customer_report_{stamp}.xlsx"
    wb.save(out)
    return out


def _write_measure_table(s, df, heading, depot_col=False):
    """Before / After / Change columns formatted per row (percent, number or money)."""
    if heading:
        c = s.ws.cell(s.row, 1, heading)
        c.font = Font(bold=True, size=11)
        s.row += 1
    cols = (["Depot"] if depot_col else []) + ["Measure", "Before", "After", "Change"] + \
           (["What it means"] if "What it means" in df.columns else [])
    for j, col in enumerate(cols, start=1):
        c = s.ws.cell(s.row, j, col)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = HEAD_FILL
        s.widths[j] = max(s.widths.get(j, 8), 14 if col in ("Before", "After", "Change") else 20)
    s.row += 1
    fmt = {"pct": "0.0%", "num": "#,##0.0", "int": "#,##0", "money": money_fmt()}
    for rec in df.to_dict("records"):
        for j, col in enumerate(cols, start=1):
            val = rec.get(col)
            if isinstance(val, float) and np.isnan(val):
                val = None
            if isinstance(val, np.generic):
                val = val.item()
            if col == "Change" and rec["_kind"] == "pct" and val is not None:
                c = s.ws.cell(s.row, j, val * 100)          # percentage points
                c.number_format = '+0.0" pts";-0.0" pts";0.0" pts"'
                continue
            c = s.ws.cell(s.row, j, val)
            if col in ("Before", "After", "Change"):
                c.number_format = fmt[rec["_kind"]] if not (col == "Change" and rec["_kind"] == "num") else "+#,##0.0;-#,##0.0"
            if isinstance(val, str):
                s.widths[j] = max(s.widths.get(j, 8), min(len(val) + 2, 90))
        s.row += 1
    s.gap()


def plain_words(M, mb, ma, t_dest, dest_cols, n_weeks, cost, extra=None):
    lines = []
    for depot in CLOSING_DEPOTS:
        row = t_dest[t_dest["From depot"] == depot]
        if row.empty:
            continue
        r = row.iloc[0]
        parts = [f"{r[c]:.0%} to {c}" for c in dest_cols if c != depot and r.get(c, 0) >= 0.005]
        lines.append(f"{depot} closes. Its {r['KG per week']:,.0f} kg a week goes " + ", ".join(parts) + ".")
    for depot in LOCKED_DEPOTS:
        b, a = M.get("Before", depot), M.get("After", depot)
        if b["kg_week"]:
            lines.append(f"{depot}: weekly weight on its vehicles goes from {b['kg_week']:,.0f} kg to "
                         f"{a['kg_week']:,.0f} kg ({a['kg_week'] / b['kg_week'] - 1:+.0%}).")
    lines.append(f"Each postcode area is served on {ma['days_covered']:.1f} days a week on average, "
                 f"against {mb['days_covered']:.1f} now.")
    lines.append(f"{ma['stability']:.0%} of the weight is delivered on a day the area already has today "
                 f"({mb['stability']:.0%} now).")
    lines.append(f"Vehicles per day: {ma['veh_day']:.1f} against {mb['veh_day']:.1f} now; "
                 f"{ma['drops_veh']:.1f} drops (orders) per vehicle against {mb['drops_veh']:.1f}.")
    lines.append(f"Average fill {ma['fill']:.0%} against {mb['fill']:.0%} now (target {FILL_TARGET:.0%}).")
    lines.append(f"Kilometres per tonne: {ma['km_tonne']:.1f} against {mb['km_tonne']:.1f} now.")
    lines.append(f"Areas visited by more than one vehicle on the same day: {ma['multi_share']:.0%} of area-days, "
                 f"against {mb['multi_share']:.0%} now.")
    if extra is not None and not extra.empty:
        cur = C.get("currency", "£")
        for r in extra.to_dict("records"):
            if r["Days with orders left over"]:
                lines.append(f"{r['Depot']}: on {r['Days with orders left over']} of {n_weeks * len(DAYS)} days some "
                             f"orders did not fit its trucks ({r['Pallets to pallet network (fleet)']:,.0f} pallets over "
                             f"the sample); {r['Extra 18t trucks needed']}. Cheapest cover {cur}"
                             f"{r['Best mix per week (£)']:,.0f} a week.")
    if cost:
        cur = C.get("currency", "£")
        lines.append(f"Estimated cost per kg {cur}{cost['cost_kg'][1]:.3f} against {cur}{cost['cost_kg'][0]:.3f} now; "
                     f"per pallet {cur}{cost['cost_pallet'][1]:.2f} against {cur}{cost['cost_pallet'][0]:.2f}.")
    return lines
