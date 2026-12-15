"""Helpers for the app (app.py): folders from .env, run folders, jobs started from the app, workbook reading.

Nothing here changes how the steps work. Jobs run as `python main.py <job> ...` in their own process,
exactly as from the terminal, so the app and the command line always give the same outputs.
"""
import io
import os
import re
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]           # project root (main.py, settings.toml, .env)
LOG_DIR = ROOT / "logs"                              # one log file per job started from the app
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
# Same colours, in the same order, as the planned routes on the day maps (planning_estimate.DAY_MAP_COLOURS)
DAY_MAP_COLOURS = ["#1f5fa8", "#e07b00", "#2a9d3c", "#c0392b", "#8e5a9b", "#8c564b",
                   "#d6458f", "#17a2b8", "#b8860b", "#2c3e50"]
PLAN_FILE = "Example_weeks_*.xlsx"
REPORT_FILE = "Customer_report_*.xlsx"


# ---- .env and folders ---------------------------------------------------------------------
def env():
    """Values from .env in the project root (read fresh each time, so edits show without a restart)."""
    values = dotenv_values(ROOT / ".env") if (ROOT / ".env").exists() else {}
    merged = {**values, **{k: v for k, v in os.environ.items() if k not in values}}
    return {k: (v or "").strip().strip('"').strip("'") for k, v in merged.items()}


def env_dir(key):
    value = env().get(key, "")
    return Path(value) if value else None


def data_dir(name):
    return ROOT / "data" / name


PATH_KEYS = ["CONSOLIDATED_PATH", "DEPOT_PATH", "DEPOT_INFO_PATH", "DEPOT_OUT", "MATRIX_OUT",
             "MATRIX_CURRENT", "RUN_OUTPUT_DIR", "R_OUTPUT_DIR", "A_OUTPUT_DIR", "S_OUTPUT_DIR", "P_OUTPUT_DIR",
             "V_ORDERS_DIR", "ONSUD_DIR", "MAP_IMAGE_PATH", "KEYWORD_PATH", "SETTINGS_PATH", "PALLET_MATRIX_PATH"]
# Folders that are made when a job first writes to them: missing is fine if the parent folder exists
MADE_BY_RUNS = {"RUN_OUTPUT_DIR", "R_OUTPUT_DIR", "A_OUTPUT_DIR", "S_OUTPUT_DIR", "P_OUTPUT_DIR", "DEPOT_OUT",
                "DEPOT_ASSIGNED", "MATRIX_OUT", "V_ORDERS_DIR"}


def stale_paths():
    """(.env key, path) for every path in .env that does not exist on this computer (for example one
    still pointing at the old Python_project folder)."""
    e, out = env(), []
    for k in PATH_KEYS:
        v = e.get(k, "")
        if not v or Path(v).exists():
            continue
        if k in MADE_BY_RUNS and Path(v).parent.exists():
            continue
        out.append((k, v))
    return out


def env_folder(key, default):
    """A folder from .env, or default when it is not set or does not exist (old Python_project paths)."""
    p = env_dir(key)
    return p if p and p.exists() else default


def volume_files():
    """Reduced order files (V_ORDERS_DIR, else data/volume_reduction), newest first; removed/ left out."""
    folder = env_folder("V_ORDERS_DIR", data_dir("volume_reduction"))
    if not folder.is_dir():
        return folder, []
    files = [f for f in folder.glob("*.csv") if f.is_file() and not f.name.startswith(("~$", "."))]
    return folder, sorted(files, key=lambda f: f.stat().st_mtime, reverse=True)


def raw_files():
    folder = data_dir("raw")
    if not folder.is_dir():
        return folder, []
    files = [f for f in folder.glob("*.csv") if f.is_file() and not f.name.startswith(("~$", ".~lock", "."))]
    return folder, sorted(files, key=lambda f: f.stat().st_mtime, reverse=True)


