"""Simulated annealing for the regional day-pattern method.

Runs one depot, or every depot when DEPOT_NAME is None. Remote letters (far from
the depot's main body with few weighted districts) are removed as external.
Weighted letters are grouped geographically, then one day pattern is searched
per group. Cost = day radius + peak term + service term (days per week) +
neighbour term (kg delivered on a day when none of the district's neighbours
is served) + penalties. After the anneal, districts on fewer days than their
group's pattern may swap to the pattern days their neighbours use
(neighbour_align), so neighbours in one area line up. neighbour_km = 0 turns
both off. The peak limit is the Letters method's peak, calculated at run time
from the same active districts.
"""
import itertools
import math
import os
from datetime import datetime   
from pathlib import Path
from dotenv import load_dotenv

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans

import sys, pathlib  # noqa: E401
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))   # project root: common/, steps/, settings.py
from common.matrix_common import (AREA, DAYS, DEPOT, EAST, NORTH,
                           PATTERNS, build_adjacency, district_new_loads, load_matrix, map_days,
                           select_matrix_path, zone_loads,closed_tour_km)
from common.maps_common import add_maps_sheet, load_uk_outline, plot_depot_maps


# ---- Settings -------------------------------------------------------------
# Values come from settings.toml [anneal] and [depots]; see the notes there.
from settings import SETTINGS, CLOSING_DEPOTS, is_active
A = SETTINGS["anneal"]
DEPOT_NAME = A["depot"].strip() or None    # a depot name, or None = every active depot
load_dotenv()
OUTPUT_DIR = Path(os.environ["A_OUTPUT_DIR"])
RUN_STAMP = datetime.now().strftime("%m-%d_%H-%M")   # set when the script starts
# RUN_SUBFOLDER=0 (set by reduced_run.py): save straight into the output folder, no Run_<stamp>
# subfolder, to keep Windows paths short. The stamp stays in every file name.
RUN_SUBFOLDER = os.getenv("RUN_SUBFOLDER", "1").strip() != "0"

# Remote letters: weighted centre further than REMOTE_KM from the depot's main
# body, and fewer than MIN_DISTRICTS weighted districts, are treated as external
REMOTE_KM = A["remote_km"]
MIN_DISTRICTS = A["min_districts"]

GROUP_SIZE = A["group_size"]
PEAK_TOLERANCE = A["peak_tolerance"]
PEAK_PENALTY = A["peak_penalty"]
PEAK_COST_KM = A["peak_cost_km"]

SPREAD_TOLERANCE = A["spread_tolerance"]
SPREAD_PENALTY = A["spread_penalty"]

SPACING_DAYS_KM = A["spacing_days_km"]
SPACING_IDEAL_GAP = A["spacing_ideal_gap"]

DAY_LOSS_KM = A["day_loss_km"]

# Neighbour day-sharing: km per 100% of kg delivered on a district-day when none of the
# district's neighbours ([patterns] neighbours nearest, within NEIGHBOUR_MAX_KM) is served
# that day. 0 = off (the anneal then behaves exactly as before this setting existed).
NEIGHBOUR_KM = float(A.get("neighbour_km", 5.0))
NEIGHBOUR_MAX_KM = float(A.get("neighbour_max_km", 15.0)) or None   # 0 = no distance limit
# After the anneal: a district served on fewer days than its group's pattern may take a different
# subset of the pattern's days, so it lines up with its neighbours (NG16/NG17/NG18 in one group).
NEIGHBOUR_ALIGN = bool(A.get("neighbour_align", True))
MAX_DAY_COUNT = max(len(p) for p in PATTERNS)   # from [patterns] max_days

ISOLATION_KM = A["isolation_km"] or None   # 0 in settings = use PERCENTILE
PERCENTILE = A["percentile"]

MAX_COPY_KM = A["max_copy_km"]

ITERATIONS = A["iterations"]
RESTARTS = A["restarts"]
T_START = A["t_start"]
T_END = A["t_end"]
SEED = A["seed"]
AUTO_OPEN = A["auto_open"]     # full_run.py sets this to False

MAKE_MAPS = A["make_maps"]

SMALL_DEPOT_ZONES = A["SMALL_DEPOT_ZONES"]  # skip steps 1 and 2 for depots with this many or fewer letter zones

# ---- Route length cap -----------------------------------------------------
# Baseline = 95th percentile of planned route lengths per depot (route_baseline.py)
ROUTE_BASELINE_KM = dict(A["route_baseline_km"])
ROUTE_TOLERANCE = A["route_tolerance"]
KG_TOLERANCE = A["kg_tolerance"]
TOUR_STARTS = A["tour_starts"]

