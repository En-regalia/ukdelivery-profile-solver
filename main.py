"""Start here: runs a job from a menu in the terminal, from options on the command line, or from the app.

Run from the project root (the folder this file is in):
    python main.py                      menu in the terminal, the steps ask their questions as before
    streamlit run app.py                the app (or double-click Start_app.bat), which starts the jobs below

With options, nothing is asked while the job runs (the app starts jobs this way):
    python main.py full --matrix built [--skip-assignment] [--plan-source sweep]
    python main.py reduced data/volume_reduction/20Rand_11-30_14-05.csv [--baseline <run folder>] [--out <folder>]
    python main.py consolidate [--raw <file in data/raw>]
    python main.py report <run folder> [--plan-source sweep]   planning estimate + customer report again
    python main.py orders <run folder> [--orders <csv>] [--plan-source sweep]   orders list with the new depot
    python main.py scenario --plan <run folder>/Sweep [--matrix built] [--pcts 10,15,20]
    python main.py merging --plan <run folder>/Sweep [--matrix built]   order merging on fewer delivery days

Every script lives in common/, steps/ or tools/. Starting from here puts the project root on the
import path, so `import settings`, `common.matrix_common` and `steps.planning_estimate` all resolve.
One job runs per start: each job sets its own output folders before the scripts load, so start
main.py again for the next one.
"""
import argparse
import os
import runpy
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)                         # .env and settings.toml are found from the project root


def full_run():
    from steps import full_run
    full_run.main()


def reduced_run(argv=()):
    # reduced_run.py reads its own arguments; with none it asks for the orders file
    sys.argv = [str(ROOT / "steps" / "reduced_run.py"), *argv]
    runpy.run_path(str(ROOT / "steps" / "reduced_run.py"), run_name="__main__")


def scenario_reduction(argv=()):
    # scenario_reduction.py reads its own arguments (--plan, --matrix, --pcts ...) and asks nothing
    sys.argv = [str(ROOT / "steps" / "scenario_reduction.py"), *argv]
    runpy.run_path(str(ROOT / "steps" / "scenario_reduction.py"), run_name="__main__")


def order_merging(argv=()):
    # order_merging.py reads its own arguments (--plan, --matrix, --orders, --out) and asks nothing
    from steps import order_merging as om
    om.main(list(argv))


def report_run(run, plan_source="sweep", matrix="built"):
    """Planning estimate (and so the customer report) again on an existing run's plan, without the depot
    assignment, matrix, anneal or sweep. Outputs go to the run's own Plan folder with a new stamp; the
    app shows the newest. Orders: the file in the run's run_info.txt; a reduced run also uses its own matrix."""
    run = Path(run)
    info = {}
    if (run / "run_info.txt").is_file():
        for line in (run / "run_info.txt").read_text(encoding="utf-8", errors="replace").splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                info[k.strip()] = v.strip()
    folders = {"A_OUTPUT_DIR": run / "Anneal", "S_OUTPUT_DIR": run / "Sweep", "P_OUTPUT_DIR": run / "Plan"}
    plan_dir = folders["S_OUTPUT_DIR" if plan_source == "sweep" else "A_OUTPUT_DIR"]
    if not plan_dir.is_dir():
        raise SystemExit(f"No {plan_dir.name} folder in {run}: is this a run folder?")
    for key, folder in folders.items():
        folder.mkdir(exist_ok=True)
        os.environ[key] = str(folder)
    os.environ["RUN_SUBFOLDER"] = "0"
    orders = info.get("Orders data") or info.get("Source data")
    if orders and Path(orders).is_file():
        os.environ["CONSOLIDATED_PATH"] = orders
    elif orders:
        print(f"Orders file of that run not found ({orders}); using CONSOLIDATED_PATH from .env")
    own_matrix = sorted((run / "Matrix").glob("Matrix_*.csv")) if (run / "Matrix").is_dir() else []
    if own_matrix:                                  # reduced runs build their own matrix
        os.environ["MATRIX_CHOICE"] = str(own_matrix[-1])
    print(f"Run folder: {run}\nOrders: {os.getenv('CONSOLIDATED_PATH')}\n"
          f"Matrix: {os.getenv('MATRIX_CHOICE')}\nPlan: {plan_source}")
    from steps import planning_estimate
    planning_estimate.main()
    print(f"Outputs in: {run}")


def orders_export(run, orders=None, plan_source="sweep"):
    """The orders file given back with each order's new delivery depot and day under a finished run's plan
    (steps/orders_export.py), into <run>/Orders_export/. Nothing in the run is changed."""
    from steps import orders_export as oe
    oe.export(run, orders, plan_source)


def consolidate_raw():
    from tools import consolidate_builders
    consolidate_builders.main()


# (key, label, function). Trim this list to the jobs you use.
MENU = [
    ("1", "Full run (depot assignment, matrix, anneal, sweep, planning estimate)", full_run),
    ("2", "Reduced run (rerun on a reduced-volume orders file)", reduced_run),
    ("3", "Consolidate raw data (data/raw -> CONSOLIDATED_PATH)", consolidate_raw),
]


def choose():
    print("\nWhat would you like to run?")
    for key, label, _ in MENU:
        print(f"  {key}. {label}")
    print("  q. Quit")
    jobs = {key: fn for key, _, fn in MENU}
    while True:
        try:
            answer = input("Enter a number: ").strip().lower()
        except EOFError:
            return None
        if answer in ("q", "quit"):
            return None
        if answer in jobs:
            return jobs[answer]
        print("Not on the list, try again.")


