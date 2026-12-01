# reduced_run.py - reruns the pipeline on a reduced-volume orders file from scenario_reduction.py.
# Start it from main.py in the project root (option 2), or on its own as below.
#
# Steps: build matrix, anneal, sweep, planning estimate. Depot assignment is skipped: the
# existing depot assignment file (DEPOT_OUT in .env) is reused as it is.
#
# Run, for example:
#   python steps/reduced_run.py "C:/.../data/volume_reduction/10Blanket_11-27_10-00.csv"
# or with no argument, and paste the path when asked.
#
# The reduced file stands in for CONSOLIDATED_PATH (build_matrix, sweep and
# planning estimate) for this run only; .env is not changed. Everything this run writes goes
# into one dated folder, so the full-volume matrix and runs are left alone:
#   R_OUTPUT_DIR/Run_<MM-DD_HH-MM>/
#       run_info.txt       when, source data file, reduction method, depot file, key settings
#       Matrix/            matrix and unassigned-areas check built from the reduced orders
#       Anneal/            the anneal workbooks and maps, straight in the folder (no Run_ subfolder)
#       Sweep/
#       Plan/
#       Reduction_comparison_<stamp>.xlsx   against a full-volume run (--baseline, default the newest
#                          planning workbook under RUN_OUTPUT_DIR, else P_OUTPUT_DIR)
# Use --out to put that folder somewhere else.
import argparse
import os
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # project root: common/, steps/, settings.py

from dotenv import load_dotenv
load_dotenv()                      # read .env before any script reads its settings


def clean(text):
    return (text or "").strip().strip('"').strip("'")


def parse_args():
    p = argparse.ArgumentParser(
        description="Rerun matrix, anneal, sweep and planning estimate on a reduced-volume orders file.")
    p.add_argument("orders", nargs="?",
                   help="reduced orders CSV (data/volume_reduction/<pct><Mode>_<MM-DD_HH-MM>.csv). "
                        "Asked for if left out.")
    p.add_argument("--out", help="folder for this run's outputs "
                                 "(default: R_OUTPUT_DIR/Run_<MM-DD_HH-MM>)")
    p.add_argument("--baseline", help="full-volume run to compare against: its run folder or its "
                                      "Example_weeks_*.xlsx (default: the newest under RUN_OUTPUT_DIR, "
                                      "else P_OUTPUT_DIR)")
    return p.parse_args()


def ask_orders_path():
    while True:
        path = Path(clean(input("Please enter path to the reduced orders csv file: ")))
        if path.is_file():
            return path
        print(f"File not found: {path}")


def default_out_dir():
    """R_OUTPUT_DIR/Run_<MM-DD_HH-MM>: one dated output folder per run, whatever the orders file."""
    base = clean(os.getenv("R_OUTPUT_DIR"))
    if not base:
        raise SystemExit("R_OUTPUT_DIR is not set in .env (the volume reduction output folder). "
                         "Set it, or give an output folder with --out.")
    return Path(base) / f"Run_{datetime.now():%m-%d_%H-%M}"


# Longest paths a run writes below OUT_DIR (files sit straight in Anneal, Sweep and Plan, no Run_ folder;
# Bristol_Outbase is the longest depot name):
#   workbook  Sweep/Anneal_Bristol_Outbase_Regional_Sweep_11-30_12-32.xlsx       (61)
#   picture   Plan/Example_maps/Bristol_Outbase/2026-W42_2-Tue_HGV12_Longest.png  (66)
LONGEST_XLSX, LONGEST_FILE = 61, 66
EXCEL_MAX_PATH = 218        # Excel will not open a workbook whose full path is longer
WIN_MAX_PATH = 259          # Windows MAX_PATH (260) less the terminating character


def windows_long_paths_on():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as k:
            return winreg.QueryValueEx(k, "LongPathsEnabled")[0] == 1
    except Exception:
        return False


