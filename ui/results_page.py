"""Results page for one run: the customer report's figures, day maps with that day's routes, the depot
coverage map, example routes, the working detail, and Export.

The figures are read from the run's own Customer_report_<stamp>.xlsx (built by customer_report.py), so
the page shows exactly what the customer workbook says. Nothing is worked out again here.
"""
from pathlib import Path

import pandas as pd
import streamlit as st

from ui import lib

runs = lib.find_runs()
with_results = runs[runs["Results"] == "Yes"] if not runs.empty else runs
if with_results.empty:
    st.title("Results")
    st.info("No run with results yet. Start a full or reduced run on the Run page.")
    st.stop()

row = lib.pick_run("Run", with_results, key="results_pick")
st.session_state["run_folder"] = row["Folder"]
folder = Path(row["Folder"])
plan_xlsx = Path(row["Plan workbook"])
plan_dir = plan_xlsx.parent
report = lib.newest(plan_dir, lib.REPORT_FILE)
info = lib.read_run_info(folder)

st.title("Delivery plan: before and after")
st.caption(f"{row['Type']} {row['Run']}" + (f", {row['Data']}" if row["Data"] else "")
           + (f", run {info['Run']}" if info.get("Run") else ""))

tab_sum, tab_day, tab_cov, tab_run, tab_ex, tab_detail, tab_export = st.tabs(
    ["Summary", "Day maps", "Postcode areas by depot", "Day pattern maps", "Example routes", "Detail", "Export"])


# ---- Summary: the customer report's front sheets ------------------------------------------------
def by_depot_chart(raw):
    """Before/after bars per depot for kg per week and vehicles per day, from the By depot table."""
    pairs = [("KG per week before", "KG per week after", "KG per week"),
             ("Vehicles per day before", "Vehicles per day after", "Vehicles per day")]
    cols = st.columns(len(pairs))
    for col, (b, a, label) in zip(cols, pairs):
        if b not in raw or a not in raw:
            continue
        d = raw[["Depot", b, a]].rename(columns={b: "Before", a: "After"}).set_index("Depot")
        d = d.apply(pd.to_numeric, errors="coerce").fillna(0)
        col.markdown(f"**{label}**")
        with col:
            lib.grouped_bars(d, height=260, colours=["#9aa5b1", "#1f5fa8"])


with tab_sum:
    if not report:
        st.warning("This run has no customer report (settings.toml [planning] customer_report = false?).")
    else:
        sheets = lib.read_report(str(report), lib.mtime(report))
        front = [s for s in sheets if not s.startswith("Detail")]
        main = sheets.get("Customer summary", [])
        tables = [b for b in main if b[0] == "table"]
        # headline: key measures as tiles
        key = next((b for b in tables if b[1] and b[1].startswith("Key measures")), None)
        if key is not None:
            shown = key[2]
            tiles = [m for m in ("Vehicles per day", "Average vehicle fill", "Drops per vehicle",
                                 "Kilometres per tonne", "Delivery days per postcode area per week")
                     if m in shown["Measure"].tolist()]
            for col, m in zip(st.columns(len(tiles)), tiles):
                r = shown[shown["Measure"] == m].iloc[0]
                col.metric(m, r["After"], f"{r['Change']} vs {r['Before']} now" if r["Change"] else None,
                           delta_color="off")
        sub = st.tabs(front)
        for name, t in zip(front, sub):
            with t:
                blocks = sheets[name]
                if name == "Customer summary":
                    depot = next((b for b in blocks if b[0] == "table" and b[1] == "By depot"), None)
                    lib.show_blocks([b for b in blocks if not (b[0] == "title" and b[2] >= 14)])
                    if depot is not None:
                        st.markdown("**By depot, before and after**")
                        by_depot_chart(depot[3])
                else:
                    lib.show_blocks(blocks)
        st.caption(f"From {report.name}. Working detail is on the Detail tab.")


# ---- Day maps with that day's routes ---------------------------------------------------------
@st.cache_data(show_spinner=False)
def routes_sheet(path, mtime):
    return pd.read_excel(path, sheet_name="Routes")


