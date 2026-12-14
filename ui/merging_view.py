"""Order merging tab of the Scenarios page: with fewer delivery days, one customer's orders that land on the
same planned day become one delivery. Makes the run (steps/order_merging.py) and shows its figures, read
from the run's Order_merging_<stamp>.xlsx; nothing is worked out here.
"""
from pathlib import Path

import pandas as pd
import streamlit as st

from ui import lib

PLACED, MERGED = "Orders as placed", "Orders merged"
ALL = "All depots"
HEADLINES = [("Drops per week", "Drops a week"),
             ("Part pallets per week", "Part pallets a week"),
             ("Pallet spaces per week", "Pallet spaces a week"),
             ("Vehicles needed (busiest day)", "Vehicles needed"),
             ("Route km per week", "Route km a week")]
PCT_MEASURES = {"Pallet fill (average per vehicle)", "KG fill (average per vehicle)",
                "Vehicle fill (higher of kg and pallet fill)"}
DEPOT_MEASURES = ["Drops per week", "Part pallets per week", "Vehicle fill (higher of kg and pallet fill)",
                  "Vehicles needed (busiest day)", "Route km per week"]


def fmt(measure, v):
    if v is None or pd.isna(v):
        return ""
    if measure in PCT_MEASURES:
        return f"{v:.0%}"
    if "per customer" in measure:
        return f"{v:,.2f}"
    if "per vehicle" in measure or "per day" in measure or "Vehicles needed" in measure:
        return f"{v:,.1f}"
    return f"{v:,.0f}"


def fmt_change(measure, v, pct):
    if v is None or pd.isna(v):
        return ""
    if measure in PCT_MEASURES:
        return f"{v * 100:+.1f} points"
    text = fmt(measure, abs(v))
    sign = "-" if v < 0 else "+"
    return f"{sign}{text}" + (f" ({pct:+.0%})" if pct is not None and pd.notna(pct) else "")


def make_run(full, running):
    if full.empty:
        st.info("Needs a full run with results first: its day plan is the one the orders are merged on.")
        return
    base = lib.pick_run("Run whose plan to use", full, key="mrg_base")
    c1, c2 = st.columns(2)
    source = c1.selectbox("Plan", ["Sweep", "Anneal"], key="mrg_plan",
                          help="The planning estimate uses the sweep plan unless you chose anneal.")
    matrix = c2.selectbox("Matrix", ["built", "current"], key="mrg_matrix",
                          format_func={"built": "Built matrix (MATRIX_OUT)",
                                       "current": "Existing matrix (MATRIX_CURRENT)"}.get,
                          help="Use the matrix that run used.")
    plan_dir = Path(base["Folder"]) / source
    if not plan_dir.is_dir():
        st.warning(f"No {source} folder in that run: {plan_dir}")
    cfg, _ = lib.settings()
    m = cfg.get("merging", {})
    st.caption("Same sample weeks as the planning estimate. A customer is the delivery postcode plus "
               f"{', '.join(m.get('customer_columns', ['dropoffContactName'])) or 'nothing else'}; pallets from "
               f"{'weight' if m.get('pallet_rule') == 'kg' else 'the orders file'} (settings.toml [merging]).")
    if st.button("Start", type="primary", disabled=running or not plan_dir.is_dir(), key="mrg_start"):
        lib.start_job(["merging", "--plan", str(plan_dir), "--matrix", matrix], "Order merging")
        st.rerun()


