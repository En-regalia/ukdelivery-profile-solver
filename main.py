"""Start here: shows a menu in the terminal and runs the chosen job.

Run from the project root (the folder this file is in):
    python main.py

Every script lives in common/, steps/ or tools/. Starting from here puts the project root on the
import path, so `import settings`, `common.matrix_common` and `steps.planning_estimate` all resolve.
One job runs per start: each job sets its own output folders before the scripts load, so start
main.py again for the next one.
"""
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def full_run():
    from steps import full_run
    full_run.main()


def reduced_run():
    runpy.run_path(str(ROOT / "steps" / "reduced_run.py"), run_name="__main__")   # asks for the orders file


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


def main():
    job = choose()
    if job is None:
        print("Nothing run.")
        return
    sys.argv = [sys.argv[0]]          # the jobs read their own arguments; none are passed from the menu
    job()


if __name__ == "__main__":
    main()
