# full_run.py - runs the whole pipeline. Keep it in the same folder as the scripts.
import os

from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()                      # read .env before any script reads its settings

# RUN_OUTPUT_DIR in .env (optional): this run's outputs go to one dated folder,
#   RUN_OUTPUT_DIR/Run_<MM-DD_HH-MM>/  run_info.txt, Anneal/, Sweep/, Plan/
# instead of A_OUTPUT_DIR, S_OUTPUT_DIR and P_OUTPUT_DIR. Set before the imports, which read them.
RUN_BASE = (os.getenv("RUN_OUTPUT_DIR") or "").strip().strip('"').strip("'")
OUT_DIR = Path(RUN_BASE) / f"Run_{datetime.now():%m-%d_%H-%M}" if RUN_BASE else None
if OUT_DIR:
    for key, sub in (("A_OUTPUT_DIR", "Anneal"), ("S_OUTPUT_DIR", "Sweep"), ("P_OUTPUT_DIR", "Plan")):
        (OUT_DIR / sub).mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(OUT_DIR / sub)
    os.environ["RUN_SUBFOLDER"] = "0"              # files straight into Anneal/Sweep/Plan

import common.matrix_common as matrix_common
from common.matrix_common import ask_skip, select_matrix_path

import Matrix.assign_depot
import Matrix.build_matrix
import anneal_regional
import sweep_plan
import planning_estimate

anneal_regional.AUTO_OPEN = False  # unattended: skip os.startfile

if OUT_DIR:
    from run_info import write_run_info
    write_run_info(OUT_DIR, "full_run.py", [
        ("Orders data", os.getenv("CONSOLIDATED_PATH") or os.getenv("C_OUTPUT_PATH") or os.getenv("ORDERS_PATH")),
        ("Depot file", os.getenv("DEPOT_ASSIGNED")), ("Output", OUT_DIR)])
    print(f"Saving this run to: {OUT_DIR}")

# Ask once which matrix to use. The anneal, sweep and planning estimate all call
# select_matrix_path(), which returns this answer instead of asking again.
# must_exist=False: the built matrix is (re)written by step 2, so it may not exist yet.
matrix_common.MATRIX_PATH = select_matrix_path(must_exist=False)


def step(title, fn):
    print(f"\n=== {title} ===")
    fn()                           # an exception or SystemExit stops the run here


def sweep_newest_anneal():
    """Step 4 without the "Enter the number to use" prompt: the sweep takes the newest anneal run.

    Step 3 has just written its Run_<stamp> folder, so the newest run is that one.
    planning_estimate.AUTO is switched on for the sweep only and put back afterwards,
    so step 5 still asks as it does now (settings.toml [planning] auto decides there).
    """
    expected = (anneal_regional.OUTPUT_DIR / f"Run_{anneal_regional.RUN_STAMP}"   # folder step 3 wrote
                if anneal_regional.RUN_SUBFOLDER else anneal_regional.OUTPUT_DIR)
    saved_auto = planning_estimate.AUTO
    saved_choose = planning_estimate.choose_plan_source

    def choose_newest():
        chosen = saved_choose()    # lists the 5 newest runs, then takes the newest (AUTO is on)
        print(f"Sweep auto-picked anneal run: {chosen}")
        if chosen != expected:
            print(f"WARNING: this is not the run step 3 just made ({expected}). "
                  "Check the anneal output folder before using the sweep results.")
        return chosen

    planning_estimate.AUTO = True
    planning_estimate.choose_plan_source = choose_newest
    try:
        sweep_plan.main()
    finally:
        planning_estimate.AUTO = saved_auto
        planning_estimate.choose_plan_source = saved_choose


if ask_skip(5):
    print("Depot assignment/Anneal Skipped.")
else:
    step("1. Depot assignment", Matrix.assign_depot.main)

step("2. Build matrix", Matrix.build_matrix.main)

if not matrix_common.MATRIX_PATH.exists():
    raise SystemExit(f"Matrix not found: {matrix_common.MATRIX_PATH}")
print(f"\nUsing matrix for all steps: {matrix_common.MATRIX_PATH}")
if not matrix_common.MATRIX_PATH.exists():
    raise SystemExit(f"Matrix not found: {matrix_common.MATRIX_PATH}")
print(f"\nUsing matrix for all steps: {matrix_common.MATRIX_PATH}")

step("3. Anneal", anneal_regional.main)
step("4. Sweep", sweep_newest_anneal)
step("5. Planning estimate", planning_estimate.main) 