from sklearn.neighbors import NearestNeighbors

# ---- Local helpers -----------------------------------------------------------
def service_score(pattern):
    score = len(pattern) * 10
    if set(pattern) == {"Monday", "Friday"}:
        score -= 3      # allowed, but the weekend gap ranks lower
    return score

def spacing_penalty(pattern):
    """Average distance of the gaps between a pattern's days from the ideal gap.
    Mon/Wed/Fri = 0, Mon/Thu = 1, Mon/Fri = 2, Mon/Tue/Wed = 1."""
    idx = sorted(DAYS.index(d) for d in pattern)
    gaps = [b - a for a, b in zip(idx, idx[1:])]
    return sum(abs(g - SPACING_IDEAL_GAP) for g in gaps) / len(gaps)


SPACING_PEN = {p: spacing_penalty(p) for p in PATTERNS}

def assign_patterns(df, labels):
    w = df["Weight"].to_numpy()
    zone_idx = {z: np.flatnonzero(labels == z) for z in pd.unique(labels)}
    order = sorted(zone_idx, key=lambda z: -w[zone_idx[z]].sum())
    load = {d: 0.0 for d in DAYS}
    zone_pattern = {}
    for z in order:
        rows = df.iloc[zone_idx[z]]
        best = None
        for p in PATTERNS:
            trial = zone_loads(rows, p)
            new = {d: load[d] + trial[d] for d in DAYS}
            key = (max(new.values()), -service_score(p),
                   max(new.values()) - min(new.values()))
            if best is None or key < best[0]:
                best = (key, p, trial)
        _, pattern, trial = best
        zone_pattern[z] = pattern
        for d in DAYS:
            load[d] += trial[d]
    return zone_pattern, load


def letters_baseline_peak(active):
    labels = active["Letters"].to_numpy(dtype=object)
    _, load = assign_patterns(active, labels)
    return max(load.values())


def find_outliers(df):
    """Districts far from their nearest neighbours, or from their letter's centre."""
    active = df[df["Weight"] > 0].copy()
    if len(active) < 6:
        return pd.DataFrame()

    xy = active[[EAST, NORTH]].to_numpy()
    nn = NearestNeighbors(n_neighbors=5).fit(xy)
    dist, _ = nn.kneighbors(xy)
    active["Isolation km"] = dist[:, 1:].mean(axis=1) / 1000

    cx, cy = {}, {}
    for letter, g in active.groupby("Letters"):
        cx[letter] = np.average(g[EAST], weights=g["Weight"])
        cy[letter] = np.average(g[NORTH], weights=g["Weight"])
    active["Centre dist km"] = (np.hypot(
        active[EAST] - active["Letters"].map(cx),
        active[NORTH] - active["Letters"].map(cy)) / 1000)

    threshold = (ISOLATION_KM if ISOLATION_KM is not None
                 else np.percentile(active["Isolation km"], PERCENTILE))
    out = active[active["Isolation km"] > threshold].copy()
    out["Threshold km"] = round(threshold, 1)
    out = out.sort_values("Isolation km", ascending=False)
    out = out[[AREA, DEPOT, "Letters", "Weight", "Isolation km",
               "Centre dist km", "Threshold km"]].round(
        {"Weight": 0, "Isolation km": 1, "Centre dist km": 1})
    out["Status"] = "Excluded - no days assigned"
    return out

def route_cap_km(depot_name):
    base = ROUTE_BASELINE_KM.get(depot_name)
    if base is None:
        print(f"No route baseline for {depot_name}: route cap not applied")
        return None
    return base * (1 + ROUTE_TOLERANCE)

# ---- Day radius -----------------------------------------------------------
def day_radius_km(M, xy):
    total, kg = 0.0, 0.0
    for j in range(M.shape[1]):
        w = M[:, j]
        s = w.sum()
        if s <= 0:
            continue
        cx = (w * xy[:, 0]).sum() / s
        cy = (w * xy[:, 1]).sum() / s
        total += (w * np.hypot(xy[:, 0] - cx, xy[:, 1] - cy)).sum()
        kg += s
    return total / kg / 1000 if kg else 0.0


