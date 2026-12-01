"""The planning app: run jobs and look at their results in the browser, on this computer.

Start it from the project root (the folder this file is in):
    streamlit run app.py
or double-click Start_app.bat. It opens in your browser at http://localhost:8501. Nothing is sent
anywhere: the page is served by this computer only. Close the black window to stop it.

Pages are in ui/. Jobs run through main.py, so the app and the terminal give the same outputs.
"""
import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

st.set_page_config(page_title="Delivery planning", page_icon=":truck:", layout="wide")

pages = [
    st.Page("ui/run_page.py", title="Run", icon=":material/play_arrow:", default=True),
    st.Page("ui/runs_page.py", title="Runs", icon=":material/folder_open:"),
    st.Page("ui/results_page.py", title="Results", icon=":material/insights:"),
    st.Page("ui/compare_page.py", title="Compare", icon=":material/compare_arrows:"),
    st.Page("ui/settings_page.py", title="Settings", icon=":material/tune:"),
]
st.navigation(pages).run()
