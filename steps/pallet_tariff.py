"""Pallet network analysis and a suggested customer tariff for paid deliveries.

Porcelanosa want to offer customers a paid delivery outside the planned delivery days. This works out what
such a delivery costs on the pallet network today, and suggests a charge per delivery for:
    Oversized pallet, Euro pallet, Small pallet, Single box.

Actual usage: orders whose vehicle column ([data] vehicle_column) is the pallet network vehicle
([data] pallet_network_vehicle), Cancelled left out. A delivery is one drop: the same delivery postcode
on the same date (the postcode district when the postcode is blank). Each order is charged from the
charging matrix (common/pallet_network.py: per pallet by postcode and pallet size, pallets rounded up,
size by weight per pallet); a delivery's charge is the sum of its orders.

Delivery types (settings.toml [pallet_tariff]):
    Oversized pallet  any pallet over oversize_kg_per_pallet kg (height is not in the orders file).
                      The matrix has no oversize price, so it is charged as a full pallet, plus
                      oversize_uplift_pct if set.
    Euro pallet       largest pallet in the delivery is a full pallet (over 500 kg)
    Small pallet      largest pallet is in small_pallet_sizes (default quarter and half, up to 500 kg)
    Single box        a standard parcel, parcel_rate (not in the matrix)
The suggested charge = network charge (average per delivery of that type, or per pallet with
basis = "pallet") + admin fee (admin_pct of it), shown as a separate line: the fee covers the extra
admin, packing and handling of a pallet outside the usual process. It is not a margin for DHL.

Planned: the orders a run's plan sends by pallet network (sheet "Pallet network after" of its
Example_weeks workbook: areas in no plan and overflow), each order counted as one delivery.

Used by the app's Pallet network page (ui/pallet_page.py), which also exports the workbook.
"""
import io
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # project root: common/, steps/, settings.py
from common import pallet_network as pn
from settings import SETTINGS, TEAM_CODES

T = SETTINGS.get("pallet_tariff", {})
DATA = SETTINGS.get("data", {})
CURRENCY = SETTINGS.get("cost", {}).get("currency", "£")

# Raw file columns, as planning_estimate.load_orders reads them (positions are 0-based: I, J, K, Y, AN)
DATE_COL, KG_COL, PAL_COL, TEAM_COL, AREA_COL = 8, 9, 10, 24, 39
POSTCODE_NAME, STATE_NAME = "dropoffPostCode", "stateText"
VEHICLE_NAME = DATA.get("vehicle_column", "vehicleName")
PALLET_VEHICLE = DATA.get("pallet_network_vehicle", "Pallet Network Vehicle")

TYPES = ["Oversized pallet", "Euro pallet", "Small pallet", "Single box"]
DEFAULT_NOTE = ("The admin fee covers the additional admin, packing and handling needed to send a delivery by "
                "pallet network outside the usual delivery process. It covers DHL's internal costs and is not a "
                "margin or benefit for DHL.")


def options(**over):
    """Tariff settings from [pallet_tariff], with any given values (from the page) on top."""
    o = {
        "admin_pct": float(T.get("admin_pct", 0) or 0),
        "parcel_rate": float(T.get("parcel_rate", 6.95) or 0),
        "basis": str(T.get("basis", "delivery")).strip().lower(),
        "oversize_kg": float(T.get("oversize_kg_per_pallet", 1000) or 0),
        "oversize_uplift_pct": float(T.get("oversize_uplift_pct", 0) or 0),
        "small_sizes": [s.strip().capitalize() for s in T.get("small_pallet_sizes", ["Quarter", "Half"])],
        "service": str(T.get("service", pn.SERVICE)).strip(),
        "note": str(T.get("admin_note", "") or DEFAULT_NOTE).strip(),
    }
    o.update({k: v for k, v in over.items() if v is not None})
    if o["basis"] not in ("delivery", "pallet"):
        raise ValueError(f'[pallet_tariff] basis must be "delivery" or "pallet", not {o["basis"]!r}')
    return o