# ---- Neighbour day-sharing -------------------------------------------------
def neighbour_index(xy):
    """(n, k) array of each district's neighbours, padded with n (a row that is never served).
    Neighbours: [patterns] neighbours nearest (both ways), dropping any over NEIGHBOUR_MAX_KM."""
    n = len(xy)
    if n < 2:
        return np.full((n, 1), n, dtype=int)
    adj = build_adjacency(xy)
    if NEIGHBOUR_MAX_KM is not None:
        adj = [{j for j in a if np.hypot(*(xy[i] - xy[j])) <= NEIGHBOUR_MAX_KM * 1000}
               for i, a in enumerate(adj)]
    k = max(1, max(len(a) for a in adj))
    nb = np.full((n, k), n, dtype=int)
    for i, a in enumerate(adj):
        nb[i, :len(a)] = sorted(a)
    return nb


def unshared_share(full, nb):
    """Kg-weighted share of a district's neighbours that are NOT served on the days it is served.
    0 = every neighbour is served on every day the district is; 1 = none ever are. Reported only
    (Summary sheet and log): districts keep their own number of days, so this never reaches 0."""
    served = full > 0
    padded = np.vstack([served, np.zeros((1, served.shape[1]), dtype=bool)])
    real = nb < len(full)                                   # (n, k) true neighbour slots
    count = real.sum(axis=1)
    on = padded[nb].sum(axis=1)                             # (n, days) neighbours served that day
    frac_off = np.where(count[:, None] > 0, 1 - on / np.maximum(count, 1)[:, None], 0.0)
    total = full.sum()
    return float((full * frac_off).sum() / total) if total else 0.0


def isolated_days(full, nb):
    """Boolean (n, days): the district is served that day and none of its neighbours is.
    Districts with no neighbour in range are never counted (nothing can be done for them)."""
    served = full > 0
    padded = np.vstack([served, np.zeros((1, served.shape[1]), dtype=bool)])
    has_nb = (nb < len(full)).any(axis=1)
    return served & ~padded[nb].any(axis=1) & has_nb[:, None]


# ---- Remote letters -------------------------------------------------------
def find_remote_letters(depot_all):
    """Letters far from the depot's main body. Those with fewer weighted
    districts than MIN_DISTRICTS are external; the rest are kept in the plan."""
    lab = depot_all[depot_all["Weight"] > 0].copy()
    lab["wx"] = lab[EAST] * lab["Weight"]
    lab["wy"] = lab[NORTH] * lab["Weight"]
    lc = lab.groupby("Letters").agg(
        wx=("wx", "sum"), wy=("wy", "sum"),
        kg=("Weight", "sum"), districts=(AREA, "count"))
    lc["x"] = lc["wx"] / lc["kg"]
    lc["y"] = lc["wy"] / lc["kg"]
    main_c = np.average(lc[["x", "y"]].to_numpy(), axis=0,
                        weights=lc["kg"].to_numpy())
    lc["km"] = np.hypot(lc["x"] - main_c[0], lc["y"] - main_c[1]) / 1000

    remote = lc[lc["km"] > REMOTE_KM]
    external = list(remote.index[remote["districts"] < MIN_DISTRICTS])
    kept = list(remote.index[remote["districts"] >= MIN_DISTRICTS])
    return external, kept