def route_list(routes, depot, week, day):
    """That day's planned routes in map order and colour, plus the pallet network line."""
    r = routes[(routes["Depot"] == depot) & (routes["Week"].astype(str) == week) & (routes["Day"] == day)]
    pallet = r[r["Route"].astype(str) == "Pallet Network"]
    v = r[r["Route"].astype(str) != "Pallet Network"].copy()
    v["Route"] = pd.to_numeric(v["Route"], errors="coerce")
    v = v.sort_values("Route")
    on_map = v["Route km"].fillna(0) > 0                      # routes with a located stop are drawn
    colours = iter(lib.DAY_MAP_COLOURS * 10)
    v["Colour"] = [next(colours) if m else "" for m in on_map]
    return v, pallet


def colour_dot(c):
    return f'<span style="color:{c};font-size:18px">&#9679;</span>' if c else ""


with tab_day:
    maps = lib.day_maps(plan_dir)
    if not maps:
        st.info("No day maps in this run (settings.toml [planning] day_maps = true draws them).")
    else:
        routes = routes_sheet(str(plan_xlsx), lib.mtime(plan_xlsx))
        c1, c2 = st.columns(2)
        depot = c1.selectbox("Depot", list(maps), key="dm_depot")
        items = maps[depot]
        weeks = sorted({w for w, _, _ in items})
        week = c2.selectbox("Week", weeks, key="dm_week")
        days = [(d, f) for w, d, f in items if w == week]
        day_names = [d for d, _ in days]
        k = f"dm_day_{depot}_{week}"
        if st.session_state.get(k) not in day_names:
            st.session_state[k] = day_names[0]
        b1, b2, b3 = st.columns([1, 6, 1])
        i = day_names.index(st.session_state[k])
        if b1.button("◀ Previous", disabled=i == 0, use_container_width=True):
            st.session_state[k] = day_names[i - 1]
            st.rerun()
        if b3.button("Next ▶", disabled=i == len(day_names) - 1, use_container_width=True):
            st.session_state[k] = day_names[i + 1]
            st.rerun()
        b2.segmented_control("Day", day_names, key=k, label_visibility="collapsed")
        day = st.session_state[k] or day_names[0]
        png = dict(days)[day]
        left, right = st.columns([3, 2])
        left.image(str(png), use_container_width=True)
        v, pallet = route_list(routes, depot, week, day)
        with right:
            st.markdown(f"**{depot}, {day}, week {week}: {len(v)} planned routes**")
            if v.empty:
                st.caption("No planned routes on this day.")
            else:
                cols = ["Colour", "Type", "Route", "Drops", "Weight", "Pallets", "Route km", "Areas",
                        "Comparator route"]
                t = v[[c for c in cols if c in v.columns]].copy()
                t["Colour"] = t["Colour"].map(colour_dot)
                t["Route"] = t["Route"].astype("Int64")
                t["Drops"] = t["Drops"].map(lambda x: f"{x:,.0f}" if pd.notna(x) else "")
                t["Weight"] = t["Weight"].map(lambda x: f"{x:,.0f}")
                t["Route km"] = t["Route km"].map(lambda x: f"{x:,.0f}" if pd.notna(x) else "")
                t = t.rename(columns={"Colour": "", "Weight": "kg", "Comparator route": "Compared with"})
                st.markdown(t.to_html(index=False, escape=False, border=0, classes="routes"),
                            unsafe_allow_html=True)
                st.markdown("<style>table.routes{width:100%;font-size:0.85rem;border-collapse:collapse}"
                            "table.routes th,table.routes td{padding:3px 6px;border-bottom:1px solid #ddd;"
                            "text-align:left;vertical-align:top}</style>", unsafe_allow_html=True)
                tot = f"Total: {v['Weight'].sum():,.0f} kg, {v['Drops'].sum():,.0f} drops, " \
                      f"{v['Route km'].sum():,.0f} km"
                st.caption(tot)
            if not pallet.empty and pallet["Weight"].sum() > 0:
                st.caption(f"Pallet network this day: {pallet['Weight'].sum():,.0f} kg, "
                           f"{pallet['Pallets'].sum():,.1f} pallets")
            st.caption("Grey dashed lines on the map are the real routes that ran that day.")