# ---- Orders ---------------------------------------------------------------------------------------
def _num(s):
    return pd.to_numeric(s.astype(str).str.replace(",", "", regex=False).str.strip(), errors="coerce").fillna(0.0)


def load_actual(path):
    """Pallet network orders from a raw-format orders csv: date, depot, district, postcode, kg, pallets.
    Returns (orders, notes). Raises ValueError when the file has no vehicle column."""
    raw = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    cols = {c.strip(): c for c in raw.columns}
    if VEHICLE_NAME not in cols:
        raise ValueError(f"No '{VEHICLE_NAME}' column in {Path(path).name}, so pallet network orders cannot be "
                         "found ([data] vehicle_column).")
    notes = [f"Orders file: {Path(path).name}, {len(raw):,} rows"]
    keep = raw[cols[VEHICLE_NAME]].str.strip().str.casefold() == PALLET_VEHICLE.strip().casefold()
    if STATE_NAME in cols:
        cancelled = raw[cols[STATE_NAME]].str.strip().eq("Cancelled")
        if (keep & cancelled).any():
            notes.append(f"Cancelled pallet network orders left out: {int((keep & cancelled).sum()):,}")
        keep &= ~cancelled
    r = raw[keep]
    o = pd.DataFrame({
        "date": pd.to_datetime(r.iloc[:, DATE_COL].str.strip(), format="%Y%m%d", errors="coerce"),
        "team": r.iloc[:, TEAM_COL].str.strip(),
        "district": r.iloc[:, AREA_COL].str.strip().str.upper(),
        "postcode": (r[cols[POSTCODE_NAME]].str.upper().str.replace(r"\s+", "", regex=True)
                     if POSTCODE_NAME in cols else ""),
        "kg": _num(r.iloc[:, KG_COL]),
        "pal": _num(r.iloc[:, PAL_COL]),
    })
    bad = o["date"].isna()
    if bad.any():
        notes.append(f"Pallet network orders with no readable date left out: {int(bad.sum()):,}")
    o = o[~bad].copy()
    o["depot"] = o["team"].map(TEAM_CODES).fillna(o["team"].radd("Team "))
    o["delivery"] = (o["date"].dt.strftime("%Y-%m-%d") + "|"
                     + o["postcode"].where(o["postcode"].astype(str) != "", o["district"]))
    notes.append(f"Pallet network orders ({VEHICLE_NAME} = '{PALLET_VEHICLE}'): {len(o):,}, "
                 f"{o['delivery'].nunique():,} deliveries")
    return o.reset_index(drop=True), notes


def load_planned(xlsx):
    """Orders a run's plan sends by pallet network (Example_weeks sheet 'Pallet network after').
    Returns (orders, weeks, notes), or (None, 0, notes) when the workbook has no such sheet."""
    try:
        d = pd.read_excel(xlsx, sheet_name="Pallet network after")
    except ValueError:
        return None, 0, ["This run's workbook has no 'Pallet network after' sheet: rebuild its report "
                         "(Results page) with the latest code."]
    weeks = int(pd.read_excel(xlsx, sheet_name="Weeks")["Week ID"].nunique())
    if d.empty:
        return d, weeks, ["The plan sends no orders by pallet network in the sample weeks."]
    o = pd.DataFrame({"depot": d["Depot"].astype(str), "district": d["District"].astype(str).str.upper(),
                      "kg": d["KG"].astype(float), "pal": d["Pallets"].astype(float),
                      "reason": d["Reason"].astype(str), "week": d["Week"].astype(str)})
    o["delivery"] = np.arange(len(o)).astype(str)        # planned orders: each one is a delivery
    return o, weeks, [f"Plan: {Path(xlsx).name}, {len(o):,} pallet network orders in {weeks} sample weeks "
                      "(each counted as one delivery)"]


