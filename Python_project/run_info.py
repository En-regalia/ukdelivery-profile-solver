"""Folder layout for order data, and the run_info.txt written into every dated run folder.

Order data (inputs) lives under Python_project/orders/:
    orders/raw/               the raw export (RAW_PATH)
    orders/consolidated/      consolidate_builders.py output (C_OUTPUT_PATH, ORDERS_PATH)
    orders/volume_reduction/  scenario_reduction.py reduced order files, e.g. 20Rand_11-30_14-05.csv
                              (V_ORDERS_DIR); the rows taken out go to its removed/ subfolder
Outputs go to a dated run folder, Run_<MM-DD_HH-MM>, holding run_info.txt and the step subfolders.
"""
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
ORDERS_DIR = PROJECT_DIR / "orders"
MODE_NAMES = {"Blanket": "Blanket", "Rand": "Random orders", "Furth": "Area, furthest first",
              "Near": "Area, nearest first"}


def env_path(key):
    return (os.getenv(key) or "").strip().strip('"').strip("'")


def volume_orders_dir():
    """Folder for the reduced order files: V_ORDERS_DIR, else orders/volume_reduction."""
    return Path(env_path("V_ORDERS_DIR") or ORDERS_DIR / "volume_reduction")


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