# ---- Grouping (weighted letters only; zero-weight letters join afterwards) -
def build_groups(active, df, cap_km):
    """Letter zones grouped to a similar kg each. Any group whose loop is over cap_km is split."""
    w = active["Weight"].to_numpy()
    xy = active[[EAST, NORTH]].to_numpy()
    lab = active["Letters"].to_numpy()
    zones = list(pd.unique(lab))
    idx = {z: np.flatnonzero(lab == z) for z in zones}
    kg = {z: w[idx[z]].sum() for z in zones}
    cen = {z: np.average(xy[idx[z]], axis=0, weights=w[idx[z]]) for z in zones}

    def centre(zs):
        return np.average([cen[z] for z in zs], axis=0, weights=[kg[z] for z in zs])

    def route_km(zs):
        rows = [i for z in zs for i in idx[z]]
        return closed_tour_km(xy[rows], TOUR_STARTS)

    R = max(1, min(len(zones), round(len(zones) / GROUP_SIZE)))
    target = sum(kg.values()) / R

    if len(zones) <= SMALL_DEPOT_ZONES:
        groups = [[z] for z in zones]    # one group per letter zone
        # skip steps 1 and 2 (fill and KMeans split), go straight to step 3
    else:
        # 1. Fill groups close to the target kg, taking the nearest zones first
        unassigned = set(zones)
        groups = []
        for _ in range(R):
            if not unassigned:
                break
            seed = max(unassigned, key=lambda z: kg[z])
            unassigned.discard(seed)
            grp, total = [seed], kg[seed]
            while total < target * (1 - KG_TOLERANCE):
                fits = [z for z in unassigned if total + kg[z] <= target * (1 + KG_TOLERANCE)]
                if not fits:
                    break
                gc = centre(grp)
                pick = min(fits, key=lambda z: np.hypot(*(cen[z] - gc)))
                grp.append(pick)
                total += kg[pick]
                unassigned.discard(pick)
            groups.append(grp)
        for z in unassigned:                      # leftovers join the nearest group
            r = int(np.argmin([np.hypot(*(cen[z] - centre(g))) for g in groups]))
            groups[r].append(z)

        # 2. Split any group whose loop is over the cap (letter zones are not split)
        def split_to_cap(zs):
            if cap_km is None or len(zs) < 2 or route_km(zs) <= cap_km:
                if cap_km is not None and len(zs) == 1 and route_km(zs) > cap_km:
                    print(f"  Letter {zs[0]} alone is over the route cap")
                return [zs]
            pts = np.array([cen[z] for z in zs])
            ws = np.array([kg[z] for z in zs])
            km = KMeans(n_clusters=2, n_init=10, random_state=0).fit(pts, sample_weight=ws)
            a = [z for z, l in zip(zs, km.labels_) if l == 0]
            b = [z for z, l in zip(zs, km.labels_) if l == 1]
            if not a or not b:
                return [zs]
            return split_to_cap(a) + split_to_cap(b)

        groups = [part for g in groups for part in split_to_cap(g)]
        gk = [sum(kg[z] for z in g) for g in groups]
        print(f"  {len(groups)} groups, kg {min(gk):,.0f} to {max(gk):,.0f}")

    # 3. Zero-weight letters join the nearest group centre
    centres = np.array([centre(g) for g in groups])
    for L, g in df.groupby("Letters"):
        if L in cen:
            continue
        pts = g[[EAST, NORTH]].to_numpy()
        pts = pts[(pts[:, 0] > 0) & (pts[:, 1] > 0)]
        if not len(pts):
            continue
        c = pts.mean(axis=0)
        groups[int(np.argmin(np.hypot(*(centres - c).T)))].append(L)
    return groups, idx


def precompute(active, groups, idx_by_zone):
    """For each group and each pattern, the district-by-day kg matrix."""
    group_rows, M = [], {}
    for r, zs in enumerate(groups):
        rows = [i for z in zs if z in idx_by_zone for i in idx_by_zone[z]]
        group_rows.append(np.array(rows, dtype=int))
        for p in PATTERNS:
            block = np.zeros((len(rows), len(DAYS)))
            for k, i in enumerate(rows):
                _, new = district_new_loads(active.iloc[i], p)
                block[k] = [new[d] for d in DAYS]
            M[(r, p)] = block
    return group_rows, M


# ---- Annealing ------------------------------------------------------------
def assemble(choice, group_rows, M, n):
    full = np.zeros((n, len(DAYS)))
    for r, pi in enumerate(choice):
        if len(group_rows[r]):
            full[group_rows[r]] = M[(r, PATTERNS[pi])]
    return full


def evaluate(choice, group_rows, M, n, xy, limit, nb, full=None):
    if full is None:
        full = assemble(choice, group_rows, M, n)
    day_tot = full.sum(axis=0)
    peak = day_tot.max()
    spread = (peak - day_tot.min()) / day_tot.mean()
    dr = day_radius_km(full, xy)

    # kg-weighted average number of delivery days, and spacing penalty, across the depot
    total_kg, weighted_days, weighted_spacing = 0.0, 0.0, 0.0
    for r, pi in enumerate(choice):
        p = PATTERNS[pi]
        kg = M[(r, p)].sum()
        total_kg += kg
        weighted_days += len(p) * kg
        weighted_spacing += SPACING_PEN[p] * kg
    avg_days = weighted_days / total_kg if total_kg else 0.0
    spacing = weighted_spacing / total_kg if total_kg else 0.0
    service = DAY_LOSS_KM * (MAX_DAY_COUNT - avg_days)

    # Neighbour day-sharing: the cost uses the kg delivered on a day when none of the district's
    # neighbours is served; the share of neighbours not sharing the day is reported alongside
    iso = isolated_days(full, nb)
    iso_share = full[iso].sum() / full.sum() if full.sum() else 0.0
    neighbour = NEIGHBOUR_KM * iso_share
    unshared = unshared_share(full, nb)

    peak_excess = max(0.0, peak / limit - 1)
    spread_excess = max(0.0, spread - SPREAD_TOLERANCE)
    cost = (dr + service + SPACING_DAYS_KM * spacing + neighbour
            + PEAK_COST_KM * peak / limit
            + PEAK_PENALTY * peak_excess + SPREAD_PENALTY * spread_excess)
    return {"cost": cost, "dr": dr, "peak": peak, "spread": spread,
            "avg_days": avg_days, "spacing": spacing,
            "iso_share": iso_share, "iso_days": int(iso.sum()), "neighbour": neighbour,
            "unshared": unshared,
            "feasible": peak <= limit and spread <= SPREAD_TOLERANCE}