# ---- Charges --------------------------------------------------------------------------------------
def charge_orders(o, service, opts):
    """Adds per order: pallets (rounded up), size, kg per pallet, oversize flag, charge, priced from matrix."""
    o = o.copy()
    sized = [pn.size_of(k, p) for k, p in zip(o["kg"], o["pal"])]
    o["pallets"] = [n for n, _ in sized]
    o["size"] = [s for _, s in sized]
    o["kg_per_pallet"] = o["kg"] / o["pallets"]
    o["oversize"] = (o["kg_per_pallet"] > opts["oversize_kg"]) if opts["oversize_kg"] else False
    prices, miss = [], 0
    for dist, size in zip(o["district"], o["size"]):
        p = pn.price(dist, size, service)
        if p is None:
            miss += 1
            p = pn.FLAT
        prices.append(p)
    o["price_per_pallet"] = prices
    o["charge"] = o["pallets"] * o["price_per_pallet"]
    o.attrs["misses"] = miss
    return o


RANK = {"Quarter": 0, "Half": 1, "Full": 2}


def deliveries(o, opts):
    """One row per delivery: depot, pallets, kg, charge, largest pallet size, type."""
    g = o.groupby("delivery", sort=False)
    d = pd.DataFrame({
        "depot": g["depot"].first(), "district": g["district"].first(),
        "orders": g.size(), "pallets": g["pallets"].sum(), "kg": g["kg"].sum(), "charge": g["charge"].sum(),
        "largest": g["size"].agg(lambda s: max(s, key=RANK.get)), "oversize": g["oversize"].any(),
    })
    if "date" in o:
        d["date"] = g["date"].first()
    d["type"] = np.where(d["oversize"], "Oversized pallet",
                         np.where(d["largest"].isin(opts["small_sizes"]), "Small pallet", "Euro pallet"))
    return d.reset_index()


def usage_summary(d, weeks):
    """Headline figures of pallet network use (list of {Measure, Value})."""
    n = len(d)
    rows = [("Deliveries", n), ("Orders", int(d["orders"].sum()) if n else 0),
            ("Pallets (rounded up per order)", int(d["pallets"].sum()) if n else 0),
            ("Weight, kg", round(d["kg"].sum()) if n else 0),
            ("Weeks in the data", weeks),
            ("Deliveries per week", round(n / weeks, 1) if weeks else None),
            ("Total network charge", round(d["charge"].sum(), 2) if n else 0),
            ("Average charge per delivery", round(d["charge"].mean(), 2) if n else None),
            ("Average charge per pallet", round(d["charge"].sum() / d["pallets"].sum(), 2) if n else None),
            ("Average pallets per delivery", round(d["pallets"].mean(), 2) if n else None),
            ("Average kg per delivery", round(d["kg"].mean()) if n else None)]
    return pd.DataFrame(rows, columns=["Measure", "Value"])


def by_group(d, col, order=None):
    """Deliveries, pallets, charge and averages per value of col (type, depot, largest pallet)."""
    if d.empty:
        return pd.DataFrame()
    g = d.groupby(col)
    t = pd.DataFrame({"Deliveries": g.size(), "Pallets": g["pallets"].sum(), "kg": g["kg"].sum().round(0),
                      "Total charge": g["charge"].sum().round(2)})
    t["Average per delivery"] = (t["Total charge"] / t["Deliveries"]).round(2)
    t["Average per pallet"] = (t["Total charge"] / t["Pallets"]).round(2)
    t["Pallets per delivery"] = (t["Pallets"] / t["Deliveries"]).round(2)
    t["Share of deliveries"] = (t["Deliveries"] / t["Deliveries"].sum()).round(3)
    if order:
        t = t.reindex([x for x in order if x in t.index] + [x for x in t.index if x not in order])
    t.loc["Total"] = [t["Deliveries"].sum(), t["Pallets"].sum(), t["kg"].sum(), t["Total charge"].sum(),
                      round(t["Total charge"].sum() / t["Deliveries"].sum(), 2),
                      round(t["Total charge"].sum() / t["Pallets"].sum(), 2),
                      round(t["Pallets"].sum() / t["Deliveries"].sum(), 2), 1.0]
    t[["Deliveries", "Pallets"]] = t[["Deliveries", "Pallets"]].astype(int)
    return t.reset_index().rename(columns={col: {"type": "Delivery type", "depot": "Depot",
                                                 "largest": "Largest pallet"}.get(col, col)})


