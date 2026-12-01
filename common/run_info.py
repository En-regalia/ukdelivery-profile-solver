"""Folder layout for order data, and the run_info.txt written into every dated run folder.

Order data (inputs) lives under data/ in the project root:
    data/raw/               the raw export (found by pick_raw_file(), no .env setting)
    data/consolidated/      consolidate_builders.py output, read by the other scripts (CONSOLIDATED_PATH)
    data/volume_reduction/  scenario_reduction.py reduced order files, e.g. 20Rand_11-30_14-05.csv
                              (V_ORDERS_DIR); the rows taken out go to its removed/ subfolder
Outputs go to a dated run folder, Run_<MM-DD_HH-MM>, holding run_info.txt and the step subfolders.
"""
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]       # project root (this file is in common/)
ORDERS_DIR = PROJECT_DIR / "data"
MODE_NAMES = {"Blanket": "Blanket", "Rand": "Random orders", "Furth": "Area, furthest first",
              "Near": "Area, nearest first"}


def env_path(key):
    return (os.getenv(key) or "").strip().strip('"').strip("'")


RAW_EXTS = {".csv"}
OLD_ORDER_VARS = ("C_OUTPUT_PATH", "ORDERS_PATH")   # replaced by CONSOLIDATED_PATH
_warned = []


def consolidated_path(required=False):
    """The consolidated orders file: CONSOLIDATED_PATH in .env. The old names C_OUTPUT_PATH and
    ORDERS_PATH still work, with a note to rename them. None (or stop, if required) when not set."""
    value = env_path("CONSOLIDATED_PATH")
    if not value:
        for old in OLD_ORDER_VARS:
            value = env_path(old)
            if value:
                if not _warned:
                    _warned.append(old)
                    print(f"Note: {old} in .env is now called CONSOLIDATED_PATH, please rename it.")
                break
    if not value and required:
        raise SystemExit("CONSOLIDATED_PATH is not set in .env. Set it to the consolidated orders file, e.g.\n"
                         f"    CONSOLIDATED_PATH={ORDERS_DIR / 'consolidated' / 'Orders_consolidated.csv'}")
    return Path(value) if value else None


def depot_file():
    """The depot assignment file (postcode area -> depot): DEPOT_OUT in .env, which assign_depot.py writes and
    build_matrix.py reads. The old name DEPOT_ASSIGNED still works when DEPOT_OUT is not set. None if neither."""
    value = env_path("DEPOT_OUT")
    if not value and env_path("DEPOT_ASSIGNED"):
        value = env_path("DEPOT_ASSIGNED")
        if "DEPOT_ASSIGNED" not in _warned:
            _warned.append("DEPOT_ASSIGNED")
            print("Note: DEPOT_ASSIGNED in .env is now DEPOT_OUT (one name for the depot assignment file), "
                  "please rename it.")
    return Path(value) if value else None


def pick_raw_file(folder=None):
    """The raw export in data/raw: the only .csv there, or the one the user picks from a numbered list.
    Stops with a clear message when there is none."""
    folder = Path(folder or ORDERS_DIR / "raw")
    preset = env_path("RAW_FILE")              # main.py consolidate --raw <file>, or the app: no prompt
    if preset:
        chosen = Path(preset) if Path(preset).is_absolute() else folder / preset
        if not chosen.is_file():
            raise SystemExit(f"Raw data file not found: {chosen}")
        print(f"Raw data file: {chosen.name}")
        return chosen
    files = raw_files(folder)
    if not files:
        raise SystemExit(f"No raw data file found. Put the raw export (.csv) in:\n    {folder}")
    if len(files) == 1:
        print(f"Raw data file: {files[0].name}")
        return files[0]
    print(f"Multiple data files found in {folder}, please choose which one to use:")
    for i, f in enumerate(files, 1):
        st = f.stat()
        print(f"  {i}. {f.name}  ({st.st_size / 1e6:,.1f} MB, modified "
              f"{datetime.fromtimestamp(st.st_mtime):%Y-%m-%d %H:%M})")
    while True:
        try:
            answer = input(f"Enter a number 1-{len(files)} (or q to quit): ").strip()
        except EOFError:
            raise SystemExit("No choice given. Leave one file in the raw folder, or run again and pick one.")
        if answer.lower() in ("q", "quit"):
            raise SystemExit("Stopped, no file chosen.")
        if answer.isdigit() and 1 <= int(answer) <= len(files):
            chosen = files[int(answer) - 1]
            print(f"Raw data file: {chosen.name}")
            return chosen
        print("Not a number on the list, try again.")


def raw_files(folder=None):
    """The raw exports in data/raw, newest first (for the app's file list)."""
    folder = Path(folder or ORDERS_DIR / "raw")
    if not folder.is_dir():
        return []
    return sorted((f for f in folder.glob("*") if f.is_file() and f.suffix.lower() in RAW_EXTS
                   and not f.name.startswith(("~$", ".~lock", "."))),
                  key=lambda f: f.stat().st_mtime, reverse=True)


def volume_orders_dir():
    """Folder for the reduced order files: V_ORDERS_DIR, else data/volume_reduction."""
    value = env_path("V_ORDERS_DIR")
    if value and not Path(value).exists() and not Path(value).parent.exists():
        print(f"Note: V_ORDERS_DIR in .env does not exist ({value}), so {ORDERS_DIR / 'volume_reduction'} is used. "
              "Update or remove V_ORDERS_DIR in .env.")
        value = ""
    return Path(value or ORDERS_DIR / "volume_reduction")


def reduction_method(path):
    """'Random orders, 20%' from a reduced order file name like 20Rand_11-30_14-05.csv ('' if not one)."""
    m = re.match(r"^(\d+)([A-Za-z]+)_", Path(path).name)
    if not m or m.group(2) not in MODE_NAMES:
        return ""
    return f"{MODE_NAMES[m.group(2)]}, {m.group(1)}%"


def git_commit():
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=PROJECT_DIR, capture_output=True,
                              text=True, timeout=10).stdout.strip()
    except Exception:
        return ""


def write_run_info(folder, script, items):
    """run_info.txt in folder: when, which script, the given (label, value) items and key settings."""
    from settings import SETTINGS, SETTINGS_PATH
    a = SETTINGS.get("assignment", {})
    lines = [f"Run:          {datetime.now():%Y-%m-%d %H:%M}",
             f"Script:       {script}",
             *[f"{label + ':':<13} {value}" for label, value in items],
             "",
             f"Settings:     {SETTINGS_PATH}",
             f"Assignment:   method {a.get('method')}, fill_order {a.get('fill_order', 'preferred_first')}, "
             f"growth {a.get('growth_soft_pct', 25)}% soft / {a.get('growth_hard_pct', 30)}% hard, "
             f"reach_ratio {a.get('reach_ratio')}",
             f"Active depots: {', '.join(SETTINGS.get('depots', {}).get('active', []))}",
             f"Code version: {git_commit() or 'unknown'}"]
    Path(folder).mkdir(parents=True, exist_ok=True)
    out = Path(folder) / "run_info.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out