def better(a, b):
    """Feasible results first, then the shorter day radius plus the neighbour term
    (with neighbour_km = 0 this is the day radius alone, as before)."""
    return ((not a["feasible"], a["dr"] + a["neighbour"])
            < (not b["feasible"], b["dr"] + b["neighbour"]))


def anneal(R, group_rows, M, n, xy, limit, rng, nb):
    choice = [int(rng.integers(len(PATTERNS))) for _ in range(R)]
    cur = evaluate(choice, group_rows, M, n, xy, limit, nb)
    best_choice, best = list(choice), cur

    for it in range(ITERATIONS):
        temp = T_START * (T_END / T_START) ** (it / ITERATIONS)
        cand = list(choice)
        if R < 2 or rng.random() < 0.7:
            cand[int(rng.integers(R))] = int(rng.integers(len(PATTERNS)))
        else:
            a, b = rng.choice(R, size=2, replace=False)
            cand[int(a)], cand[int(b)] = cand[int(b)], cand[int(a)]

        new = evaluate(cand, group_rows, M, n, xy, limit, nb)
        delta = new["cost"] - cur["cost"]
        if delta <= 0 or rng.random() < math.exp(-delta / temp):
            choice, cur = cand, new
            if better(cur, best):
                best_choice, best = list(choice), cur
    return best_choice, best


# ---- Neighbour alignment (after the anneal) --------------------------------
def district_options(row, pattern):
    """Ways to serve one district within its group's pattern, keeping its number of days.
    The default (map_days onto the whole pattern) comes first; the others map its old days onto
    a same-size subset of the pattern. Each option is a kg row in DAYS order."""
    old = [d for d in DAYS if row[d] > 0]
    _, new = district_new_loads(row, pattern)
    default = np.array([new[d] for d in DAYS])
    k = int((default > 0).sum())
    opts = [default]
    if 0 < k < len(pattern):
        for sub in itertools.combinations(pattern, k):
            mapping = map_days(old, sub)
            alt = np.zeros(len(DAYS))
            for d in old:
                alt[DAYS.index(mapping[d])] += row[d]
            if int((alt > 0).sum()) == k and not any(np.allclose(alt, o) for o in opts):
                opts.append(alt)
    return opts


def align_neighbours(full, active, group_pattern, letter_group, cost_of):
    """Greedy pass: each district (largest first) takes the option of its days that lowers the
    whole plan's cost the most (day radius + neighbour term + peak/spread). A move is kept only if
    it cuts the kg delivered with no neighbour that day, so this pass does nothing but line up
    neighbours; it never takes a plan outside the peak or spread limits. Returns the new kg matrix,
    the result and the number of districts moved."""
    full = full.copy()
    opts = [district_options(row, group_pattern[letter_group[row["Letters"]]])
            for _, row in active.iterrows()]
    cur = cost_of(full)
    moved = {}
    for _ in range(5):
        improved = False
        for i in np.argsort(-full.sum(axis=1)):
            if len(opts[i]) < 2:
                continue
            keep, best = full[i].copy(), None
            for o in opts[i]:
                if np.allclose(o, keep):
                    continue
                full[i] = o
                res = cost_of(full)
                if (res["feasible"] or not cur["feasible"]) and res["cost"] < cur["cost"] - 1e-9 \
                        and res["iso_share"] < cur["iso_share"] - 1e-12 \
                        and (best is None or res["cost"] < best[1]["cost"]):
                    best = (o, res)
            full[i] = keep
            if best is not None:
                full[i], cur = best[0], best[1]
                moved[int(i)] = True
                improved = True
        if not improved:
            break
    return full, cur, len(moved)


