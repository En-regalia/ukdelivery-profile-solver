"""Volume reduction tab of the Scenarios page: make the reduction scenarios (scenario_reduction.py) and
compare the options, for example 10, 15 and 20% less volume, each in four ways (blanket, random orders,
areas furthest or nearest first). Figures come from the run's Scenario_reduction_<stamp>.xlsx; nothing is worked out here.
"""
from pathlib import Path

import pandas as pd
import streamlit as st

from ui import lib

MODES = ["Blanket", "Random orders", "Area, furthest first", "Area, nearest first"]
MODE_HELP = {"Blanket": "every order lighter by the same share",
             "Random orders": "that share of orders removed at random (average over the seeds)",
             "Area, furthest first": "whole postcode areas removed, furthest from the depot first",
             "Area, nearest first": "whole postcode areas removed, nearest the depot first"}



def show():
    """The Volume reduction tab."""
    st.caption("What happens to vehicles, route km and the fleet when customer volume falls, on the plan of a "
               "chosen run. Each reduction is tried four ways; the range between 'areas furthest first' and "
               "'areas nearest first' brackets what a real fall would do.")

    runs = lib.find_runs()
    scen_runs = runs[runs["Type"] == "Scenario reduction"] if not runs.empty else runs
    full = runs[(runs["Results"] == "Yes") & (runs["Type"] != "Reduced run")] if not runs.empty else runs
    running = lib.job_running()

    # ---- Make scenarios ----------------------------------------------------------------------
    with st.expander("Make new reduction scenarios", expanded=scen_runs.empty):
        if full.empty:
            st.info("Needs a full run with results first: its day plan is the one the reductions are run on.")
        else:
            base = lib.pick_run("Run whose plan to use", full, key="vol_base")
            c1, c2 = st.columns(2)
            source = c1.selectbox("Plan", ["Sweep", "Anneal"], key="vol_plan",
                                  help="The planning estimate uses the sweep plan unless you chose anneal.")
            matrix = c2.selectbox("Matrix", ["built", "current"], key="vol_matrix",
                                  format_func={"built": "Built matrix (MATRIX_OUT)",
                                               "current": "Existing matrix (MATRIX_CURRENT)"}.get,
                                  help="Use the matrix that run used, or the baseline check stops the run.")
            c1, c2 = st.columns(2)
            pcts = c1.text_input("Reductions, %", "10, 15, 20", key="vol_pcts")
            seeds = c2.number_input("Random-order seeds", 1, 100, 20, key="vol_seeds",
                                    help="More seeds = a steadier average for 'random orders', but a longer run.")
            plan_dir = Path(base["Folder"]) / source
            clean = ",".join(p.strip() for p in pcts.replace(";", ",").split(",") if p.strip())
            ok = plan_dir.is_dir() and clean and all(p.replace(".", "", 1).isdigit() for p in clean.split(","))
            if not plan_dir.is_dir():
                st.warning(f"No {source} folder in that run: {plan_dir}")
            st.caption("Writes a Scenario_reduction workbook, a customer report for every option, and a reduced "
                       "orders file for each option in data/volume_reduction (to rerun the whole plan on it).")
            if st.button("Start", type="primary", disabled=running or not ok, key="vol_start"):
                lib.start_job(["scenario", "--plan", str(plan_dir), "--matrix", matrix, "--pcts", clean,
                               "--seeds", str(int(seeds))], "Volume reduction scenarios")
                st.rerun()
        job = lib.current_job()
        if job and job["args"][0] == "scenario":
            lib.live_log()

    if scen_runs.empty:
        return

    # ---- Results -----------------------------------------------------------------------------
    st.divider()
    row = lib.pick_run("Scenario run", scen_runs, key="vol_run",
                       default_folder=scen_runs["Folder"].iloc[0])
    folder = Path(row["Folder"])
    book = lib.newest(folder, "Scenario_reduction_*.xlsx")
    if not book:
        st.warning("This scenario run has no Scenario_reduction workbook (it may have stopped early).")
        return
    info = lib.read_run_info(folder)
    sheets = lib.read_sheets(str(book), lib.mtime(book))
    summary = sheets["Summary"]
    st.caption(f"{book.name}. Plan: {info.get('Plan', '?')}. {info.get('Reductions', '')}")


    def rerun_args(info):
        """The scenario job's options from this run's run_info.txt, or None if something is missing."""
        import re
        plan, matrix = info.get("Plan"), info.get("Matrix")
        pcts = re.findall(r"(\d+(?:\.\d+)?)%", info.get("Reductions", "").split(";")[0])
        seeds = re.match(r"\s*(\d+)", info.get("Seeds", ""))
        if not (plan and Path(plan).exists() and matrix and Path(matrix).is_file() and pcts and seeds):
            return None
        return ["scenario", "--plan", plan, "--matrix", matrix, "--pcts", ",".join(pcts), "--seeds", seeds.group(1)]


    with st.expander("Run these scenarios again with the latest code"):
        st.caption("Runs the same reductions, seeds, plan and matrix again, so the customer reports pick up new "
                   "sheets and pricing (Monthly view, pallet network charging matrix, overflow rule). The plan itself "
                   "is reused, nothing is re-planned. It writes a new scenario run; pick it above when it is done. "
                   "A reduced run (the whole plan rerun on an orders file) is rebuilt from the Results page instead.")
        again = rerun_args(info)
        if again is None:
            st.warning("This run's run_info.txt does not name a plan folder and matrix that still exist, so it cannot "
                       "be run again from here. Use 'Make new reduction scenarios' above.")
        elif st.button("Run again", type="primary", disabled=running, key="vol_again"):
            lib.start_job(again, "Volume reduction scenarios (again)")
            st.rerun()

    bands = summary["Band"].unique().tolist()
    c1, c2 = st.columns([1, 2])
    band = c1.selectbox("Weeks", bands, index=bands.index("All weeks") if "All weeks" in bands else 0, key="vol_band",
                        help="All weeks, or the lightest, middle or busiest 10 sample weeks.")
    s = summary[summary["Band"] == band]
    pct_list = sorted(s["Reduction %"].unique().tolist())
    alld = s[s["Depot"] == "All depots"]
    order = [m for m in MODES if m in set(alld["Mode"])]
    DAYS_PER_WEEK = 5


    def peaks(rows, keys):
        """Vehicles needed: per week, each depot's busiest day; all depots = the sum of those depot peaks
        (vehicles do not move between depots). Averaged over the weeks, then over the random-order seeds."""
        rows = rows if band == "All weeks" else rows[rows["Band"] == band]
        rows = rows.assign(Seed=rows["Seed"].astype(str)) if "Seed" in rows else rows.assign(Seed="")
        per = rows.groupby(keys + ["Seed", "Week", "Depot"], dropna=False)["Planned vehicles"].max().reset_index()
        tot = per.groupby(keys + ["Seed", "Week"], dropna=False)["Planned vehicles"].sum().reset_index()
        per = pd.concat([per, tot.assign(Depot="All depots")], ignore_index=True)
        wk = per.groupby(keys + ["Seed", "Depot"], dropna=False)["Planned vehicles"].mean().reset_index()
        return wk.groupby(keys + ["Depot"], dropna=False)["Planned vehicles"].mean().rename("Vehicles needed")


    need = peaks(sheets["Scenarios"], ["Mode", "Reduction %"])            # (Mode, %, Depot) -> vehicles needed
    need_base = peaks(sheets["Baseline"], [])                             # Depot -> vehicles needed today

    st.markdown("**Routes per day** = average vehicles out per working day (route-days in the week / 5). "
                "**Vehicles needed** = vehicles on each depot's busiest day of the week, the fleet the week needs; "
                "for all depots, the sum of the depots' busiest days. Both averaged over the sample weeks.")

    # Overview: every option side by side
    st.subheader("The options, all depots")
    c3, c4 = st.columns(2)
    saved = alld.pivot_table(index="Mode", columns="Reduction %", values="Vehicles saved mean").reindex(order)
    saved = saved / DAYS_PER_WEEK
    saved.columns = [f"{c}% less" for c in saved.columns]
    with c3:
        st.markdown("**Routes saved per day**")
        lib.grouped_bars(saved.T.rename_axis("Reduction"), height=260)
    nd = need.xs("All depots", level="Depot").unstack("Reduction %").reindex(order)
    nd = nd.rsub(need_base.get("All depots", 0))                         # vehicles fewer than today
    nd.columns = [f"{c}% less" for c in nd.columns]
    with c4:
        st.markdown("**Fewer vehicles needed** (busiest day)")
        lib.grouped_bars(nd.T.rename_axis("Reduction"), height=260)

    pct = c2.segmented_control("Reduction", pct_list, default=pct_list[0], key="vol_pct",
                               format_func=lambda p: f"{p}%") or pct_list[0]
    t = alld[alld["Reduction %"] == pct].set_index("Mode").reindex(order)
    base_need = need_base.get("All depots")
    st.subheader(f"{pct}% less volume")
    if len(t):
        st.caption(f"Today's plan at full volume: {t['Baseline vehicles per week'].iloc[0] / DAYS_PER_WEEK:,.1f} routes "
                   f"per day, {base_need:,.1f} vehicles needed, {t['Baseline route km per week'].iloc[0]:,.0f} route km "
                   "per week.")
    cols = st.columns(len(t))
    for col, (mode, r) in zip(cols, t.iterrows()):
        n = need.get((mode, pct, "All depots"))
        col.metric(f"{mode}: vehicles needed", f"{n:,.1f}" if n is not None else "",
                   f"{n - base_need:+.1f} vs today" if n is not None and base_need is not None else None,
                   delta_color="off", help=MODE_HELP.get(mode))
    table = pd.DataFrame({
        "Way": t.index,
        "Vehicles needed": [round(need.get((m, pct, "All depots"), float("nan")), 1) for m in t.index],
        "Vehicles needed today": round(base_need, 1) if base_need is not None else None,
        "Routes per day": (t["Planned vehicles mean"] / DAYS_PER_WEEK).round(1).values,
        "Routes saved per day": (t["Vehicles saved mean"] / DAYS_PER_WEEK).round(1).values,
        "Routes saved range (seeds)": [f"{a / DAYS_PER_WEEK:.1f} to {b / DAYS_PER_WEEK:.1f}" if n > 1 else ""
                                       for a, b, n in zip(t["Vehicles saved min"], t["Vehicles saved max"], t["Seeds"])],
        "Route km change %": t["Route km change % mean"].round(1).values,
        "Weight removed %": t["Actual KG removed % mean"].round(1).values,
        "Vehicles over fleet cap (route-days a week)": t["Vehicles over fleet cap mean"].round(1).values,
        "Pallet network kg a week": t["Pallet network KG (plan areas, by own depot) mean"].round(0).values,
    })
    st.dataframe(table, hide_index=True, use_container_width=True)

    mode = st.segmented_control("By depot for", list(t.index), default=list(t.index)[0], key="vol_mode") \
        or list(t.index)[0]
    d = s[(s["Reduction %"] == pct) & (s["Mode"] == mode) & (s["Depot"] != "All depots")]
    st.dataframe(pd.DataFrame({
        "Depot": d["Depot"].values,
        "Vehicles needed today": [round(need_base.get(x, 0), 1) for x in d["Depot"]],
        "Vehicles needed": [round(need.get((mode, pct, x), 0), 1) for x in d["Depot"]],
        "Routes per day today": (d["Baseline vehicles per week"] / DAYS_PER_WEEK).round(1).values,
        "Routes per day": (d["Planned vehicles mean"] / DAYS_PER_WEEK).round(1).values,
        "Routes saved per day": (d["Vehicles saved mean"] / DAYS_PER_WEEK).round(1).values,
        "Route km change %": d["Route km change % mean"].round(1).values,
        "Weight removed %": d["Actual KG removed % mean"].round(1).values,
    }), hide_index=True, use_container_width=True)

    # Customer report and order file for the chosen option
    reports = sheets.get("Reports")
    checks = sheets.get("Checks")
    c1, c2 = st.columns(2)
    rep_file = None
    if reports is not None and not reports.empty:
        r = reports[(reports["Mode"] == mode) & (reports["Reduction %"] == pct)]
        if not r.empty and (folder / str(r["Report"].iloc[0])).is_file():
            rep_file = folder / str(r["Report"].iloc[0])
    order_file = None
    if checks is not None and "File" in checks:
        f = checks[(checks["Section"] == "Order file export") & (checks["Mode"] == mode)
                   & (checks["Reduction %"] == pct)]["File"].dropna()
        if not f.empty:
            cand = lib.env_folder("V_ORDERS_DIR", lib.data_dir("volume_reduction")) / str(f.iloc[0])
            order_file = cand if cand.is_file() else None
    with c1:
        if order_file:
            st.markdown(f"Orders file for this option: `{order_file.name}`")
            if st.button("Rerun the whole plan on it (Run page)", disabled=running):
                st.session_state["job_kind"] = "reduced"
                st.session_state["reduced_file"] = order_file
                st.switch_page("ui/run_page.py")
    with c2:
        if rep_file:
            st.download_button("Download its customer report", rep_file.read_bytes(), file_name=rep_file.name,
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    if rep_file:
        with st.expander(f"Customer report at {pct}% less volume, {mode.lower()}"):
            blocks = lib.read_report(str(rep_file), lib.mtime(rep_file)).get("Customer summary", [])
            lib.show_blocks(blocks)

    with st.expander("Checks and notes"):
        if checks is not None:
            st.dataframe(checks, hide_index=True, use_container_width=True)
        if "Notes" in sheets:
            st.dataframe(sheets["Notes"], hide_index=True, use_container_width=True)
    c1, c2 = st.columns(2)
    with c1:
        lib.export_button(folder, key="vol_zip")
    if c2.button("Open scenario folder", use_container_width=True):
        lib.open_folder(folder)