def _matrix_average(o, size, service):
    """Average matrix price for one pallet of this size, over the districts of the actual deliveries
    (weighted by deliveries), for a type with no deliveries of its own."""
    ds = o.drop_duplicates("delivery")["district"]
    p = [pn.price(x, size, service) for x in ds]
    p = [x if x is not None else pn.FLAT for x in p]
    return float(np.mean(p)) if p else (pn.FLAT if pn.FLAT else None)


def tariff(o, d, service, opts, kind="actual"):
    """Suggested customer charge per delivery type: network charge, admin fee (separate), total."""
    pct = opts["admin_pct"] / 100
    per = "delivery" if opts["basis"] == "delivery" else "pallet"
    rows = []
    small_top = max(opts["small_sizes"], key=RANK.get) if opts["small_sizes"] else "Half"
    covers = {
        "Oversized pallet": (f"Any pallet over {opts['oversize_kg']:,.0f} kg (height is not in the data); charged by the "
                             "network as a full pallet" + (f", plus {opts['oversize_uplift_pct']:g}% for oversize"
                                                          if opts["oversize_uplift_pct"] else "")),
        "Euro pallet": "Full pallet, over 500 kg (matrix 'Full')",
        "Small pallet": ("Up to " + ("250" if small_top == "Quarter" else "500") + " kg per pallet (matrix "
                         + " / ".join(f"'{s}'" for s in sorted(opts["small_sizes"], key=RANK.get)) + ")"),
        "Single box": "A single box sent as a standard parcel (not on the pallet network)",
    }
    for typ in TYPES:
        if typ == "Single box":
            base, n, pals, src = opts["parcel_rate"], None, None, "Standard parcel rate"
        else:
            x = d[d["type"] == typ]
            n = len(x)
            if n:
                base = x["charge"].mean() if per == "delivery" else x["charge"].sum() / x["pallets"].sum()
                pals = x["pallets"].mean()
                src = (f"Average of {n:,} {kind} deliveries" if per == "delivery"
                       else f"Average per pallet, {n:,} {kind} deliveries")
            else:
                size = {"Oversized pallet": "Full", "Euro pallet": "Full",
                        "Small pallet": small_top}[typ]
                base, pals = _matrix_average(o, size, service), None
                src = f"No deliveries of this type: matrix {size} price, one pallet, at the same destinations"
            if typ == "Oversized pallet" and opts["oversize_uplift_pct"]:
                base = base * (1 + opts["oversize_uplift_pct"] / 100) if base is not None else None
        if base is None:
            rows.append({"Delivery type": typ, "Covers": covers[typ]})
            continue
        base = round(base, 2)
        fee = round(base * pct, 2)
        rows.append({"Delivery type": typ, "Covers": covers[typ], "Deliveries in data": n,
                     "Pallets per delivery": round(pals, 2) if pals is not None else None,
                     "Delivery charge": base,
                     f"Admin fee ({opts['admin_pct']:g}%)": fee,
                     "Suggested charge to customer": round(base + fee, 2), "Based on": src})
    out = pd.DataFrame(rows)
    for c in ["Deliveries in data", "Pallets per delivery"]:
        if c in out:
            out[c] = pd.to_numeric(out[c], errors="coerce")
    return out


def analyse(orders, weeks, opts, services=None, kind="actual"):
    """{service: {"orders", "deliveries", "summary", "by_type", "by_depot", "by_size", "tariff", "misses"}}."""
    out = {}
    for service in services or [opts["service"]]:
        if orders is None or orders.empty:
            o = orders if orders is not None else pd.DataFrame()
            out[service] = {"orders": o, "deliveries": pd.DataFrame(), "summary": usage_summary(pd.DataFrame(
                columns=["orders", "pallets", "kg", "charge"]), weeks), "by_type": pd.DataFrame(),
                "by_depot": pd.DataFrame(), "by_size": pd.DataFrame(), "tariff": pd.DataFrame(), "misses": 0}
            continue
        o = charge_orders(orders, service, opts)
        d = deliveries(o, opts)
        out[service] = {"orders": o, "deliveries": d, "summary": usage_summary(d, weeks),
                        "by_type": by_group(d, "type", TYPES), "by_depot": by_group(d, "depot"),
                        "by_size": by_group(d, "largest", ["Quarter", "Half", "Full"]),
                        "tariff": tariff(o, d, service, opts, kind), "misses": o.attrs["misses"]}
    return out