# ---- Outputs --------------------------------------------------------------
def write_outputs(depot_df, active, zero, excluded, outliers, groups,
                  group_pattern, letter_group, best, xy, reference_peak,
                  depot_name, run_dir, nb, full, aligned):
    load = {d: 0.0 for d in DAYS}
    active_days, district_rows, map_rows = [], [], []
    iso = isolated_days(full, nb)

    for i, row in active.iterrows():
        g = letter_group[row["Letters"]]
        old = [d for d in DAYS if row[d] > 0]
        new = dict(zip(DAYS, full[i]))
        days = [d for d in DAYS if new[d] > 0]
        active_days.append(days)
        for d in DAYS:
            load[d] += new[d]
        district_rows.append({
            AREA: row[AREA], "Group": g + 1,
            "Weight kg": round(row["Weight"], 2),
            "Old days": ", ".join(old), "New days": ", ".join(days),
            **{d: round(new[d], 2) for d in DAYS},
            "No neighbour on": ", ".join(d for j, d in enumerate(DAYS) if iso[i, j]),
            "Assigned from": "", "Distance km": None, "Review": "",
        })
        for d in days:
            map_rows.append({AREA: row[AREA], DEPOT: row[DEPOT],
                             "Weekday": d, "Weight": round(new[d], 2)})

    assert len(active_days) == len(xy) == len(active), (
        f"length mismatch: days {len(active_days)}, xy {len(xy)}, active {len(active)}")

    # Zero-volume codes copy the nearest weighted district's days, within MAX_COPY_KM
    for _, z in zero.iterrows():
        assigned, dist, days, group = "", None, [], ""
        review = "No grid reference - assign manually"
        if z[EAST] != 0 and z[NORTH] != 0:
            d = np.hypot(xy[:, 0] - z[EAST], xy[:, 1] - z[NORTH])
            k = int(np.argmin(d))
            dist = round(d[k] / 1000, 1)
            if dist <= MAX_COPY_KM:
                assigned = active.at[k, AREA]
                days = active_days[k]
                group = letter_group[active.at[k, "Letters"]] + 1
                review = "Zero volume - pattern copied from nearest district, check"
            else:
                review = (f"Outside depot area ({dist} km from nearest weighted district) "
                          "- no days assigned, check")
        district_rows.append({
            AREA: z[AREA], "Group": group, "Weight kg": 0.0, "Old days": "",
            "New days": ", ".join(days), **{d: 0.0 for d in DAYS},
            "Assigned from": assigned, "Distance km": dist, "Review": review,
        })
        for d in days:
            map_rows.append({AREA: z[AREA], DEPOT: z[DEPOT],
                             "Weekday": d, "Weight": 0.0})

    # Excluded isolation outliers: listed, no days, no map points
    for _, r in excluded.iterrows():
        district_rows.append({
            AREA: r[AREA], "Group": "", "Weight kg": round(r["Weight"], 2),
            "Old days": ", ".join(d for d in DAYS if r[d] > 0), "New days": "",
            **{d: 0.0 for d in DAYS}, "Assigned from": "", "Distance km": None,
            "Review": "Excluded - outlier, no days assigned",
        })

    districts_df = pd.DataFrame(district_rows)

    map_df = pd.DataFrame(map_rows, columns=[AREA, DEPOT, "Weekday", "Weight"])
    map_df["_o"] = map_df["Weekday"].map(DAYS.index)
    map_df = (map_df.sort_values([AREA, "_o"]).drop(columns="_o")
              .rename(columns={DEPOT: "tblTeams.Best_postcode.Best Depot"}))

    group_rows = []
    for r, zs in enumerate(groups):
        mask = active["Letters"].isin(zs)
        group_rows.append({"Group": r + 1, "Letters": ", ".join(sorted(zs)),
                           "Pattern": ", ".join(group_pattern[r]),
                           "Districts": int(mask.sum()),
                           "Weight kg": round(active.loc[mask, "Weight"].sum(), 0)})

    before = {d: depot_df[d].sum() for d in DAYS}
    excl_kg = {d: excluded[d].sum() for d in DAYS}
    daily_df = pd.DataFrame([{"Day": d, "Before kg": round(before[d], 0),
                              "Excluded kg": round(excl_kg[d], 0),
                              "After kg": round(load[d], 0)} for d in DAYS])

    summary = pd.DataFrame([{
        "Depot": depot_name,
        "Groups": len(groups), "Group size": GROUP_SIZE,
        "Day radius km": round(best["dr"], 2),
        "Peak kg": round(best["peak"], 0),
        "Spread": round(best["spread"], 3),
        "Avg days": round(best["avg_days"], 2),
        "District-days with no neighbour": best["iso_days"],
        "Kg share with no neighbour": round(best["iso_share"], 3),
        "Neighbours not sharing the day": round(best["unshared"], 3),
        "Neighbour km setting": NEIGHBOUR_KM,
        "Districts moved to line up with neighbours": aligned,
        "Reference peak kg": round(reference_peak, 0),
        "Peak limit kg": round(reference_peak * (1 + PEAK_TOLERANCE), 0),
        "Within limits": best["feasible"],
        "Restarts": RESTARTS, "Iterations per restart": ITERATIONS,
    }])

    run_dir.mkdir(parents=True, exist_ok=True)
    out = run_dir / f"Anneal_{depot_name.replace(' ', '_')}_Regional_{RUN_STAMP}.xlsx"
    with pd.ExcelWriter(out) as xl:
        summary.to_excel(xl, sheet_name="Summary", index=False)
        pd.DataFrame(group_rows).to_excel(xl, sheet_name="Groups", index=False)
        districts_df.to_excel(xl, sheet_name="Districts", index=False)
        map_df.to_excel(xl, sheet_name="Map", index=False)
        daily_df.to_excel(xl, sheet_name="Daily loads", index=False)
        outliers.to_excel(xl, sheet_name="Outliers", index=False)
    print(f"Saved {out}")

    if MAKE_MAPS:
        png = run_dir / f"Maps_{depot_name.replace(' ', '_')}_{RUN_STAMP}.png"
        plot_depot_maps(depot_name, map_rows, depot_df, png, load_uk_outline())
        add_maps_sheet(out, png)
        print(f"Saved map {png}")
    return out