def show():
    """The Order merging tab."""
    st.caption("With fewer delivery days, a customer can only receive on their area's planned days, so orders "
               "they would have placed for other days arrive together as one delivery. This compares the new "
               "plan with every order delivered on its own against the same plan with each customer's orders "
               "for the same day merged. It sits alongside the main results as an upside: the main results "
               "replay the orders as they were placed.")
    runs = lib.find_runs()
    mrg_runs = runs[runs["Type"] == "Order merging"] if not runs.empty else runs
    full = runs[(runs["Results"] == "Yes") & (runs["Type"] != "Reduced run")] if not runs.empty else runs
    running = lib.job_running()

    with st.expander("Make a new order merging run", expanded=mrg_runs.empty):
        make_run(full, running)
        job = lib.current_job()
        if job and job["args"][0] == "merging":
            lib.live_log()
    if mrg_runs.empty:
        return

    st.divider()
    row = lib.pick_run("Order merging run", mrg_runs, key="mrg_run", default_folder=mrg_runs["Folder"].iloc[0])
    folder = Path(row["Folder"])
    book = lib.newest(folder, "Order_merging_*.xlsx")
    if not book:
        st.warning("This run has no Order_merging workbook (it may have stopped early).")
        return
    info = lib.read_run_info(folder)
    sheets = lib.read_sheets(str(book), lib.mtime(book))
    summary, notes = sheets["Summary"], sheets.get("Notes")
    st.caption(f"{book.name}. Plan: {info.get('Plan', '?')}.")

    bands = summary["Band"].unique().tolist()
    band = st.selectbox("Weeks", bands, index=bands.index("All weeks") if "All weeks" in bands else 0,
                        key="mrg_band", help="All sample weeks, or the lightest, middle or busiest 10.")
    s = summary[summary["Band"] == band]
    alld = s[s["Depot"] == ALL].set_index("Measure")

    st.subheader("All depots, average week")
    cols = st.columns(len(HEADLINES))
    for col, (measure, label) in zip(cols, HEADLINES):
        if measure in alld.index:
            r = alld.loc[measure]
            col.metric(label, fmt(measure, r[MERGED]), f"{fmt_change(measure, r['Change'], None)} vs as placed",
                       delta_color="inverse", help=f"As placed: {fmt(measure, r[PLACED])}")

    table = pd.DataFrame({
        "Measure": alld.index,
        PLACED: [fmt(m, v) for m, v in zip(alld.index, alld[PLACED])],
        MERGED: [fmt(m, v) for m, v in zip(alld.index, alld[MERGED])],
        "Change": [fmt_change(m, v, p) for m, v, p in zip(alld.index, alld["Change"], alld["Change %"])],
    })
    st.dataframe(table, hide_index=True, use_container_width=True)

    st.markdown("**By depot**")
    d = s[(s["Depot"] != ALL) & s["Measure"].isin(DEPOT_MEASURES)]
    if not d.empty:
        wide = {}
        for (depot, measure), r in d.set_index(["Depot", "Measure"]).iterrows():
            w = wide.setdefault(depot, {"Depot": depot})
            w[f"{measure}: as placed"] = fmt(measure, r[PLACED])
            w[f"{measure}: merged"] = fmt(measure, r[MERGED])
        st.dataframe(pd.DataFrame(list(wide.values())), hide_index=True, use_container_width=True)

    if notes is not None:
        with st.expander("Assumptions", expanded=True):
            for _, r in notes[notes["Item"].isin(["Assumption", "Pallets", "Customer", "Not merged",
                                                   "Orders with a part pallet (data)"])].iterrows():
                st.markdown(f"- **{r['Item']}**: {r['Value']}")

    merges = sheets.get("Merged orders")
    if merges is not None and not merges.empty:
        with st.expander("Examples of merged orders"):
            m = merges if band == "All weeks" else merges[merges["Band"] == band]
            st.dataframe(m.sort_values(["Orders combined", "KG"], ascending=False).head(50),
                         hide_index=True, use_container_width=True)

    c1, c2, c3 = st.columns(3)
    c1.download_button("Download the workbook", book.read_bytes(), file_name=book.name,
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       use_container_width=True)
    with c2:
        lib.export_button(folder, key="mrg_zip")
    if c3.button("Open run folder", use_container_width=True, key="mrg_open"):
        lib.open_folder(folder)