def weeks_in(orders):
    """ISO weeks the orders cover (first to last date), at least 1."""
    if orders is None or orders.empty or "date" not in orders:
        return 0
    span = (orders["date"].max() - orders["date"].min()).days
    return max(1, round((span + 1) / 7))


def method_lines(opts):
    return [
        f"Pallet network orders: the orders file's '{VEHICLE_NAME}' column = '{PALLET_VEHICLE}', Cancelled left out.",
        "A delivery is one drop: the same delivery postcode on the same date. Its charge is the sum of its orders.",
        "Each order is charged from the pallet network charging matrix (" + pn.matrix_path().name + "): price per "
        "pallet by postcode and pallet size; pallets rounded up, size by weight per pallet (quarter up to 250 kg, "
        "half up to 500 kg, else full). Postcodes not in the matrix: the flat [cost] pallet_rate "
        f"({CURRENCY}{pn.FLAT:,.2f} per pallet).",
        f"Delivery type: Oversized if any pallet is over {opts['oversize_kg']:,.0f} kg (height is not in the data); "
        f"Small pallet if the largest pallet is {' or '.join(opts['small_sizes'])}; otherwise Euro pallet (full).",
        "Suggested charge = average network charge " + ("per delivery" if opts["basis"] == "delivery" else
                                                         "per pallet") + f" of that type + admin fee of "
        f"{opts['admin_pct']:g}%. Single box: standard parcel rate {CURRENCY}{opts['parcel_rate']:,.2f} + the same fee.",
    ]


# ---- Workbook -------------------------------------------------------------------------------------
class Sheet:
    """Titled tables down a sheet, in the customer report's style (customer_report.Sheet, which cannot be
    imported in the app without the run folders' .env paths)."""

    def __init__(self, wb, title, tab=None, first=False):
        from openpyxl.styles import Font, PatternFill
        self.Font, self.fill = Font, PatternFill("solid", fgColor="1F4E79")
        self.ws = wb.active if first else wb.create_sheet()
        self.ws.title = title[:31]
        if tab:
            self.ws.sheet_properties.tabColor = tab
        self.row, self.widths = 1, {}

    def title(self, text, size=14):
        self.ws.cell(self.row, 1, text).font = self.Font(bold=True, size=size, color="1F4E79")
        self.row += 2 if size >= 14 else 1

    def text(self, text, italic=False, bold=False):
        c = self.ws.cell(self.row, 1, text)
        c.font = self.Font(italic=True, color="595959", size=9) if italic else self.Font(bold=bold)
        self.row += 1

    def gap(self, n=1):
        self.row += n

    def table(self, df, pct=(), num2=(), money=(), heading=None, row_formats=None):
        from openpyxl.styles import Alignment
        if heading:
            self.ws.cell(self.row, 1, heading).font = self.Font(bold=True, size=11)
            self.row += 1
        if df is None or df.empty:
            self.text("No data", italic=True)
            self.gap()
            return
        for j, col in enumerate(df.columns, start=1):
            c = self.ws.cell(self.row, j, str(col))
            c.font, c.fill = self.Font(bold=True, color="FFFFFF"), self.fill
            c.alignment = Alignment(wrap_text=True, vertical="top")
            self.widths[j] = max(self.widths.get(j, 8), min(len(str(col)) * 0.9 + 2, 30))
        self.row += 1
        cur = '"' + CURRENCY + '"#,##0.00'
        for rec in df.itertuples(index=False):
            for j, (col, val) in enumerate(zip(df.columns, rec), start=1):
                if isinstance(val, np.generic):
                    val = val.item()
                if isinstance(val, float) and np.isnan(val):
                    val = None
                c = self.ws.cell(self.row, j, val)
                rf = row_formats.get(rec[0]) if row_formats and j > 1 else None
                if rf and isinstance(val, (int, float)):
                    c.number_format = rf
                elif col in pct:
                    c.number_format = "0.0%"
                elif col in money:
                    c.number_format = cur
                elif col in num2:
                    c.number_format = "#,##0.00"
                elif isinstance(val, (int, float)):
                    c.number_format = "#,##0.##"
                self.widths[j] = max(self.widths.get(j, 8), min(len(val) + 2, 70) if isinstance(val, str) else 12)
            self.row += 1
        self.gap()

    def finish(self):
        from openpyxl.utils import get_column_letter
        for j, w in self.widths.items():
            self.ws.column_dimensions[get_column_letter(j)].width = w