# ---- Per-depot run --------------------------------------------------------
def run_depot(df, depot_name, run_dir):
    depot_all = df[df[DEPOT] == depot_name].reset_index(drop=True)
    if depot_all.empty:
        print(f"\n{depot_name}: no rows, skipping")
        return None

    # Remote letters: far from the main body with few weighted districts
    ext_list, kept = find_remote_letters(depot_all)
    print(f"\n{'=' * 60}\n{depot_name}")
    print(f"Removed as external: {ext_list or 'none'}")
    print(f"Far but kept (several districts): {kept or 'none'}")

    is_ext = depot_all["Letters"].isin(ext_list)
    external = depot_all[is_ext & (depot_all["Weight"] > 0)][
        [AREA, DEPOT, "Letters", "Weight"]].copy()
    external["Status"] = "External pallet network - review"
    external_kg = external["Weight"].sum()
    depot_df = depot_all[~is_ext].reset_index(drop=True)

    weighted = depot_df[depot_df["Weight"] > 0].reset_index(drop=True)
    zero = depot_df[depot_df["Weight"] <= 0].reset_index(drop=True)
    if weighted.empty:
        print(f"{depot_name}: no weighted districts, skipping")
        return None

    # Isolation outliers (excluded from the plan, listed on the Outliers tab)
    outliers = find_outliers(weighted)
    excluded_names = set(outliers[AREA]) if not outliers.empty else set()
    excluded = weighted[weighted[AREA].isin(excluded_names)].reset_index(drop=True)
    active = weighted[~weighted[AREA].isin(excluded_names)].reset_index(drop=True)
    if active.empty:
        print(f"{depot_name}: all districts excluded, skipping")
        return None

    outliers = pd.concat([outliers, external], ignore_index=True)
    print(f"External pallet network: {len(external)} districts, "
          f"{external_kg:,.0f} kg removed from the plan")

    # Peak limit: Letters baseline on exactly the same active districts
    reference_peak = letters_baseline_peak(active)
    limit = reference_peak * (1 + PEAK_TOLERANCE)
    print(f"Letters baseline peak: {reference_peak:,.0f} kg")

    n = len(active)
    xy = active[[EAST, NORTH]].to_numpy()

    groups, idx_by_zone = build_groups(active, depot_df, route_cap_km(depot_name))
    group_rows, M = precompute(active, groups, idx_by_zone)
    nb = neighbour_index(xy)
    R = len(groups)
    print(f"{len(idx_by_zone)} weighted letters, {R} groups, "
          f"peak limit {limit:,.0f} kg")

    rng = np.random.default_rng(SEED)
    best_choice, best = None, None
    for rs in range(RESTARTS):
        choice, res = anneal(R, group_rows, M, n, xy, limit, rng, nb)
        print(f"  restart {rs + 1}: day radius {res['dr']:.2f} km, "
              f"peak {res['peak']:,.0f} kg, spread {res['spread']:.1%}, "
              f"avg days {res['avg_days']:.2f}, spacing {res['spacing']:.2f}, "
              f"no-neighbour days {res['iso_days']} ({res['iso_share']:.1%} kg), "
              f"neighbours not sharing {res['unshared']:.1%}, "
              f"{'within' if res['feasible'] else 'over'} limits")
        if best is None or better(res, best):
            best_choice, best = choice, res

    group_pattern = {r: PATTERNS[pi] for r, pi in enumerate(best_choice)}
    letter_group = {L: r for r, zs in enumerate(groups) for L in zs}

    full = assemble(best_choice, group_rows, M, n)
    aligned = 0
    if NEIGHBOUR_KM and NEIGHBOUR_ALIGN:
        before = best
        full, best, aligned = align_neighbours(
            full, active, group_pattern, letter_group,
            lambda f: evaluate(best_choice, group_rows, M, n, xy, limit, nb, full=f))
        print(f"  Neighbour alignment: {aligned} districts moved to days their neighbours share; "
              f"no-neighbour district-days {before['iso_days']} -> {best['iso_days']} "
              f"({before['iso_share']:.1%} -> {best['iso_share']:.1%} kg), "
              f"day radius {before['dr']:.2f} -> {best['dr']:.2f} km")

    print(f"\nBest: day radius {best['dr']:.2f} km, peak {best['peak']:,.0f} kg, "
          f"spread {best['spread']:.1%}, avg days {best['avg_days']:.2f}, "
          f"no-neighbour days {best['iso_days']} ({best['iso_share']:.1%} kg), "
          f"neighbours not sharing {best['unshared']:.1%}, "
          f"{'within' if best['feasible'] else 'NOT within'} the limits")
    for r, zs in enumerate(groups):
        print(f"  Group {r + 1}: {', '.join(sorted(zs))} -> "
              f"{', '.join(group_pattern[r])}")

    return write_outputs(depot_df, active, zero, excluded, outliers, groups,
                         group_pattern, letter_group, best, xy, reference_peak,
                         depot_name, run_dir, nb, full, aligned)