def check_path_length(out_dir):
    """Stop before the long steps if a workbook path would pass Excel's 218 characters, or any file
    Windows' 260 (unless Windows long paths are on)."""
    if os.name != "nt":
        return
    n = len(str(out_dir)) + 1
    over = []
    if n + LONGEST_XLSX > EXCEL_MAX_PATH:
        over.append(f"workbooks about {n + LONGEST_XLSX} characters (Excel opens up to {EXCEL_MAX_PATH})")
    if n + LONGEST_FILE > WIN_MAX_PATH and not windows_long_paths_on():
        over.append(f"map pictures about {n + LONGEST_FILE} characters (Windows allows up to 260)")
    if over:
        raise SystemExit(
            "Output paths would be too long: " + "; ".join(over) + ".\n"
            f"  Output folder ({len(str(out_dir))} characters): {out_dir}\n"
            f"Keep the output folder to {EXCEL_MAX_PATH - 1 - LONGEST_XLSX} characters or less: shorten "
            "R_OUTPUT_DIR in .env or the scenario folder names, or use --out, e.g.  "
            "python steps/reduced_run.py \"<orders csv>\" --out C:/runs/r20")


args = parse_args()
ORDERS = Path(clean(args.orders)) if args.orders else ask_orders_path()
if not ORDERS.is_file():
    kind = "a folder" if ORDERS.is_dir() else "not found"
    raise SystemExit(f"Reduced orders file {kind}: {ORDERS}")
ORDERS = ORDERS.resolve()


def check_orders_file(path):
    """Stop early, with a plain message, if the file is not an orders CSV as scenario_reduction.py writes it
    (UTF-8 text, the raw orders header with date, Weight, stateText and Postcode Area columns)."""
    import pandas as pd
    with open(path, "rb") as f:
        head = f.read(4)
    if head[:2] == b"PK":
        raise SystemExit(f"{path.name} is an Excel workbook (or other zip file), not a CSV. Use the "
                         "<pct><Mode>_<MM-DD_HH-MM>.csv file in data/volume_reduction.")
    try:
        cols = pd.read_csv(path, nrows=0, encoding="utf-8-sig").columns
    except UnicodeDecodeError:
        raise SystemExit(f"{path.name} is not UTF-8 text, so it is not an untouched file from scenario_reduction.py "
                         "(was it opened and saved in Excel?). Run scenario_reduction.py again, or use its "
                         "<pct><Mode>_<MM-DD_HH-MM>.csv without opening it in Excel.")
    need = ["date", "Weight", "stateText", "Postcode Area"]
    missing = [c for c in need if c not in [str(c).strip() for c in cols]]
    if missing:
        raise SystemExit(f"{path.name} does not look like an orders file: {len(cols)} columns, missing {missing}.\n"
                         f"Columns found: {', '.join(map(str, cols[:10]))}{' ...' if len(cols) > 10 else ''}\n"
                         "Use a <pct><Mode>_<MM-DD_HH-MM>.csv file in data/volume_reduction "
                         "(not one in its removed/ folder, the Scenario_reduction workbook or a summary CSV).")


check_orders_file(ORDERS)

from common.run_info import depot_file
DEPOT_ASSIGNED = depot_file()                 # DEPOT_OUT in .env (old name DEPOT_ASSIGNED still read)
if DEPOT_ASSIGNED is None or not DEPOT_ASSIGNED.is_file():
    raise SystemExit(f"Depot assignment file not found: DEPOT_OUT={DEPOT_ASSIGNED or 'not set'}\n"
                     "Run a full run (or steps/assign_depot.py) first, or point DEPOT_OUT in .env at the "
                     "postcode_depot_assigned.csv it wrote.")

OUT_DIR = (Path(clean(args.out)) if args.out else default_out_dir()).resolve()
check_path_length(OUT_DIR)
folders = {
    "A_OUTPUT_DIR": OUT_DIR / "Anneal",
    "S_OUTPUT_DIR": OUT_DIR / "Sweep",
    "P_OUTPUT_DIR": OUT_DIR / "Plan",
}
for folder in [*folders.values(), OUT_DIR / "Matrix"]:
    folder.mkdir(parents=True, exist_ok=True)

# Baseline for the reduction comparison, found now: P_OUTPUT_DIR is pointed at this run below.
from steps import reduction_compare
if args.baseline:
    BASELINE = reduction_compare.find_plan_workbook(args.baseline)
    if not BASELINE:
        raise SystemExit(f"No Example_weeks_*.xlsx found at --baseline {args.baseline}")