def file_label(f):
    st_ = f.stat()
    return f"{f.name}  ({st_.st_size / 1e6:,.1f} MB, {datetime.fromtimestamp(st_.st_mtime):%d %b %H:%M})"


def settings_path():
    return Path(env().get("SETTINGS_PATH") or ROOT / "settings.toml")


def settings():
    """settings.toml read fresh: (dict, error message or "")."""
    try:
        import tomllib
    except ModuleNotFoundError:
        import tomli as tomllib
    path = settings_path()
    try:
        with open(path, "rb") as f:
            return tomllib.load(f), ""
    except FileNotFoundError:
        return {}, f"Settings file not found: {path}. Copy settings_defaultExample.toml to settings.toml."
    except Exception as e:
        return {}, f"Settings file {path} could not be read: {e}"


# ---- Run folders --------------------------------------------------------------------------
RUN_TYPES = {"full_run.py": "Full run", "reduced_run.py": "Reduced run",
             "scenario_reduction.py": "Scenario reduction", "order_merging.py": "Order merging"}


def read_run_info(folder):
    """run_info.txt as {label: value}, or {}."""
    f = Path(folder) / "run_info.txt"
    if not f.is_file():
        return {}
    out = {}
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def newest(folder, pattern):
    files = [f for f in Path(folder).rglob(pattern) if not f.name.startswith("~$")]
    return max(files, key=lambda f: f.stat().st_mtime) if files else None


@st.cache_data(ttl=10, show_spinner=False)
def find_runs():
    """Run_<MM-DD_HH-MM> folders under RUN_OUTPUT_DIR, R_OUTPUT_DIR and P_OUTPUT_DIR, newest first."""
    seen, rows = set(), []
    for key in ("RUN_OUTPUT_DIR", "R_OUTPUT_DIR", "P_OUTPUT_DIR"):
        base = env_dir(key)
        if not base or not base.is_dir():
            continue
        for d in base.iterdir():
            if not d.is_dir() or not d.name.startswith("Run_") or d.resolve() in seen:
                continue
            seen.add(d.resolve())
            info = read_run_info(d)
            plan = newest(d, PLAN_FILE)
            kind = RUN_TYPES.get(info.get("Script", ""), "Planning estimate" if key == "P_OUTPUT_DIR" else "Other")
            method = info.get("Method", "")
            rows.append({
                "Run": d.name, "Type": kind,
                "When": info.get("Run") or f"{datetime.fromtimestamp(d.stat().st_mtime):%Y-%m-%d %H:%M}",
                "Data": method or Path(info.get("Source data") or info.get("Orders data") or "").name,
                "Results": "Yes" if plan else "",
                "Folder": str(d), "Plan workbook": str(plan) if plan else "",
            })
    rows.sort(key=lambda r: Path(r["Folder"]).stat().st_mtime, reverse=True)
    return pd.DataFrame(rows, columns=["Run", "Type", "When", "Data", "Results", "Folder", "Plan workbook"])


def run_label(row):
    extra = f", {row['Data']}" if row["Data"] else ""
    return f"{row['Run']}  ({row['Type']}{extra})"


def pick_run(label, runs, key, default_folder=None):
    """Selectbox of runs; remembers the choice across pages in st.session_state['run_folder']."""
    if runs.empty:
        return None
    folders = runs["Folder"].tolist()
    want = default_folder or st.session_state.get("run_folder")
    index = folders.index(want) if want in folders else 0
    folder = st.selectbox(label, folders, index=index, key=key,
                          format_func=lambda f: run_label(runs[runs["Folder"] == f].iloc[0]))
    return runs[runs["Folder"] == folder].iloc[0]


def open_folder(path):
    """Open a folder in Windows Explorer (or the file manager elsewhere). The app runs on this computer."""
    path = str(path)
    try:
        if os.name == "nt":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True
    except Exception as e:
        st.warning(f"Could not open {path}: {e}")
        return False


