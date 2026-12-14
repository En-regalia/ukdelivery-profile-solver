"""Results page tab "Spread and fill": before/after maps of one day side by side, with the headline measures,
vehicle fill against the target band, and how far drops are from their depot.

Reads the run's Plan/Spread/ folder (steps/spread_compare.py, written by the planning estimate). The maps are
drawn here from that data so any day, depot and view can be shown; the measures are spread_compare's own.
"""
import io
from pathlib import Path

import pandas as pd
import streamlit as st

from steps import spread_compare as sc
from ui import lib

BEFORE, AFTER = "#9aa5b1", "#1f5fa8"          # the Summary tab's before/after colours


@st.cache_data(show_spinner=False)
def load(folder, stamp):
    f = Path(folder)
    read = lambda n: pd.read_csv(f / f"{n}.csv", dtype={"Vehicle": str, "Week": str})  # noqa: E731
    days = read("days")
    days["Pick"] = days["Pick"].fillna("")
    return read("vehicles"), read("stops"), read("districts"), days, pd.read_csv(f / "depots.csv")


@st.cache_resource(show_spinner=False)
def outline():
    try:
        from common.maps_common import load_uk_outline
        return load_uk_outline()
    except Exception:                       # no MAP_IMAGE_PATH or no shapefile: dots only
        return None


@st.cache_data(show_spinner=False, max_entries=24)
def map_png(folder, stamp, week, day, depot, view):
    V, S, D, _, depots = load(folder, stamp)
    fig = sc.draw_pair(V, S, D, depots, week, day, depot=depot, view=view, outline=outline())
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    import matplotlib.pyplot as plt
    plt.close(fig)
    return buf.getvalue()


def fill_curve(V):
    """Every vehicle's fill, highest to lowest, before and after, over the target band."""
    import altair as alt
    rows = []
    for p in sc.PLANS:
        f = V.loc[V["Plan"] == p, "Fill"].sort_values(ascending=False).reset_index(drop=True)
        n = len(f)
        rows += [{"Plan": p, "Share of vehicles": (i + 0.5) / n, "Fill": min(x, 1.2)} for i, x in enumerate(f)]
    d = pd.DataFrame(rows)
    band = alt.Chart(pd.DataFrame([{"lo": sc.FILL_TARGET, "hi": sc.FILL_STRETCH}])).mark_rect(
        color="#2e8b57", opacity=0.15).encode(y="lo:Q", y2="hi:Q")
    label = alt.Chart(pd.DataFrame([{"y": sc.FILL_STRETCH, "t": f"Target {sc.FILL_TARGET:.0%}-{sc.FILL_STRETCH:.0%}"}])
                      ).mark_text(align="left", dx=4, dy=-6, color="#2e6b47", fontSize=11).encode(
        x=alt.value(0), y="y:Q", text="t:N")
    line = alt.Chart(d).mark_line(strokeWidth=2).encode(
        x=alt.X("Share of vehicles:Q", axis=alt.Axis(format="%", title="Vehicles, fullest first")),
        y=alt.Y("Fill:Q", axis=alt.Axis(format="%", title="Vehicle fill"), scale=alt.Scale(domain=[0, 1.2])),
        color=alt.Color("Plan:N", sort=sc.PLANS, title=None, legend=alt.Legend(orient="top"),
                        scale=alt.Scale(domain=sc.PLANS, range=[BEFORE, AFTER])),
        tooltip=[alt.Tooltip("Plan:N"), alt.Tooltip("Share of vehicles:Q", format=".0%"),
                 alt.Tooltip("Fill:Q", format=".0%")])
    st.altair_chart(band + label + line, width="stretch")


def change_style(t):
    """Measure table with Before / After / Change, Change in green where it moved the right way."""
    good = {k: lower for k, _, _, lower in sc.MEASURES}

    def colour(r):
        lower = good.get(r["_key"])
        if lower is None or pd.isna(r["_b"]) or pd.isna(r["_a"]) or r["_a"] == r["_b"]:
            return ""
        better = (r["_a"] < r["_b"]) == lower
        return "color:#2e7d32;font-weight:600" if better else "color:#b23b3b"
    shown = t[["Measure", "Before", "After", "Change"]].copy()
    styles = [colour(r) for r in t.to_dict("records")]
    return shown.style.apply(lambda col: styles if col.name == "Change" else [""] * len(col), axis=0)


