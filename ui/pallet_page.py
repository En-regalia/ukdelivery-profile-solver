"""Pallet network page: what a pallet network delivery costs today (average per delivery, from the actual
pallet network orders in the data), a suggested customer tariff for paid deliveries outside the delivery
days (Oversized pallet, Euro pallet, Small pallet, Single box) with the admin fee as its own line, and
the same for the orders a run's plan sends by pallet network. Worked out in steps/pallet_tariff.py.
"""
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from ui import lib

st.title("Pallet network analysis")
st.caption("What a delivery by pallet network costs, and a suggested charge for customers who want a paid "
           "delivery outside their delivery days.")

try:
    from steps import pallet_tariff as pt
    from common import pallet_network as pn
except SystemExit as e:              # settings.toml missing or unreadable
    st.error(str(e))
    st.stop()

cfg = pt.options()
cur = pt.CURRENCY

# ---- Choices ------------------------------------------------------------------------------
_, raw = lib.raw_files()
cons = lib.env().get("CONSOLIDATED_PATH", "")
files = [str(f) for f in raw] + ([cons] if cons and Path(cons).is_file() and cons not in map(str, raw) else [])
if not files:
    st.info("No orders file found: put the raw export in data/raw, or set CONSOLIDATED_PATH in .env.")
    st.stop()

c1, c2, c3 = st.columns([3, 1, 1])
src = c1.selectbox("Orders file", files, key="pn_file",
                   format_func=lambda f: (lib.file_label(Path(f)) + ("  (consolidated)" if f == cons else "")),
                   help="The raw export is best: each real delivery is its own row. The consolidated file has "
                        "builder orders merged by week.")
admin = c2.number_input("Admin fee %", 0.0, 100.0, float(cfg["admin_pct"]), 0.5, key="pn_admin",
                        help="[pallet_tariff] admin_pct in settings.toml. Change it here to try values; "
                             "save it on the Settings page to keep it.")
service = c3.radio("Service", pn.SERVICES, index=pn.SERVICES.index(cfg["service"])
                   if cfg["service"] in pn.SERVICES else 0, key="pn_service", horizontal=False)
opts = pt.options(admin_pct=admin, service=service)
if not cfg["admin_pct"]:
    st.warning("The admin fee % is not set yet ([pallet_tariff] admin_pct = 0 in settings.toml). "
               "Enter a value above to see the suggested charges with it.")
if not pn.matrix_path().is_file():
    st.warning(f"Charging matrix not found ({pn.matrix_path()}): every pallet is at the flat "
               f"{cur}{pn.FLAT:,.2f} ([cost] pallet_rate). Set PALLET_MATRIX_PATH in .env.")


@st.cache_data(show_spinner="Reading the orders file...")
def actual_orders(path, mtime):
    return pt.load_actual(path)


try:
    orders, notes = actual_orders(src, lib.mtime(src))
except ValueError as e:
    st.error(str(e))
    st.stop()
weeks = pt.weeks_in(orders)
notes = notes + [f"Covers {weeks} weeks ({orders['date'].min():%d %b %Y} to {orders['date'].max():%d %b %Y})"
                 if len(orders) else "No pallet network orders in this file"]
actual = pt.analyse(orders, weeks, opts, services=pn.SERVICES)
res = actual[service]


def money(df):
    """Money columns as £0.00, counts and kg as whole numbers, shares as %."""
    fmt = {}
    for c in df.columns:
        low = c.lower()
        if any(w in low for w in ("charge", "fee", "average per")):
            fmt[c] = cur + "{:,.2f}"
        elif low.startswith("share"):
            fmt[c] = "{:.1%}"
        elif low.startswith("pallets per"):
            fmt[c] = "{:,.2f}"
        elif low in ("deliveries", "deliveries in data", "pallets", "kg", "orders"):
            fmt[c] = "{:,.0f}"
    return df.style.format(fmt, na_rep="")


def show_tariff(t):
    if t.empty:
        st.info("No tariff: no pallet network deliveries.")
        return
    t = t.drop(columns=[c for c in ["Covers"] if c in t.columns])
    st.dataframe(money(t), hide_index=True, use_container_width=True)


