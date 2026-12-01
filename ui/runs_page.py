"""Runs page: every dated run folder, what made it, and its files."""
from pathlib import Path

import streamlit as st

from ui import lib

st.title("Runs")
runs = lib.find_runs()
if runs.empty:
    e = lib.env()
    st.info("No Run_ folders found yet. The app looks in RUN_OUTPUT_DIR "
            f"({e.get('RUN_OUTPUT_DIR') or 'not set'}), R_OUTPUT_DIR ({e.get('R_OUTPUT_DIR') or 'not set'}) "
            f"and P_OUTPUT_DIR ({e.get('P_OUTPUT_DIR') or 'not set'}) from .env.")
    st.stop()

c1, c2 = st.columns([3, 1])
types = c2.multiselect("Type", sorted(runs["Type"].unique()), default=sorted(runs["Type"].unique()))
if c1.button("Refresh list"):
    lib.find_runs.clear()
    st.rerun()
shown = runs[runs["Type"].isin(types)]
st.dataframe(shown[["Run", "Type", "When", "Data", "Results"]], hide_index=True, use_container_width=True)

row = lib.pick_run("Run", shown, key="runs_pick")
if row is None:
    st.stop()
folder = Path(row["Folder"])
st.session_state["run_folder"] = str(folder)

c1, c2, c3 = st.columns(3)
if c1.button("Show results", disabled=row["Results"] != "Yes", use_container_width=True):
    st.switch_page("ui/results_page.py")
if c2.button("Open run folder", use_container_width=True):
    lib.open_folder(folder)
with c3:
    lib.export_button(folder, key="runs_zip")

info = folder / "run_info.txt"
if info.is_file():
    st.subheader("run_info.txt")
    st.code(info.read_text(encoding="utf-8", errors="replace"), language=None)

st.subheader("Workbooks")
books = sorted((f for f in folder.rglob("*.xlsx") if not f.name.startswith("~$")), key=lambda f: str(f))
if not books:
    st.caption("No workbooks in this run folder.")
for f in books:
    a, b = st.columns([4, 1])
    rel = f.relative_to(folder)
    a.markdown(f"`{rel}`  \n<small>{len(str(f))} characters"
               + (" (over Excel's 218)" if len(str(f)) > 218 else "") + "</small>", unsafe_allow_html=True)
    b.download_button("Download", data=f.read_bytes(), file_name=f.name, key=f"dl_{rel}",
                      mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
