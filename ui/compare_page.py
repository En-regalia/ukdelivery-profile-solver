"""Compare page: a baseline run against another run (usually a reduced-volume rerun), with the same
figures as reduction_compare.py (Reduction_comparison_<stamp>.xlsx)."""
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from steps import reduction_compare
from ui import lib

st.title("Compare runs")
runs = lib.find_runs()
runs = runs[runs["Results"] == "Yes"] if not runs.empty else runs
if len(runs) < 2:
    st.info("Comparing needs two runs with results (for example a full run and a reduced run).")
    st.stop()

full = runs[runs["Type"] != "Reduced run"]
c1, c2 = st.columns(2)
with c1:
    base = lib.pick_run("Baseline", runs, key="cmp_base",
                        default_folder=full["Folder"].iloc[0] if not full.empty else None)
with c2:
    others = runs[runs["Folder"] != base["Folder"]]
    red = runs[runs["Type"] == "Reduced run"]
    other = lib.pick_run("Compared run", others, key="cmp_other",
                         default_folder=red["Folder"].iloc[0] if not red.empty else None)


@st.cache_data(show_spinner="Comparing...")
def tables(other_xlsx, base_xlsx, m1, m2):
    return reduction_compare.comparison_tables(other_xlsx, base_xlsx)


summary, by_day, notes = tables(other["Plan workbook"], base["Plan workbook"],
                                lib.mtime(other["Plan workbook"]), lib.mtime(base["Plan workbook"]))
names = {"Baseline": "Baseline", "Reduced": "Compared"}
summary = summary.rename(columns=names)
by_day = by_day.rename(columns=names)
st.caption(notes.set_index("Item").loc["Weeks", "Value"] + ". " + notes.set_index("Item").loc["Basis", "Value"])

depots = summary["Depot"].unique().tolist()
total = reduction_compare.TOTAL
pick = st.segmented_control("Depot", depots, default=total if total in depots else depots[0], key="cmp_depot")
pick = pick or depots[0]
s = summary[summary["Depot"] == pick].drop(columns="Depot")
m = s.set_index("Measure")
tiles = ["KG per week", "Vehicles per day (average)", "Route km per week", "Pallet network KG per week"]
for col, t in zip(st.columns(len(tiles)), tiles):
    if t in m.index:
        r = m.loc[t]
        pct = f"{r['% change']:+.1f}%" if pd.notna(r["% change"]) else None
        col.metric(t, f"{r['Compared']:,.1f}" if r["Compared"] < 100 else f"{r['Compared']:,.0f}", pct,
                   delta_color="off")
st.dataframe(s, hide_index=True, use_container_width=True,
             column_config={"% change": st.column_config.NumberColumn(format="%+.1f%%"),
                            **{c: st.column_config.NumberColumn(format="%.1f") for c in ("Baseline", "Compared")},
                            "Change": st.column_config.NumberColumn(format="%+.1f")})

st.subheader("By weekday")
measure = st.segmented_control("Measure", by_day["Measure"].unique().tolist(), default="KG", key="cmp_measure")
d = by_day[(by_day["Depot"] == pick) & (by_day["Measure"] == (measure or "KG"))]
chart = d.set_index("Day")[["Baseline", "Compared"]].reindex(lib.DAYS)
lib.grouped_bars(chart.rename_axis("Day").fillna(0), colours=["#9aa5b1", "#1f5fa8"])
st.dataframe(d.drop(columns=["Depot", "Measure"]), hide_index=True, use_container_width=True)

st.divider()
if st.button("Save as Reduction_comparison workbook in the compared run's folder"):
    out = reduction_compare.compare(other["Plan workbook"], base["Plan workbook"], Path(other["Folder"]),
                                    stamp=datetime.now().strftime("%m-%d_%H-%M"))
    st.success(f"Saved {out}")