# ---- Main -----------------------------------------------------------------
def main():
    matrix_path = select_matrix_path()
    print(f"Using matrix: {matrix_path}")
    df = load_matrix(matrix_path)
    df["Letters"] = df[AREA].str.extract(r"^([A-Z]+)")[0]
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    in_matrix = sorted(d for d in df[DEPOT].unique() if str(d).strip())
    skipped = [d for d in in_matrix if not is_active(d)]
    if skipped:
        closing = [d for d in skipped if d in CLOSING_DEPOTS]
        print(f"Not planned (not active in settings.toml): {', '.join(skipped)}")
        if closing:
            n = int(df[DEPOT].isin(closing).sum())
            print(f"WARNING: this matrix still gives {n} areas to closing depots ({', '.join(closing)}). "
                  "They get no plan and go to the pallet network in the planning estimate. "
                  "Use the built matrix (after depot assignment) to move them to active depots.")
    depots = [d for d in in_matrix if is_active(d)] if DEPOT_NAME is None else [DEPOT_NAME]
    print(f"Depots to run: {', '.join(depots)}")

    # One dated folder per run (or the output folder itself, RUN_SUBFOLDER=0)
    run_dir = OUTPUT_DIR / f"Run_{RUN_STAMP}" if RUN_SUBFOLDER else OUTPUT_DIR
    run_dir.mkdir(parents=True, exist_ok=True)
    print(f"Saving this run to: {run_dir}")
    

    outputs = []
    for depot in depots:
        out = run_depot(df, depot, run_dir)
        if out is not None:
            outputs.append(out)

    print(f"\nFinished: {len(outputs)} of {len(depots)} depots saved to {run_dir}")
    if AUTO_OPEN and outputs:
        try:
            os.startfile(run_dir)      # open the run folder so all files are visible
        except OSError as e:
            print(f"Could not open {run_dir}: {e}")
    elif AUTO_OPEN and len(outputs) > 1:
        try:
            os.startfile(run_dir)      # open the folder so all files are visible
        except OSError as e:
            print(f"Could not open {run_dir}: {e}")


if __name__ == "__main__":
    main()