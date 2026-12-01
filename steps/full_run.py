# full_run.py - runs the whole pipeline: depot assignment, matrix, anneal, sweep, planning estimate.
# Start it from main.py in the project root (option 1). On its own: python steps/full_run.py
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # project root: common/, steps/, settings.py

from dotenv import load_dotenv


def step(title, fn):
    print(f"\n=== {title} ===")
    fn()                           # an exception or SystemExit stops the run here


def copy_assignment(assign_depot, folder):
    """Copy this run's depot assignment outputs (workbook, coverage map, depot files) into the run folder,
    so the app and anyone opening the run folder find them with the run."""
    import shutil
    out = assign_depot.DEPOT_OUT
    files = [f for f in out.parent.glob(f"*_{assign_depot.RUN_STAMP}.*")]
    files += [f for f in out.parent.glob(f"{out.stem}*{out.suffix}")]      # DEPOT_OUT and its _stageN files
    folder.mkdir(parents=True, exist_ok=True)
    for f in files:
        try:
            shutil.copy2(f, folder / f.name)
        except OSError as e:
            print(f"Not copied to the run folder: {f.name} ({e})")
    print(f"Depot assignment copied to: {folder}")


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")   # read .env before any script reads its settings

    # RUN_OUTPUT_DIR in .env (optional): this run's outputs go to one dated folder,
    #   RUN_OUTPUT_DIR/Run_<MM-DD_HH-MM>/  run_info.txt, Anneal/, Sweep/, Plan/
    # instead of A_OUTPUT_DIR, S_OUTPUT_DIR and P_OUTPUT_DIR. Set before the imports below, which read them.
    run_base = (os.getenv("RUN_OUTPUT_DIR") or "").strip().strip('"').strip("'")
    out_dir = Path(run_base) / f"Run_{datetime.now():%m-%d_%H-%M}" if run_base else None
    if out_dir:
        for key, sub in (("A_OUTPUT_DIR", "Anneal"), ("S_OUTPUT_DIR", "Sweep"), ("P_OUTPUT_DIR", "Plan")):
            (out_dir / sub).mkdir(parents=True, exist_ok=True)
            os.environ[key] = str(out_dir / sub)
        os.environ["RUN_SUBFOLDER"] = "0"              # files straight into Anneal/Sweep/Plan

    import common.matrix_common as matrix_common
    from common.matrix_common import ask_skip, select_matrix_path
    import steps.assign_depot
    import steps.build_matrix
    from steps import anneal_regional, planning_estimate, sweep_plan

    anneal_regional.AUTO_OPEN = False  # unattended: skip os.startfile

    if out_dir:
        from common.run_info import consolidated_path, write_run_info
        write_run_info(out_dir, "full_run.py", [
            ("Orders data", consolidated_path()), ("Depot file", os.getenv("DEPOT_ASSIGNED")),
            ("Output", out_dir)])
        print(f"Saving this run to: {out_dir}")

    # Ask once which matrix to use. The anneal, sweep and planning estimate all call
    # select_matrix_path(), which returns this answer instead of asking again.
    # must_exist=False: the built matrix is (re)written by step 2, so it may not exist yet.
    matrix_common.MATRIX_PATH = select_matrix_path(must_exist=False)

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
        print("Depot assignment skipped.")
    else:
        step("1. Depot assignment", steps.assign_depot.main)
        if out_dir:
            copy_assignment(steps.assign_depot, out_dir / "Assignment")

    step("2. Build matrix", steps.build_matrix.main)

    if not matrix_common.MATRIX_PATH.exists():
        raise SystemExit(f"Matrix not found: {matrix_common.MATRIX_PATH}")
    print(f"\nUsing matrix for all steps: {matrix_common.MATRIX_PATH}")

    step("3. Anneal", anneal_regional.main)
    step("4. Sweep", sweep_newest_anneal)
    step("5. Planning estimate", planning_estimate.main)
    if out_dir:
        print(f"\nDone. Outputs in: {out_dir}")


if __name__ == "__main__":
    main()
