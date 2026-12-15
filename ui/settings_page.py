"""Settings page: view and edit settings.toml (checked before saving), and see the folders from .env."""
import hashlib
from datetime import datetime
from pathlib import Path

import streamlit as st

from ui import lib

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

st.title("Settings")
path = lib.settings_path()
cfg, err = lib.settings()
if err:
    st.error(err)

tab_edit, tab_view, tab_env = st.tabs(["Edit settings.toml", "Current values", "Folders (.env)"])

with tab_edit:
    st.caption(f"{path}. Changes apply to the next run. A copy of the old file is kept as "
               "settings_backup_<date>.toml before each save.")
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    # Keyed on the file's text, so a change made outside the app (Notepad) shows here at once and an
    # older copy left in the box can never be saved back over it.
    new = st.text_area("settings.toml", text, height=600, label_visibility="collapsed",
                       key=f"settings_text_{hashlib.md5(text.encode()).hexdigest()}")
    c1, c2 = st.columns([1, 5])
    if c1.button("Save", type="primary", disabled=new == text):
        try:
            tomllib.loads(new)
        except Exception as e:
            st.error(f"Not saved: the file would not read ({e}). Check quotes around text and commas in lists "
                     "near that line.")
        else:
            if path.is_file() and path.read_text(encoding="utf-8") != text:
                st.error("Not saved: settings.toml changed outside the app since this page loaded. "
                         "Refresh the page to see the new file, then make your change again.")
                st.stop()
            backup = path.with_name(f"settings_backup_{datetime.now():%m-%d_%H-%M-%S}.toml")
            if path.is_file():
                backup.write_text(text, encoding="utf-8")
            path.write_text(new, encoding="utf-8")
            st.success(f"Saved. Old version kept as {backup.name}.")

with tab_view:
    if cfg:
        a = cfg.get("assignment", {})
        d = cfg.get("depots", {})
        c1, c2, c3 = st.columns(3)
        c1.metric("Assignment method", a.get("method", ""))
        c2.metric("Fill order", a.get("fill_order", "preferred_first"))
        c3.metric("Growth soft / hard", f"{a.get('growth_soft_pct', 25)}% / {a.get('growth_hard_pct', 30)}%")
        st.markdown(f"**Active depots:** {', '.join(d.get('active', [])) or 'all'}  \n"
                    f"**Closing:** {', '.join(d.get('closing', [])) or 'none'}  \n"
                    f"**Closing in stages:** "
                    + (", then ".join(f"stage {n}: {', '.join(s)}" for n, s in
                                      enumerate([s for s in d.get('closing_stages', []) if s], 1)) or "no"))
        an = cfg.get("anneal", {})
        nkm = an.get("neighbour_km", 5.0)
        c1, c2, c3 = st.columns(3)
        c1.metric("Neighbour day-sharing (anneal)", f"{nkm:g} km" if nkm else "Off")
        c2.metric("Neighbours counted", f"{cfg.get('patterns', {}).get('neighbours', 4)} nearest, "
                  f"within {an.get('neighbour_max_km', 15.0):g} km" if an.get("neighbour_max_km", 15.0)
                  else f"{cfg.get('patterns', {}).get('neighbours', 4)} nearest")
        c3.metric("Line up days within a group", "On" if nkm and an.get("neighbour_align", True) else "Off")
        st.caption("Neighbour day-sharing: [anneal] neighbour_km nudges neighbouring districts onto shared "
                   "delivery days, so fewer districts are served alone on a day. 0 turns it off; a lower "
                   "number weakens it. Edit it on the first tab.")
        for section in [k for k, v in cfg.items() if isinstance(v, dict)]:
            with st.expander(f"[{section}]"):
                st.json(cfg[section], expanded=False)

with tab_env:
    st.caption("Paths on this computer, from .env in the project folder. Edit .env in Notepad to change them.")
    e = lib.env()
    keys = ["CONSOLIDATED_PATH", "DEPOT_PATH", "DEPOT_INFO_PATH", "DEPOT_OUT", "MATRIX_OUT",
            "MATRIX_CURRENT", "RUN_OUTPUT_DIR", "R_OUTPUT_DIR", "A_OUTPUT_DIR", "S_OUTPUT_DIR", "P_OUTPUT_DIR",
            "V_ORDERS_DIR", "ONSUD_DIR", "MAP_IMAGE_PATH", "SETTINGS_PATH", "PALLET_MATRIX_PATH"]
    rows = []
    for k in keys:
        v = e.get(k, "")
        rows.append({"Setting": k, "Path": v, "Found": "" if not v else ("Yes" if Path(v).exists() else "No"),
                     "Characters": len(v) if v else None})
    st.dataframe(rows, hide_index=True, use_container_width=True)