else:
    BASELINE = reduction_compare.default_baseline()

from common.run_info import write_run_info, reduction_method
write_run_info(OUT_DIR, "reduced_run.py", [
    ("Source data", ORDERS), ("Method", reduction_method(ORDERS) or "not from the file name"),
    ("Depot file", f"{DEPOT_ASSIGNED} (reused, not reassigned)"),
    ("Baseline", BASELINE or "none found (comparison shows reduced figures only)"),
    ("Steps", "build matrix, anneal, sweep, planning estimate, reduction comparison"), ("Output", OUT_DIR)])

# The scripts read these at import, so they are set before the imports below.
# os.environ wins over .env: the scripts' own load_dotenv() calls do not override it.
os.environ["RUN_SUBFOLDER"] = "0"                        # files straight into Anneal/Sweep/Plan (short paths)
os.environ["CONSOLIDATED_PATH"] = str(ORDERS)            # build_matrix, sweep and planning estimate (orders prompt default)
os.environ["MATRIX_OUT"] = str(OUT_DIR / "Matrix" / f"Matrix_{ORDERS.stem}.csv")
os.environ["CHECK_OUT"] = str(OUT_DIR / "Matrix" / f"Unassigned_areas_{ORDERS.stem}.csv")
for key, folder in folders.items():
    os.environ[key] = str(folder)

import common.matrix_common as matrix_common

import steps.build_matrix
from steps import anneal_regional
from steps import sweep_plan
from steps import planning_estimate

anneal_regional.AUTO_OPEN = False  # unattended: skip os.startfile

# Every step uses the matrix built from the reduced orders; no matrix prompt.
matrix_common.MATRIX_PATH = Path(os.environ["MATRIX_OUT"])

print(f"Reduced orders:  {ORDERS}")
print(f"Depot assignment (reused): {DEPOT_ASSIGNED}")
print(f"Outputs:         {OUT_DIR}")


def step(title, fn):
    print(f"\n=== {title} ===")
    fn()                           # an exception or SystemExit stops the run here


def sweep_newest_anneal():
    """Step 3 without the "Enter the number to use" prompt: the sweep takes the newest anneal run.

    Same as in full_run.py. Step 2 has just saved its workbooks straight into this run's own
    anneal folder, so the newest run is that one. planning_estimate.AUTO is switched on for the
    sweep only and put back afterwards, so step 4 still asks as it does in full_run.py.
    """
    expected = anneal_regional.OUTPUT_DIR            # step 2 saves straight into it (RUN_SUBFOLDER=0)
    saved_auto = planning_estimate.AUTO
    saved_choose = planning_estimate.choose_plan_source

    def choose_newest():
        chosen = saved_choose()
        print(f"Sweep auto-picked anneal run: {chosen}")
        if chosen != expected:
            print(f"WARNING: this is not the run step 2 just made ({expected}). "
                  "Check the anneal output folder before using the sweep results.")
        return chosen

    planning_estimate.AUTO = True
    planning_estimate.choose_plan_source = choose_newest
    try:
        sweep_plan.main()
    finally:
        planning_estimate.AUTO = saved_auto
        planning_estimate.choose_plan_source = saved_choose


step("1. Build matrix (reduced orders)", steps.build_matrix.main)

if not matrix_common.MATRIX_PATH.exists():
    raise SystemExit(f"Matrix not found: {matrix_common.MATRIX_PATH}")
print(f"\nUsing matrix for all steps: {matrix_common.MATRIX_PATH}")

step("2. Anneal", anneal_regional.main)
step("3. Sweep", sweep_newest_anneal)
step("4. Planning estimate", planning_estimate.main)


def compare_with_baseline():
    reduced = reduction_compare.find_plan_workbook(OUT_DIR / "Plan")
    if not reduced:
        print("No planning workbook in this run, so no comparison")
        return
    out = reduction_compare.compare(reduced, BASELINE, OUT_DIR)
    print(f"Baseline: {BASELINE or 'none found (reduced figures only; use --baseline)'}")
    print(f"Saved {out}")


step("5. Reduction comparison", compare_with_baseline)
print(f"\nDone. Outputs in: {OUT_DIR}")