def parse_args(argv):
    p = argparse.ArgumentParser(description="Run a planning job without questions in the terminal.")
    sub = p.add_subparsers(dest="job", required=True)
    f = sub.add_parser("full", help="depot assignment, matrix, anneal, sweep, planning estimate")
    f.add_argument("--matrix", default="built",
                   help='"built" (MATRIX_OUT, rebuilt in step 2), "current" (MATRIX_CURRENT) or a file path')
    f.add_argument("--skip-assignment", action="store_true", help="keep the existing depot assignment file")
    f.add_argument("--plan-source", choices=["sweep", "anneal"], default="sweep",
                   help="plan the planning estimate uses (default sweep)")
    r = sub.add_parser("reduced", help="rerun on a reduced-volume orders file")
    r.add_argument("orders", help="reduced orders CSV in data/volume_reduction")
    r.add_argument("--baseline", help="full-volume run folder or Example_weeks_*.xlsx to compare against")
    r.add_argument("--out", help="output folder (default R_OUTPUT_DIR/Run_<MM-DD_HH-MM>)")
    r.add_argument("--plan-source", choices=["sweep", "anneal"], default="sweep")
    s = sub.add_parser("scenario", help="volume reduction scenarios (scenario_reduction.py)")
    s.add_argument("--plan", required=True, help="plan folder of a run (its Sweep or Anneal folder) or one plan file")
    s.add_argument("--matrix", default="built", help='"built", "current" or a path: the one that run used')
    s.add_argument("--pcts", default="10,15,20", help="reductions in percent, comma separated")
    s.add_argument("--seeds", default="20", help="random-orders seeds")
    s.add_argument("--out", help="output folder (default R_OUTPUT_DIR)")
    m = sub.add_parser("merging", help="order merging: one customer's orders on the same delivery day merged")
    m.add_argument("--plan", required=True, help="plan folder of a run (its Sweep or Anneal folder) or one plan file")
    m.add_argument("--matrix", default="built", help='"built", "current" or a path: the one that run used')
    m.add_argument("--orders", help="orders CSV (default: CONSOLIDATED_PATH in .env)")
    m.add_argument("--out", help="output folder (default R_OUTPUT_DIR)")
    rp = sub.add_parser("report", help="planning estimate and customer report again for an existing run")
    rp.add_argument("run", help="the run folder (Run_<stamp>)")
    rp.add_argument("--plan-source", choices=["sweep", "anneal"], default="sweep")
    rp.add_argument("--matrix", default="built", help='"built", "current" or a path: the one that run used')
    oe = sub.add_parser("orders", help="orders list with the new delivery depot for a finished run")
    oe.add_argument("run", help="the run folder (Run_<stamp>)")
    oe.add_argument("--orders", help="orders CSV (default: the orders file the run used)")
    oe.add_argument("--plan-source", choices=["sweep", "anneal"], default="sweep")
    c = sub.add_parser("consolidate", help="consolidate the raw export in data/raw")
    c.add_argument("--raw", help="raw file name in data/raw (or a full path); default: the only one there")
    return p.parse_args(argv)


def run_with_options(argv):
    """Job chosen on the command line: answers go in through the environment, so no step waits."""
    a = parse_args(argv)
    os.environ["NO_PROMPTS"] = "1"
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    if a.job == "full":
        os.environ["MATRIX_CHOICE"] = a.matrix
        os.environ["SKIP_ASSIGNMENT"] = "1" if a.skip_assignment else "0"
        os.environ["PLAN_SOURCE"] = a.plan_source
        job, args = full_run, ()
    elif a.job == "reduced":
        os.environ["PLAN_SOURCE"] = a.plan_source
        extra = [a.orders] + (["--baseline", a.baseline] if a.baseline else []) + (["--out", a.out] if a.out else [])
        job, args = reduced_run, (extra,)
    elif a.job == "scenario":
        extra = ["--plan", a.plan, "--matrix", a.matrix, "--pcts", a.pcts, "--seeds", a.seeds] + \
                (["--out", a.out] if a.out else [])
        job, args = scenario_reduction, (extra,)
    elif a.job == "merging":
        extra = ["--plan", a.plan, "--matrix", a.matrix] + (["--orders", a.orders] if a.orders else []) + \
                (["--out", a.out] if a.out else [])
        job, args = order_merging, (extra,)
    elif a.job == "report":
        os.environ["PLAN_SOURCE"] = a.plan_source
        os.environ["MATRIX_CHOICE"] = a.matrix
        job, args = report_run, (a.run, a.plan_source, a.matrix)
    elif a.job == "orders":
        job, args = orders_export, (a.run, a.orders, a.plan_source)
    else:
        if a.raw:
            os.environ["RAW_FILE"] = a.raw
        job, args = consolidate_raw, ()
    print(f"Job: {a.job}  ({' '.join(argv)})", flush=True)
    try:
        job(*args)
    except SystemExit as e:
        if e.code not in (None, 0):
            print(f"\nJOB STOPPED: {e.code}" if isinstance(e.code, str) else "\nJOB STOPPED", flush=True)
            raise SystemExit(1)
    except BaseException:
        traceback.print_exc()
        print("\nJOB FAILED (error above)", flush=True)
        raise SystemExit(1)
    print("\nJOB FINISHED", flush=True)


def main():
    if len(sys.argv) > 1:
        run_with_options(sys.argv[1:])
        return
    job = choose()
    if job is None:
        print("Nothing run.")
        return
    sys.argv = [sys.argv[0]]          # the jobs read their own arguments; none are passed from the menu
    job()


if __name__ == "__main__":
    main()