def zip_folder(folder):
    """The whole run folder as a zip (bytes), for the Export button."""
    folder = Path(folder)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in folder.rglob("*"):
            if f.is_file() and not f.name.startswith("~$"):
                z.write(f, f.relative_to(folder.parent))
    return buf.getvalue()


def export_button(folder, key):
    """Export: the whole run folder (every workbook, map and run_info.txt, as written today) as a zip."""
    folder = Path(folder)
    zkey = f"{key}_{folder}"
    if st.session_state.get(zkey) is None:
        if st.button("Export run folder (.zip)", key=key, use_container_width=True,
                     help="Every workbook, map and run_info.txt in this run, as the steps write them."):
            with st.spinner("Zipping..."):
                st.session_state[zkey] = zip_folder(folder)
            st.rerun()
    else:
        st.download_button("Download zip", data=st.session_state[zkey], file_name=f"{folder.name}.zip",
                           mime="application/zip", key=f"{key}_dl", use_container_width=True, type="primary")


# ---- Jobs ---------------------------------------------------------------------------------
@st.cache_resource
def _jobs():
    """Jobs started from this app, shared by every browser tab: {"current": {...}} while one is known."""
    return {}


def current_job():
    job = _jobs().get("current")
    if job:
        job["code"] = job["proc"].poll()
    return job


def job_running():
    job = current_job()
    return bool(job) and job["code"] is None


def start_job(args, title):
    """Start `python main.py <args>` in its own process, output to logs/<job>_<stamp>.log."""
    if job_running():
        raise RuntimeError("A job is already running.")
    LOG_DIR.mkdir(exist_ok=True)
    log = LOG_DIR / f"{args[0]}_{datetime.now():%m-%d_%H-%M-%S}.log"
    env_vars = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "MPLBACKEND": "Agg"}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    out = open(log, "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-u", str(ROOT / "main.py"), *args], cwd=ROOT, stdout=out,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env_vars,
                            creationflags=flags)
    _jobs()["current"] = {"proc": proc, "log": log, "title": title, "args": args,
                          "started": datetime.now(), "code": None, "file": out}
    find_runs.clear()
    return _jobs()["current"]


def stop_job():
    job = current_job()
    if job and job["code"] is None:
        job["proc"].terminate()