def show(plan_dir):
    folder = Path(plan_dir) / "Spread"
    if not (folder / "vehicles.csv").is_file():
        st.info("This run has no spread and fill data yet. Use \"Rebuild this run's customer report\" above to "
                "add it (the planning estimate writes it, [planning] spread_compare = true).")
        return
    stamp = lib.mtime(folder / "vehicles.csv")
    V, S, D, days, depots = load(str(folder), stamp)
    st.markdown("The same day before and after: on the left the routes that ran, on the right the new plan. "
                "The new plan groups each area's drops onto fewer, fuller vehicles that each cover a smaller "
                "patch.")

    picks = days[days["Pick"] != ""]
    choices = [f"{r.Pick} day" for r in picks.itertuples()] + ["Any day"]
    c1, c2, c3, c4 = st.columns([4, 2, 2, 2])
    pick = c1.segmented_control("Day", choices, default=choices[0], key="sp_pick",
                                help="Quiet, typical and peak = the sample days at the 10th, 50th and 90th "
                                     "percentile of kg delivered, so the example is not hand-picked.") or choices[0]
    if pick == "Any day":
        weeks = sorted(days["Week"].unique())
        week = c2.selectbox("Week", weeks, key="sp_week")
        day = c3.selectbox("Weekday", sc.DAYS, key="sp_day")
    else:
        r = picks.iloc[choices.index(pick)]
        week, day = r["Week"], r["Day"]
        c2.text_input("Week", week, disabled=True, key=f"sp_wk_{pick}")
        c3.text_input("Weekday", day, disabled=True, key=f"sp_dy_{pick}")
    depot_list = ["All depots"] + [d for d in depots["Depot"] if d in set(V["Depot"])]
    depot = c4.selectbox("Depot", depot_list, key="sp_depot",
                         help="One depot shows only that depot's own vehicles, before and after.")
    view = st.segmented_control("Map view", ["Footprints", "Routes", "Vehicles per district"],
                                default="Footprints", key="sp_view",
                                help="Footprints: the area each vehicle's drops cover. Routes: each vehicle's "
                                     "loop. Vehicles per district: how many vehicles enter each postcode "
                                     "district that day.") or "Footprints"
    dep = None if depot == "All depots" else depot

    with st.spinner("Drawing maps"):
        png = map_png(str(folder), stamp, week, day, dep, view)
    st.image(png, width="stretch")
    name = f"Spread_{week}_{day[:3]}_{(dep or 'All').replace(' ', '_')}_{view.replace(' ', '_')}.png"
    st.download_button("Download these maps (.png)", png, file_name=name, mime="image/png", key="sp_png")

    sel = lambda t: t[(t["Week"] == week) & (t["Day"] == day) & ((t["Depot"] == dep) if dep else True)]  # noqa: E731
    v_day, d_day = sel(V), sel(D)
    drow = days[(days["Week"] == week) & (days["Day"] == day)]
    left, right = st.columns([2, 3])
    with left:
        st.markdown(f"**Headline measures, {day} week {week}**")
        t = sc.measure_table(v_day, d_day)
        st.dataframe(change_style(t), hide_index=True, width="stretch", height=35 * (len(t) + 1) + 3)
        if not dep and len(drow):
            r = drow.iloc[0]
            st.caption(f"Pallet network that day: {r['Pallet network KG before']:,.0f} kg before, "
                       f"{r['Pallet network KG after']:,.0f} kg after. The new plan moves areas to new days, so "
                       "the kg on one weekday differs before and after; over a week both carry the same orders.")
    with right:
        scope = st.segmented_control("Charts for", ["This day", "Whole sample"], default="This day",
                                     key="sp_scope") or "This day"
        v_s, d_s = (v_day, d_day) if scope == "This day" else ((V[V["Depot"] == dep], D[D["Depot"] == dep])
                                                               if dep else (V, D))
        st.markdown("**Vehicle fill, every vehicle fullest first** (fill = the higher of kg and pallet fill)")
        fill_curve(v_s)
        st.markdown("**Drops by distance from their depot** (% of drops, straight-line km)")
        lib.grouped_bars(sc.distance_bands(d_s).round(1), height=230, colours=[BEFORE, AFTER], y_title="% of drops")

    st.subheader("Quiet, typical and peak day, and the whole sample")
    st.caption("The same measures on each picked day, and averaged over every sample day, so the comparison "
               "does not rest on one day.")
    base = (V[V["Depot"] == dep], D[D["Depot"] == dep]) if dep else (V, D)
    cols = {}
    for r in picks.itertuples():
        f = lambda t: t[(t["Week"] == r.Week) & (t["Day"] == r.Day)]  # noqa: E731
        cols[f"{r.Pick} ({r.Day[:3]} {r.Week})"] = sc.measure_table(f(base[0]), f(base[1]))
    cols["Whole sample, per day"] = sc.measure_table(*base, per_day=False)
    wide = pd.DataFrame({"Measure": next(iter(cols.values()))["Measure"].str.replace(" per day", "")})
    for k, t in cols.items():
        wide[k] = (t["Before"] + " → " + t["After"]).where(t["Before"] != "", "")
    st.dataframe(wide, hide_index=True, width="stretch", height=35 * (len(wide) + 1) + 3)
    book = lib.newest(folder, "Spread_and_fill_*.xlsx")
    if book:
        st.download_button("Spread and fill workbook (.xlsx)", book.read_bytes(), file_name=book.name,
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="sp_xlsx")
    with st.expander("How these are measured"):
        st.markdown(
            "- **Before** = the real routes that ran that day (route IDs in the orders file; Cancelled and pallet "
            "network orders left out). **After** = the new plan's vehicles on the same week and weekday.\n"
            "- **Fill** = per vehicle, the higher of its kg fill and pallet fill against its own vehicle type, as "
            "in the customer report. A real route counts as the smallest vehicle its load fits.\n"
            "- **Km between drops** = stop-to-stop km divided by (drops - 1), depot legs left out.\n"
            "- **Area covered per vehicle** = the area of the shape drawn round the vehicle's delivery points.\n"
            "- **Vehicles per postcode district** = on average, how many different vehicles enter a district that "
            "day; 1.0 means one vehicle covers each district.\n"
            "- All distances are straight lines between delivery postcodes, as on the day maps.")
