"""Scenarios page: the what-if runs on a finished run's plan, one tab each.

  Volume reduction  less customer volume (ui/volume_view.py, steps/scenario_reduction.py)
  Order merging     one customer's orders on the same delivery day merged (ui/merging_view.py,
                    steps/order_merging.py)
"""
import streamlit as st

from ui import merging_view, volume_view

st.title("Scenarios")
VIEWS = {"Volume reduction": volume_view.show, "Order merging": merging_view.show}
# A selector rather than st.tabs, so "Show results" after a job can open the right one (lib.live_log)
if st.session_state.get("scen_tab_next") in VIEWS:
    st.session_state["scen_tab"] = st.session_state.pop("scen_tab_next")
if st.session_state.get("scen_tab") not in VIEWS:
    st.session_state["scen_tab"] = "Volume reduction"
view = st.segmented_control("Scenario", list(VIEWS), key="scen_tab", label_visibility="collapsed")
VIEWS[view or "Volume reduction"]()
