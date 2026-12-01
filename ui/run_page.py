"""Run page: choose a job and its inputs, press Start, watch the log."""
from pathlib import Path

import streamlit as st

from ui import lib

st.title("Run")

job = lib.current_job()
running = lib.job_running()

def report_note(cfg):
    """Say up front whether the run will write a customer report (settings.toml [planning])."""
    if cfg.get("planning", {}).get("customer_report", True):
        st.caption("Customer report: on (settings.toml [planning] customer_report = true).")
    else:
        st.warning("Customer report is off: settings.toml [planning] has customer_report = false, so this run "
                   f"writes no customer report. Set it to true on the Settings page ({lib.settings_path()}).")


JOBS = {"full": "Full run", "reduced": "Reduced run", "consolidate": "Consolidate raw data"}
kind = st.radio("Job", list(JOBS), format_func=JOBS.get, horizontal=True, disabled=running, key="job_kind")
e = lib.env()
args, ready = None, True

if kind == "full":
    st.caption("Depot assignment, build matrix, anneal, sweep and planning estimate, with the customer report. "
               "Outputs go to one dated folder under RUN_OUTPUT_DIR.")
    orders = e.get("CONSOLIDATED_PATH") or e.get("C_OUTPUT_PATH") or e.get("ORDERS_PATH")
    if orders and Path(orders).is_file():
        st.markdown(f"Orders file (CONSOLIDATED_PATH): `{Path(orders).name}`")
    else:
        st.error(f"Orders file not found. Set CONSOLIDATED_PATH in .env (now: {orders or 'not set'}), "
                 "or consolidate the raw data first.")
        ready = False
    c1, c2 = st.columns(2)
    matrix = c1.selectbox("Matrix", ["built", "current"], disabled=running,
                          format_func={"built": "Built matrix (rebuilt in step 2, MATRIX_OUT)",
                                       "current": "Existing matrix (MATRIX_CURRENT)"}.get)
    plan_source = c2.selectbox("Plan for the planning estimate", ["sweep", "anneal"], disabled=running,
                               format_func=str.capitalize)
    skip = st.checkbox("Skip depot assignment (keep the current depot file, DEPOT_OUT)", disabled=running)
    cfg, err = lib.settings()
    if err:
        st.error(err)
        ready = False
    elif not skip:
        depots = cfg.get("depots", {})
        stages = [s for s in depots.get("closing_stages", []) if s]
        if len(stages) > 1:
            st.info("Closing in stages: " + ", then ".join(
                f"stage {n}: {', '.join(s)}" for n, s in enumerate(stages, 1))
                + ". The depot assignment workbook gets a Stage column and a Changes by stage sheet.")
        elif depots.get("closing"):
            st.caption(f"Closing: {', '.join(depots['closing'])} (settings.toml [depots]).")
    if not err:
        report_note(cfg)
    if not e.get("RUN_OUTPUT_DIR"):
        st.warning("RUN_OUTPUT_DIR is not set in .env, so the outputs go to the separate anneal, sweep and "
                   "plan folders instead of one run folder.")
    args = ["full", "--matrix", matrix, "--plan-source", plan_source] + (["--skip-assignment"] if skip else [])

elif kind == "reduced":
    st.caption("Reruns matrix, anneal, sweep and planning estimate on a reduced-volume orders file, reusing the "
               "depot assignment, then compares with a full-volume run.")
    folder, files = lib.volume_files()
    if not files:
        st.error(f"No reduced order files in {folder}. Make them with steps/scenario_reduction.py.")
        ready = False
    else:
        if st.session_state.get("reduced_file") not in files:
            st.session_state.pop("reduced_file", None)
        orders = st.selectbox("Reduced orders file", files, format_func=lib.file_label, disabled=running,
                              key="reduced_file")
        runs = lib.find_runs()
        base = runs[(runs["Results"] == "Yes") & (runs["Type"] != "Reduced run")]
        options = [""] + base["Folder"].tolist()
        baseline = st.selectbox(
            "Compare with (full-volume run)", options, disabled=running,
            format_func=lambda f: "Newest full-volume run (default)" if not f
            else lib.run_label(base[base["Folder"] == f].iloc[0]))
        plan_source = st.selectbox("Plan for the planning estimate", ["sweep", "anneal"], disabled=running,
                                   format_func=str.capitalize)
        cfg, err = lib.settings()
        if not err:
            report_note(cfg)
        out = st.text_input("Output folder (optional, leave empty for R_OUTPUT_DIR)", disabled=running,
                            help="A short folder such as C:/runs/r20 keeps Windows and Excel path lengths safe.")
        args = (["reduced", str(orders), "--plan-source", plan_source]
                + (["--baseline", baseline] if baseline else []) + (["--out", out.strip()] if out.strip() else []))

else:
    st.caption("Consolidates builder orders in the raw export (data/raw) into the consolidated orders file "
               "(CONSOLIDATED_PATH).")
    folder, files = lib.raw_files()
    if not files:
        st.error(f"No raw export (.csv) in {folder}.")
        ready = False
    else:
        raw = st.selectbox("Raw export", files, format_func=lib.file_label, disabled=running)
        st.markdown(f"Writes: `{e.get('CONSOLIDATED_PATH') or 'CONSOLIDATED_PATH not set'}`")
        args = ["consolidate", "--raw", str(raw)]

c1, c2, _ = st.columns([1, 1, 4])
if c1.button("Start", type="primary", disabled=running or not ready or args is None, use_container_width=True):
    lib.start_job(args, JOBS[kind])
    st.rerun()
if c2.button("Stop", disabled=not running, use_container_width=True,
             help="Stops the job. Files it has already written stay where they are."):
    lib.stop_job()
    st.rerun()
if running:
    st.caption("Only one job runs at a time. You can leave this page; the job keeps running.")


st.divider()
lib.live_log()