# ---- Coverage map and stage changes ---------------------------------------------------------
with tab_cov:
    png, note = lib.coverage_map(folder)
    if not png:
        st.info("No depot coverage map found for this run ([assignment] make_map = true draws one).")
    else:
        if note:
            st.caption(note)
        st.image(str(png), use_container_width=True)
        book = lib.assignment_workbook(folder, png)
        if book:
            sheets = lib.read_sheets(str(book), lib.mtime(book))
            if "Changes by stage" in sheets:
                st.subheader("Postcode area changes by stage")
                ch = sheets["Changes by stage"]
                summ = sheets.get("Stage summary")
                stages = sorted(ch["Stage"].dropna().unique().tolist())
                pick = st.segmented_control("Stage", stages, selection_mode="multi", default=stages,
                                            format_func=lambda n: f"Stage {int(n)}: close "
                                            + str(ch.loc[ch['Stage'] == n, 'Closing in this stage'].iloc[0]))
                if summ is not None:
                    st.dataframe(summ[summ["Stage"].isin(pick)], hide_index=True, use_container_width=True)
                st.dataframe(ch[ch["Stage"].isin(pick)], hide_index=True, use_container_width=True)
            elif "Assignment" in sheets:
                a = sheets["Assignment"]
                moved = a[a["Changed"] == True]  # noqa: E712
                st.subheader(f"Postcode areas changing depot: {len(moved)}")
                cols = [c for c in ["Postcode Area", "Current depot", "Assigned depot", "Closing depot",
                                    "kg per day", "Rule", "Flag"] if c in moved.columns]
                st.dataframe(moved[cols], hide_index=True, use_container_width=True)
            st.caption(f"From {book.name}")


# ---- Day pattern maps: the anneal and sweep maps (one row of five weekday maps per depot) --------
with tab_run:
    found = {}
    for stage in ("Sweep", "Anneal"):
        pngs = sorted(f for f in folder.rglob("Maps_*.png") if (stage == "Sweep") == ("_Sweep_" in f.name))
        if pngs:
            found[stage] = pngs
    if not found:
        st.info("No anneal or sweep maps in this run folder ([anneal] make_maps / [sweep] make_maps).")
    else:
        stage = st.segmented_control("Plan", list(found), default=list(found)[0], key="rm_stage",
                                     help="Sweep is the plan the planning estimate used by default.")
        stage = stage or list(found)[0]
        st.caption("Each depot's postcode areas by weekday under the new day pattern; dot size = weight.")
        for f in found[stage]:
            depot = f.stem.replace("Maps_", "").replace("_Sweep", "").rsplit("_", 2)[0].replace("_", " ")
            st.markdown(f"**{depot}**")
            st.image(str(f), use_container_width=True)


# ---- Example routes -------------------------------------------------------------------------
with tab_ex:
    ex = plan_dir / "Example_maps"
    depots = sorted(p.name for p in ex.iterdir() if p.is_dir()) if ex.is_dir() else []
    if not depots:
        st.info("No example route maps in this run.")
    else:
        d = st.selectbox("Depot", depots, key="ex_depot", format_func=lambda s: s.replace("_", " "))
        files = sorted((ex / d).glob("*.png"))
        cols = st.columns(2)
        for i, f in enumerate(files):
            cols[i % 2].image(str(f), caption=f.stem, use_container_width=True)


# ---- Detail (working sheets, for the planning team) ----------------------------------------
with tab_detail:
    st.caption("Working figures behind the summary, for the planning team.")
    if report:
        sheets = lib.read_report(str(report), lib.mtime(report))
        for name in [s for s in sheets if s.startswith("Detail")]:
            with st.expander(name.replace("Detail - ", "")):
                lib.show_blocks(sheets[name])
    with st.expander(f"Planning estimate workbook ({plan_xlsx.name})"):
        data = lib.read_sheets(str(plan_xlsx), lib.mtime(plan_xlsx))
        name = st.selectbox("Sheet", list(data), key="pe_sheet")
        st.dataframe(data[name], hide_index=True, use_container_width=True)


# ---- Export ---------------------------------------------------------------------------------
with tab_export:
    st.markdown("The run's background data is saved in its run folder exactly as before: every workbook, "
                "map and run_info.txt. Export it as one zip, or download single workbooks.")
    c1, c2 = st.columns(2)
    with c1:
        lib.export_button(folder, key="res_zip")
    if c2.button("Open run folder", use_container_width=True):
        lib.open_folder(folder)
    for f in sorted((f for f in folder.rglob("*.xlsx") if not f.name.startswith("~$")), key=str):
        a, b = st.columns([4, 1])
        a.markdown(f"`{f.relative_to(folder)}`")
        b.download_button("Download", data=f.read_bytes(), file_name=f.name, key=f"res_dl_{f}",
                          mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