def workbook(actual, planned, opts, notes, planned_notes=None, services=None):
    """The export workbook (bytes): Tariff, Actual usage, Planned (if given), Method."""
    from openpyxl import Workbook

    services = services or list(actual)
    wb = Workbook()
    money_cols = {"Total charge", "Average per delivery", "Average per pallet", "Value"}

    s = Sheet(wb, "Tariff", tab="1F4E79", first=True)
    s.title("Suggested delivery tariff: paid deliveries outside the delivery days")
    s.text(f"Charge per delivery, from the actual pallet network deliveries in the data. Admin fee "
           f"{opts['admin_pct']:g}% shown as a separate line.")
    s.gap()
    for service in services:
        t = actual[service]["tariff"]
        if t.empty:
            continue
        s.table(t, money=[c for c in t.columns if "charge" in c.lower() or "fee" in c.lower()],
                num2=["Pallets per delivery"], heading=f"{service} service")
    s.text("Admin fee", bold=True)
    s.text(opts["note"])
    s.finish()

    for label, res, extra in [("Actual usage", actual, notes), ("Planned", planned, planned_notes)]:
        if res is None:
            continue
        s = Sheet(wb, label, tab="2E75B6")
        s.title("Pallet network use: " + ("actual, from the orders data" if label == "Actual usage"
                                          else "planned, the orders the plan sends by pallet network"))
        for line in extra or []:
            s.text(line, italic=True)
        s.gap()
        for service in services:
            r = res[service]
            s.title(f"{service} service", size=12)
            summ = r["summary"]
            s.table(summ, row_formats={m: '"' + CURRENCY + '"#,##0.00' for m in summ["Measure"]
                                       if "charge" in m.lower()}, heading="Summary")
            for key, head in [("by_type", "By delivery type"), ("by_size", "By largest pallet in the delivery"),
                              ("by_depot", "By depot")]:
                s.table(r[key], money=list(money_cols & set(r[key].columns)), num2=["Pallets per delivery"],
                        pct=["Share of deliveries"], heading=head)
            if label == "Planned" and len(r["orders"]) and "reason" in r["orders"]:
                g = r["orders"].groupby("reason").agg(Orders=("charge", "size"), Pallets=("pallets", "sum"),
                                                      Charge=("charge", "sum")).round(2).reset_index()
                s.table(g.rename(columns={"reason": "Why it goes by pallet network", "Charge": "Total charge"}),
                        money=["Total charge"], heading="Why")
            if planned is not None and label == "Planned" and r["tariff"] is not None and len(r["tariff"]):
                t = r["tariff"]
                s.table(t, money=[c for c in t.columns if "charge" in c.lower() or "fee" in c.lower()],
                        num2=["Pallets per delivery"], heading="Tariff on the planned pallet network deliveries")
        s.finish()

    s = Sheet(wb, "Method", tab="808080")
    s.title("How the figures are worked out")
    for line in method_lines(opts):
        s.text(line)
    s.gap()
    s.table(pd.DataFrame([{"Setting": k, "Value": str(v)} for k, v in opts.items()]),
            heading="Settings used ([pallet_tariff] in settings.toml)")
    s.finish()
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