def read_log(path, last=400):
    """Last lines of a log. Progress bars rewrite their line with \\r: only the latest state is kept."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    lines = [ln.split("\r")[-1] for ln in text.split("\n")]
    return "\n".join(lines[-last:])


def output_folder_from_log(text):
    """The run folder a job reported ("Outputs in: ..." / "Saving this run to: ..."), if any."""
    for pattern in (r"Outputs in:\s*(.+)", r"Saving this run to:\s*(.+)", r"Outputs:\s+(.+)"):
        m = re.findall(pattern, text)
        if m:
            return m[-1].strip()
    return None


@st.fragment(run_every=2)
def live_log():
    job = current_job()
    if not job:
        st.caption("No job started yet in this session of the app.")
        return
    text = read_log(job["log"])
    code = job["code"]
    started = f"{job['title']}, started {job['started']:%H:%M:%S}"
    if code is None:
        st.info(f"Running: {started}")
    elif code == 0:
        st.success(f"Finished: {started}")
    else:
        st.error(f"Stopped with an error: {started}. The reason is at the end of the log.")
    st.code(text or "(starting...)", language=None, height=460)
    st.caption(f"Full log: {job['log']}")
    folder = output_folder_from_log(text)
    if code == 0 and folder and Path(folder).is_dir():
        c1, c2 = st.columns([1, 1])
        if c1.button("Show results", key="show_results"):
            st.session_state["run_folder"] = str(Path(folder))
            find_runs.clear()
            scen = {"scenario": "Volume reduction", "merging": "Order merging"}.get(job["args"][0])
            if scen:
                st.session_state["scen_tab_next"] = scen     # the Scenarios page opens this tab
            st.switch_page("ui/scenarios_page.py" if scen else "ui/results_page.py")
        if c2.button("Open output folder", key="open_out"):
            open_folder(folder)
    if code is not None and st.session_state.get("_was_running"):
        st.session_state["_was_running"] = False
        st.rerun()                     # full page refresh: buttons enabled again
    st.session_state["_was_running"] = code is None


# ---- Workbooks ----------------------------------------------------------------------------
def fmt_value(v, number_format):
    """A cell value formatted as Excel shows it (the formats customer_report.py uses)."""
    if v is None or v == "":
        return ""
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return str(v)
    f = number_format or "General"
    if "pts" in f:
        return f"{v:+.1f} pts"
    if f.endswith("%"):
        return f"{v:.1%}" if ".0" in f else f"{v:.0%}"
    if "£" in f or '"' in f:
        cur = re.search(r'"([^"]*)"', f)
        sym = cur.group(1) if cur else ""
        dec = len(f.split(".", 1)[1].rstrip("_);-")) if "." in f else 0    # decimals the format shows
        return f"{sym}{v:,.{dec}f}" if v >= 0 else f"-{sym}{-v:,.{dec}f}"
    if f.startswith("+"):
        return f"{v:+,.1f}"
    if f == "#,##0.00":
        return f"{v:,.2f}"
    if f == "#,##0.0":
        return f"{v:,.1f}"
    if f == "#,##0" or isinstance(v, int):
        return f"{v:,.0f}"
    return f"{v:,.2f}" if abs(v) < 100 else f"{v:,.0f}"


@st.cache_data(show_spinner=False)
def read_report(path, mtime):
    """The report workbook as blocks per sheet, in order: ("title", text, size), ("text", text, italic),
    ("table", heading, formatted DataFrame, raw DataFrame). Reads the layout customer_report.Sheet writes:
    titles in dark blue, tables with a dark blue header row, notes in column A."""
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=True)
    sheets = {}
    for ws in wb.worksheets:
        blocks, pending_heading = [], None
        rows = list(ws.iter_rows())
        r = 0
        while r < len(rows):
            row = rows[r]
            cells = [c for c in row if c.value not in (None, "")]
            if not cells:
                r += 1
                continue
            first = row[0]
            fill = (first.fill.fgColor.rgb or "") if first.fill and first.fill.fill_type == "solid" else ""
            if str(fill).upper().endswith("1F4E79"):                       # table header row
                width = max(c.column for c in cells)
                header = [str(row[j].value) if row[j].value is not None else "" for j in range(width)]
                raw, shown = [], []
                r += 1
                while r < len(rows) and any(c.value not in (None, "") for c in rows[r][:width]):
                    raw.append([rows[r][j].value for j in range(width)])
                    shown.append([fmt_value(rows[r][j].value, rows[r][j].number_format) for j in range(width)])
                    r += 1
                blocks.append(("table", pending_heading, pd.DataFrame(shown, columns=header),
                               pd.DataFrame(raw, columns=header)))
                pending_heading = None
                continue
            font = first.font
            colour = str(font.color.rgb) if font and font.color is not None and font.color.rgb else ""
            text = str(first.value) if first.value is not None else " ".join(str(c.value) for c in cells)
            if font and font.bold and colour.upper().endswith("1F4E79"):
                blocks.append(("title", text, font.sz or 11))
            elif font and font.bold and len(cells) == 1:
                pending_heading = text                                   # heading of the next table
            else:
                blocks.append(("text", text, bool(font and font.i)))
            r += 1
        sheets[ws.title] = blocks
    return sheets


@st.cache_data(show_spinner=False)
def read_sheets(path, mtime, sheets=None):
    return pd.read_excel(path, sheet_name=sheets)


def mtime(path):
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return 0


def show_blocks(blocks, skip_titles=False):
    """Draw report blocks with Streamlit, plainly (for showing to the customer)."""
    for b in blocks:
        if b[0] == "title":
            if not skip_titles:
                (st.subheader if b[2] >= 14 else st.markdown)(b[1] if b[2] >= 14 else f"**{b[1]}**")
        elif b[0] == "text":
            if b[2]:
                st.caption(b[1])
            else:
                st.markdown(b[1])
        else:
            if b[1]:
                st.markdown(f"**{b[1]}**")
            st.dataframe(b[2], hide_index=True, use_container_width=True)


def grouped_bars(wide, height=280, colours=None, y_title=""):
    """Grouped bar chart that keeps the row order of `wide` (index = categories, e.g. Monday to Friday;
    columns = series, e.g. Before / After). st.bar_chart sorts categories alphabetically, so not used."""
    import altair as alt
    cat = wide.index.name or "Category"
    series = list(wide.columns)
    long = wide.reset_index(names=cat).melt(id_vars=cat, var_name="Series", value_name="Value")
    colour = alt.Color("Series:N", sort=series, title=None, legend=alt.Legend(orient="top"),
                       scale=alt.Scale(domain=series, range=colours) if colours else alt.Undefined)
    chart = alt.Chart(long).mark_bar().encode(
        x=alt.X(f"{cat}:N", sort=list(wide.index), title=None, axis=alt.Axis(labelAngle=0)),
        xOffset=alt.XOffset("Series:N", sort=series),
        y=alt.Y("Value:Q", title=y_title),
        color=colour,
        tooltip=[alt.Tooltip(f"{cat}:N"), alt.Tooltip("Series:N"), alt.Tooltip("Value:Q", format=",.1f")],
    ).properties(height=height)
    st.altair_chart(chart, use_container_width=True)


# ---- Day maps -----------------------------------------------------------------------------
DAY_MAP_NAME = re.compile(r"^(?P<week>\d{4}-W\d{2})_(?P<n>\d)-(?P<dd>\w{3})_.*\.png$")


def day_maps(plan_dir):
    """depot -> list of (week, day, png), from Plan/Day maps/<depot>/<week>_<n>-<Day>_<depot>.png."""
    out = {}
    root = Path(plan_dir) / "Day maps"
    if not root.is_dir():
        return out
    for depot_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        items = []
        for f in sorted(depot_dir.glob("*.png")):
            m = DAY_MAP_NAME.match(f.name)
            if m:
                items.append((m["week"], DAYS[int(m["n"]) - 1], f))
        if items:
            out[depot_dir.name.replace("_", " ")] = items
    return out


def coverage_map(run_folder):
    """The run's depot coverage map: in the run folder (Assignment/), else the newest one in the
    DEPOT_OUT folder saved before the run finished. Returns (png, note)."""
    run_folder = Path(run_folder)
    png = newest(run_folder, "Depot_coverage_map_*.png")
    if png:
        return png, ""
    out = env_dir("DEPOT_OUT")
    if out and out.parent.is_dir():
        end = max((f.stat().st_mtime for f in run_folder.rglob("*") if f.is_file()), default=0)
        maps = [f for f in out.parent.glob("Depot_coverage_map_*.png") if f.stat().st_mtime <= end + 60]
        if maps:
            f = max(maps, key=lambda f: f.stat().st_mtime)
            return f, (f"This run did not make its own depot assignment (it reuses the depot file), so this is "
                       f"the newest coverage map saved before it: {f.name}")
    return None, ""


def assignment_workbook(run_folder, png=None):
    """The Depot_assignment workbook that goes with the coverage map (same stamp), if there is one."""
    if png:
        stamp = Path(png).stem.replace("Depot_coverage_map_", "")
        f = Path(png).with_name(f"Depot_assignment_{stamp}.xlsx")
        if f.is_file():
            return f
    return newest(run_folder, "Depot_assignment_*.xlsx")