def show_usage(r, n_weeks):
    s = dict(zip(r["summary"]["Measure"], r["summary"]["Value"]))
    m = st.columns(5)
    m[0].metric("Deliveries", f"{int(s['Deliveries']):,}")
    m[1].metric("Per week", f"{s['Deliveries per week']:,.1f}" if s["Deliveries per week"] else "-")
    m[2].metric("Average per delivery", f"{cur}{s['Average charge per delivery']:,.2f}"
                if s["Average charge per delivery"] is not None else "-")
    m[3].metric("Average per pallet", f"{cur}{s['Average charge per pallet']:,.2f}"
                if s["Average charge per pallet"] is not None else "-")
    m[4].metric("Pallets per delivery", f"{s['Average pallets per delivery']:,.2f}"
                if s["Average pallets per delivery"] is not None else "-")
    t1, t2, t3 = st.tabs(["By delivery type", "By largest pallet", "By depot"])
    for tab, key in [(t1, "by_type"), (t2, "by_size"), (t3, "by_depot")]:
        with tab:
            if r[key].empty:
                st.caption("No data")
            else:
                st.dataframe(money(r[key]),
                             hide_index=True, use_container_width=True)
    if r["misses"]:
        st.caption(f"{r['misses']:,} orders to postcodes not in the matrix are at the flat "
                   f"{cur}{pn.FLAT:,.2f} per pallet.")


# ---- 1. Actual usage ----------------------------------------------------------------------
st.header("Pallet network today")
st.caption(" · ".join(notes))
show_usage(res, weeks)

# ---- 2. Suggested tariff ------------------------------------------------------------------
st.header("Suggested customer tariff")
st.caption(f"Charge per delivery, {service} service: the average network charge "
           + ("per delivery" if opts["basis"] == "delivery" else "per pallet")
           + " of that type in the data, plus the admin fee as its own line.")
t = res["tariff"]
if not t.empty:
    cols = st.columns(len(t))
    fee_col = next(c for c in t.columns if c.startswith("Admin fee"))
    for col, (_, r) in zip(cols, t.iterrows()):
        with col.container(border=True):
            st.markdown(f"**{r['Delivery type']}**")
            st.caption(r["Covers"])
            if pd.notna(r.get("Delivery charge")):
                st.markdown(f"Delivery: {cur}{r['Delivery charge']:,.2f}  \n"
                            f"{fee_col}: {cur}{r[fee_col]:,.2f}")
                st.markdown(f"### {cur}{r['Suggested charge to customer']:,.2f}")
show_tariff(t)
st.info(f"**Admin fee ({admin:g}%).** {opts['note']}")
with st.expander("How this is worked out"):
    for line in pt.method_lines(opts):
        st.markdown(f"- {line}")

# ---- 3. Planned ---------------------------------------------------------------------------
st.header("Pallet network in the plan")
runs = lib.find_runs()
with_results = runs[runs["Results"] == "Yes"] if not runs.empty else runs
planned, p_notes = None, None
if with_results.empty:
    st.caption("No run with results yet.")
else:
    row = lib.pick_run("Run", with_results, key="pn_run")
    p_orders, p_weeks, p_notes = pt.load_planned(row["Plan workbook"])
    for n in p_notes:
        st.caption(n)
    if p_orders is not None and len(p_orders):
        planned = pt.analyse(p_orders, p_weeks, opts, services=pn.SERVICES, kind="planned")
        pr = planned[service]
        show_usage(pr, p_weeks)
        why = (pr["orders"].groupby("reason").agg(Orders=("charge", "size"), Pallets=("pallets", "sum"),
                                                  Charge=("charge", "sum")).round(2).reset_index()
               .rename(columns={"reason": "Why it goes by pallet network", "Charge": "Total charge"}))
        st.markdown("**Why these orders go by pallet network**")
        st.dataframe(money(why), hide_index=True, use_container_width=True)
        st.markdown("**Suggested tariff on the planned pallet network deliveries**")
        show_tariff(pr["tariff"])
        st.caption("Planned figures are from the sample weeks of the run; each planned order counts as one "
                   "delivery. Today's figures above are over the whole orders file.")

# ---- Export -------------------------------------------------------------------------------
st.divider()
data = pt.workbook(actual, planned, opts, notes, p_notes, services=[service] + [s for s in pn.SERVICES
                                                                               if s != service])
st.download_button("Export to Excel", data, file_name=f"Pallet_tariff_{datetime.now():%m-%d_%H-%M}.xlsx",
                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")
