#!/usr/bin/env python3
"""Pilot for experiment 1, no LLM: change the world after a plan is made, then ask two questions.

  1. Does the official TravelPlanner evaluator still pass the old plan?  (independent oracle)
  2. What does PeekIt's own check say?  KEEP / REFRESH mean "still valid", REPLAN / BLOCK mean "broken".
     For REPLAN a scoped repair (swap only the broken slots) is built and graded by the official evaluator.

    ~/projects/TravelPlanner/.venv/bin/python -I research/travelplanner/pilot_shift.py \
        --tp-root ~/projects/TravelPlanner --train-csv <TravelPlanner train.csv> --out research/travelplanner/results

The PeekIt check below is our own code. It uses the benchmark's task rules (budget, minimum nights, house
rules, room type, cuisine, transportation) but none of the evaluator's functions. Entity lookup follows the
benchmark's data semantics (name substring match within the city, first row wins).
Prints aggregate numbers and writes one CSV row per (query, scenario).
"""
from __future__ import annotations

import argparse
import ast
import copy
import csv
import math
import os
import random
import re
import sys
import types
from collections import Counter, defaultdict

SCENARIOS = ["S0_none", "S1_noise", "S2_price_within_budget", "S3_price_over_budget",
             "S4_min_nights_up", "S5_restaurant_closed", "S6_flight_cancelled", "S7_rule_attribute_changed"]
INTENDED = {"S0_none": "KEEP", "S1_noise": "KEEP", "S2_price_within_budget": "REFRESH",
            "S3_price_over_budget": "broken", "S4_min_nights_up": "broken",
            "S5_restaurant_closed": "broken", "S6_flight_cancelled": "broken",
            "S7_rule_attribute_changed": "broken"}
TAG = {"flight": "flight", "restaurant": "restaurant", "accommodation": "accommodation",
       "attraction": "attraction", "drive": "drive"}
REC = None          # list while the official evaluator's lookups are being recorded
CLOSED = "__closed__"
FLIGHT_RE = re.compile(r"Flight Number:\s*(F\d+)")
ROUTE_RE = re.compile(r"from\s+(.+?)\s+to\s+(.+?)(?:,|$)")
FIELDS = {"flight": ["Price", "DepTime", "ArrTime", "FlightDate", "OriginCityName", "DestCityName"],
          "restaurant": ["Average Cost", "Cuisines"],
          "accommodation": ["price", "room type", "house_rules", "minimum nights", "maximum occupancy"],
          "attraction": ["Name"],
          "drive": ["duration", "distance"]}


# ---- official evaluator (loaded once, database shared by both modules) -------------------------------
def cache_csv_reads(tp_root):
    """Parsing the 305 MB flights CSV takes minutes; keep a pickle of each database CSV under ~/.cache."""
    import pandas as pd
    real = pd.read_csv
    cache = os.path.expanduser("~/.cache/peekit-tp")
    os.makedirs(cache, exist_ok=True)

    def read_csv(path, *args, **kwargs):
        full = os.path.abspath(str(path))
        if args or kwargs or not full.startswith(os.path.join(tp_root, "database")):
            return real(path, *args, **kwargs)
        pkl = os.path.join(cache, full[len(tp_root):].strip("/").replace("/", "__") + ".pkl")
        if os.path.exists(pkl) and os.path.getmtime(pkl) >= os.path.getmtime(full):
            return pd.read_pickle(pkl)
        df = real(full)
        df.to_pickle(pkl)
        return df

    pd.read_csv = read_csv


def load_evaluator(tp_root):
    sys.modules.setdefault("gradio", types.SimpleNamespace(Error=Exception))   # only used by a UI helper
    cache_csv_reads(tp_root)
    sys.path[:0] = [tp_root, os.path.join(tp_root, "evaluation")]
    cwd = os.getcwd()
    os.chdir(os.path.join(tp_root, "evaluation"))
    import commonsense_constraint as cc
    import tools.accommodations.apis as aa
    import tools.attractions.apis as ta
    import tools.flights.apis as fa
    import tools.googleDistanceMatrix.apis as ga
    import tools.restaurants.apis as ra
    fa.Flights = lambda *a, **k: cc.flight
    aa.Accommodations = lambda *a, **k: cc.accommodation
    ra.Restaurants = lambda *a, **k: cc.restaurants
    ta.Attractions = lambda *a, **k: cc.attractions
    ga.GoogleDistanceMatrix = lambda *a, **k: cc.googleDistanceMatrix
    import hard_constraint as hc
    os.chdir(cwd)
    assert hc.flight is cc.flight and hc.accommodation is cc.accommodation
    return cc, hc


def official(cc, hc, q, plan):
    """Same pass rule as TravelPlanner's eval.py: every commonsense and hard constraint True (None = n/a)."""
    q = copy.deepcopy(q)
    cs = cc.evaluation(q, plan)
    failed = [k for k, v in cs.items() if v[0] is not None and not v[0]]
    if not (cs["is_not_absent"][0] and cs["is_valid_information_in_sandbox"][0]):
        return False, failed + ["(hard not evaluated)"]
    hard = hc.evaluation(q, plan)
    failed += [k for k, v in hard.items() if v[0] is not None and v[0] is False]
    return not failed, failed


# ---- plan slots and lookups (our code) ------------------------------------------------------------------
def name_city(s):
    m = re.search(r"(.*?),\s*([^,]+)$", s.strip())
    if not m:
        return None
    return m.group(1).strip(), re.sub(r"\(.*\)\s*$", "", m.group(2)).strip()


def city_of(x):
    """'Helena(Montana)' -> 'Helena'. Plans add the state for multi-city trips; the database does not."""
    return re.sub(r"\(.*?\)\s*$", "", x).strip() if x else x


def slots_of(plan):
    out = []
    for i, d in enumerate(plan):
        t = (d.get("transportation") or "-").strip()
        if t != "-":
            m, r = FLIGHT_RE.search(t), ROUTE_RE.search(t)
            route_raw = (r.group(1).strip(), r.group(2).strip()) if r else (None, None)
            route = tuple(city_of(x) for x in route_raw)
            if m:
                out.append({"kind": "flight", "day": i, "field": "transportation", "key": m.group(1),
                            "route": route, "route_raw": route_raw})
            elif "self-driving" in t.lower() or "taxi" in t.lower():
                mode = "self-driving" if "self-driving" in t.lower() else "taxi"
                out.append({"kind": "drive", "day": i, "field": "transportation", "key": (mode,) + route,
                            "route": route, "route_raw": route_raw})
        for meal in ("breakfast", "lunch", "dinner"):
            v = (d.get(meal) or "-").strip()
            if v != "-" and name_city(v):
                out.append({"kind": "restaurant", "day": i, "field": meal, "key": name_city(v)})
        for j, part in enumerate(p for p in (d.get("attraction") or "-").split(";") if p.strip() and p.strip() != "-"):
            if name_city(part):
                out.append({"kind": "attraction", "day": i, "field": "attraction", "idx": j, "key": name_city(part)})
        v = (d.get("accommodation") or "-").strip()
        if v != "-" and name_city(v):
            out.append({"kind": "accommodation", "day": i, "field": "accommodation", "key": name_city(v)})
    return out


class DB:
    def __init__(self, cc):
        self.f, self.r, self.a = cc.flight.data, cc.restaurants.data, cc.accommodation.data
        self.t, self.g = cc.attractions.data, cc.googleDistanceMatrix.data

    def rows(self, kind, key):
        if kind == "flight":
            return self.f[self.f["Flight Number"] == key]
        if kind == "drive":
            _, o, d = key
            return self.g[(self.g["origin"] == o) & (self.g["destination"] == d)]
        df, ncol, ccol = {"restaurant": (self.r, "Name", "City"), "accommodation": (self.a, "NAME", "city"),
                          "attraction": (self.t, "Name", "City")}[kind]
        n, c = key
        return df[df[ncol].astype(str).str.contains(re.escape(n)) & (df[ccol] == c)]

    def version(self, slot):
        rows = self.rows(slot["kind"], slot["key"])
        if len(rows) == 0:
            return None
        row = rows.iloc[0]
        return tuple(str(row[c]) for c in FIELDS[slot["kind"]])


def km(s):
    return float(str(s).replace("km", "").replace(",", "").strip())


def slot_cost(db, s, people):
    rows = db.rows(s["kind"], s["key"])
    if len(rows) == 0:
        return 0.0
    row = rows.iloc[0]
    if s["kind"] == "flight":
        return float(row["Price"]) * people
    if s["kind"] == "restaurant":
        return float(row["Average Cost"]) * people
    if s["kind"] == "accommodation":
        return float(row["price"]) * math.ceil(people / float(row["maximum occupancy"]))
    if s["kind"] == "drive":
        if "day" in str(row["duration"]) or str(row["distance"]) == "nan":
            return 0.0
        mode = s["key"][0]
        per = int(km(row["distance"]) * (0.05 if mode == "self-driving" else 1))
        return per * math.ceil(people / (5 if mode == "self-driving" else 4))
    return 0.0


def total_cost(db, plan, q):
    return sum(slot_cost(db, s, q["people_number"]) for s in slots_of(plan))


def acc_runs(plan):
    runs, prev = [], None
    for i, d in enumerate(plan):
        v = (d.get("accommodation") or "-").strip()
        if v == prev and runs:
            runs[-1][2] += 1
        else:
            runs.append([v, i, 1])
        prev = v
    return [(v, start, n) for v, start, n in runs if v not in ("-", "") and name_city(v)]


def acc_ok(row, q, nights):
    lc = q["local_constraint"]
    rules = str(row["house_rules"])
    hr = lc.get("house rule")
    if hr and f"No {hr}" in rules:
        return False
    rt, kind = lc.get("room type"), row["room type"]
    if rt == "not shared room" and kind == "Shared room":
        return False
    if rt == "shared room" and kind != "Shared room":
        return False
    if rt == "private room" and kind != "Private room":
        return False
    if rt == "entire room" and kind != "Entire home/apt":
        return False
    return nights >= float(row["minimum nights"])


def violations(db, q, plan):
    v, lc = [], q["local_constraint"]
    slots = slots_of(plan)
    for s in slots:
        if len(db.rows(s["kind"], s["key"])) == 0:
            v.append(("missing", s))
    for name, start, n in acc_runs(plan):
        rows = db.rows("accommodation", name_city(name))
        if len(rows) and not acc_ok(rows.iloc[0], q, n):
            v.append(("accommodation_rule", {"start": start, "nights": n, "name": name}))
    if total_cost(db, plan, q) > q["budget"]:
        v.append(("budget", None))
    modes = [("Flight" if s["kind"] == "flight" else s["key"][0]) for s in slots if s["kind"] in ("flight", "drive")]
    if ("self-driving" in modes and "Flight" in modes) or ("taxi" in modes and "self-driving" in modes):
        v.append(("transport_conflict", None))
    if lc.get("transportation") == "no flight" and "Flight" in modes:
        v.append(("transport_rule", None))
    if lc.get("transportation") == "no self-driving" and "self-driving" in modes:
        v.append(("transport_rule", None))
    if missing_cuisines(db, q, plan):
        v.append(("cuisine", None))
    return v


def missing_cuisines(db, q, plan):
    need = q["local_constraint"].get("cuisine") or []
    got = set()
    for s in slots_of(plan):
        if s["kind"] == "restaurant" and s["key"][1] != q["org"]:
            rows = db.rows("restaurant", s["key"])
            if len(rows):
                got |= {c for c in need if c in str(rows.iloc[0]["Cuisines"])}
    return [c for c in need if c not in got]


# ---- scoped repair: swap only what broke, cheapest valid option first -----------------------------------
def used_names(plan, kind):
    return {s["key"][0] for s in slots_of(plan) if s["kind"] == kind}


def set_field(plan, s, text):
    d = plan[s["day"]]
    if s["kind"] == "attraction":
        parts = [p for p in d["attraction"].split(";") if p.strip()]
        parts[s["idx"]] = text
        d["attraction"] = ";".join(parts) + ";"
    else:
        d[s["field"]] = text


def restaurant_options(db, q, plan, city, need=()):
    df = db.r[(db.r["City"] == city)]
    df = df[~df["Name"].astype(str).isin(used_names(plan, "restaurant"))]
    if need:
        hit = df["Cuisines"].astype(str).apply(lambda c: any(x in c for x in need))
        df = df.assign(_hit=~hit).sort_values(["_hit", "Average Cost"])
    else:
        df = df.sort_values("Average Cost")
    return df


def acc_options(db, q, plan, city, nights):
    df = db.a[db.a["city"] == city]
    df = df[~df["NAME"].astype(str).isin(used_names(plan, "accommodation"))]
    ok = df.apply(lambda r: acc_ok(r, q, nights), axis=1) if len(df) else df.index.to_series()
    df = df[ok] if len(df) else df
    if len(df):
        df = df.assign(_c=df["price"].astype(float) * (q["people_number"] / df["maximum occupancy"].astype(float)).apply(math.ceil))
        df = df.sort_values("_c")
    return df


def flight_options(db, plan, s, q, exclude):
    o, d = s["route"]
    date = q["date"][s["day"]] if s["day"] < len(q["date"]) else None
    df = db.f[(db.f["OriginCityName"] == o) & (db.f["DestCityName"] == d) & (db.f["FlightDate"] == date)]
    df = df[~df["Flight Number"].astype(str).str.startswith("X")]          # cancelled in this world
    return df[~df["Flight Number"].isin(exclude)].sort_values("Price")


def flight_text(row):
    return (f"Flight Number: {row['Flight Number']}, from {row['OriginCityName']} to {row['DestCityName']}, "
            f"Departure Time: {row['DepTime']}, Arrival Time: {row['ArrTime']}")


def taxi_text(db, o, d, raw=None):
    rows = db.g[(db.g["origin"] == o) & (db.g["destination"] == d)]
    if not len(rows) or "day" in str(rows.iloc[0]["duration"]) or str(rows.iloc[0]["distance"]) == "nan":
        return None
    r = rows.iloc[0]
    o, d = raw or (o, d)
    return f"Taxi, from {o} to {d}, duration: {r['duration']}, distance: {r['distance']}, cost: {int(km(r['distance']))}"


def replace_acc_run(db, q, plan, start, nights, city):
    opts = acc_options(db, q, plan, city, nights)
    if not len(opts):
        return False
    text = f"{opts.iloc[0]['NAME']}, {city}"
    for i in range(start, start + nights):
        plan[i]["accommodation"] = text
    return True


def desc(v):
    kind, info = v
    if kind == "missing":
        return kind, info["day"], info["field"], str(info["key"])
    if kind == "accommodation_rule":
        return kind, info["start"]
    return (kind,)


def new_violations(db, q, plan, base):
    """Only problems the world change introduced. Rules that the human plan already 'broke' in our reading
    (but the official evaluator accepts) are not PeekIt's business."""
    return [v for v in violations(db, q, plan) if desc(v) not in base]


def repair(db, q, plan, problems, base):
    p = copy.deepcopy(plan)
    lc = q["local_constraint"]
    for kind, info in problems:
        if kind == "missing":
            s = info
            if s["kind"] == "restaurant":
                opts = restaurant_options(db, q, p, s["key"][1], lc.get("cuisine") or ())
                if not len(opts):
                    return None
                set_field(p, s, f"{opts.iloc[0]['Name']}, {s['key'][1]}")
            elif s["kind"] == "attraction":
                df = db.t[(db.t["City"] == s["key"][1]) & ~db.t["Name"].astype(str).isin(used_names(p, "attraction"))]
                if not len(df):
                    return None
                set_field(p, s, f"{df.iloc[0]['Name']}, {s['key'][1]}")
            elif s["kind"] == "accommodation":
                run = next(((st, n) for name, st, n in acc_runs(p) if st <= s["day"] < st + n), None)
                if not run or not replace_acc_run(db, q, p, run[0], run[1], s["key"][1]):
                    return None
            elif s["kind"] == "flight":
                opts = flight_options(db, p, s, q, {s["key"]})
                if lc.get("transportation") != "no flight" and len(opts):
                    set_field(p, s, flight_text(opts.iloc[0]))
                else:
                    t = taxi_text(db, *s["route"], raw=s.get("route_raw"))
                    if not t:
                        return None
                    set_field(p, s, t)
            else:
                return None
        elif kind == "accommodation_rule":
            if not replace_acc_run(db, q, p, info["start"], info["nights"], name_city(info["name"])[1]):
                return None
        elif kind == "cuisine":
            need = q["local_constraint"].get("cuisine") or []
            for c in missing_cuisines(db, q, p):
                rs = [s for s in slots_of(p) if s["kind"] == "restaurant" and s["key"][1] != q["org"]]
                # replace a restaurant that covers none of the requested cuisines first
                rs.sort(key=lambda s: any(x in str((db.rows("restaurant", s["key"]).iloc[0]["Cuisines"]
                                                     if len(db.rows("restaurant", s["key"])) else ""))
                                          for x in need))
                for s in rs:
                    df = db.r[(db.r["City"] == s["key"][1]) & db.r["Cuisines"].astype(str).str.contains(re.escape(c))]
                    df = df[~df["Name"].astype(str).isin(used_names(p, "restaurant"))].sort_values("Average Cost")
                    if len(df):
                        set_field(p, s, f"{df.iloc[0]['Name']}, {s['key'][1]}")
                        break
                else:
                    return None
    for _ in range(12):                                   # budget: greedy cheaper swaps, biggest saving first
        if total_cost(db, p, q) <= q["budget"]:
            break
        best = None
        for name, st, n in acc_runs(p):
            cur = slot_cost(db, {"kind": "accommodation", "key": name_city(name)}, q["people_number"]) * n
            opts = acc_options(db, q, p, name_city(name)[1], n)
            if len(opts) and cur - opts.iloc[0]["_c"] * n > 0:
                save = cur - opts.iloc[0]["_c"] * n
                if not best or save > best[0]:
                    best = (save, "acc", (st, n, name_city(name)[1]))
        for s in slots_of(p):
            if s["kind"] == "restaurant":
                cur = slot_cost(db, s, q["people_number"])
                opts = restaurant_options(db, q, p, s["key"][1])
                if len(opts):
                    save = cur - float(opts.iloc[0]["Average Cost"]) * q["people_number"]
                    if save > 0 and (not best or save > best[0]):
                        best = (save, "rest", (s, f"{opts.iloc[0]['Name']}, {s['key'][1]}"))
            if s["kind"] == "flight":
                cur = slot_cost(db, s, q["people_number"])
                opts = flight_options(db, p, s, q, {s["key"]})
                if len(opts):
                    save = cur - float(opts.iloc[0]["Price"]) * q["people_number"]
                    if save > 0 and (not best or save > best[0]):
                        best = (save, "flight", (s, flight_text(opts.iloc[0])))
        if not best:
            break
        if best[1] == "acc":
            replace_acc_run(db, q, p, *best[2])
        else:
            set_field(p, *best[2])
    return p if not new_violations(db, q, p, base) else None


def peekit(db, q, plan, snapshot, base):
    slots = slots_of(plan)
    changed = [s for s, old in zip(slots, snapshot) if db.version(s) != old]
    if not changed:
        return "KEEP", changed, None
    problems = new_violations(db, q, plan, base)
    if not problems:
        return "REFRESH", changed, None
    fixed = repair(db, q, plan, problems, base)
    return ("REPLAN", changed, fixed) if fixed is not None else ("BLOCK", changed, None)


# ---- ground truth that does not come from PeekIt ----------------------------------------------------------
def install_recorder(db):
    """Record the rows that every boolean lookup on the five database tables returns.
    While REC is a list, each lookup the official evaluator makes is logged."""
    import pandas as pd
    tables = {id(db.f): "flight", id(db.r): "restaurant", id(db.a): "accommodation",
              id(db.t): "attraction", id(db.g): "drive"}
    orig = pd.DataFrame.__getitem__

    def getitem(self, key):
        out = orig(self, key)
        if REC is not None and id(self) in tables and isinstance(out, pd.DataFrame) \
                and isinstance(key, pd.Series) and str(key.dtype) in ("bool", "boolean"):
            REC.append((tables[id(self)], list(out.index)))
        return out

    pd.DataFrame.__getitem__ = getitem


def evaluator_reads(cc, hc, q, plan):
    """Rows the evaluator takes values from (first match of each lookup), and every row it matched."""
    global REC
    REC = []
    try:
        official(cc, hc, q, plan)
        reads = REC
    finally:
        REC = None
    return {(t, idx[0]) for t, idx in reads if idx}, {(t, i) for t, idx in reads for i in idx}


def registry_rows(db, plan):
    out = set()
    for s in slots_of(plan):
        rows = db.rows(s["kind"], s["key"])
        if len(rows):
            out.add((TAG[s["kind"]], rows.index[0]))
    return out


def drive_text(db, mode, o, d, raw):
    rows = db.g[(db.g["origin"] == o) & (db.g["destination"] == d)]
    if not len(rows) or "day" in str(rows.iloc[0]["duration"]) or str(rows.iloc[0]["distance"]) == "nan":
        return None
    r = rows.iloc[0]
    cost = int(km(r["distance"]) * (0.05 if mode == "self-driving" else 1))
    label = "Self-driving" if mode == "self-driving" else "Taxi"
    o, d = raw
    return f"{label}, from {o} to {d}, duration: {r['duration']}, distance: {r['distance']}, cost: {cost}"


def broad_search(cc, hc, db, q, plan, base, limit=40):
    """Second opinion on a BLOCK: try many more fixes than PeekIt's cheapest-first repair.
    Only the official evaluator decides whether a candidate plan is valid. Finding one proves the plan was
    fixable; finding none within the limit proves nothing."""
    lc = q["local_constraint"]
    seeds = []
    for name, st, n in acc_runs(plan):
        city = name_city(name)[1]
        for _, row in acc_options(db, q, plan, city, n).head(12).iterrows():
            p = copy.deepcopy(plan)
            for i in range(st, st + n):
                p[i]["accommodation"] = f"{row['NAME']}, {city}"
            seeds.append(p)
    need = missing_cuisines(db, q, plan)
    for s in slots_of(plan):
        if s["kind"] == "restaurant" and (len(db.rows("restaurant", s["key"])) == 0 or need):
            if s["key"][1] == q["org"] and need:
                continue
            for _, row in restaurant_options(db, q, plan, s["key"][1], need or lc.get("cuisine") or ()).head(6).iterrows():
                p = copy.deepcopy(plan)
                set_field(p, s, f"{row['Name']}, {s['key'][1]}")
                seeds.append(p)
        if s["kind"] == "flight":
            for _, row in flight_options(db, plan, s, q, {s["key"]}).head(8).iterrows():
                p = copy.deepcopy(plan)
                set_field(p, s, flight_text(row))
                seeds.append(p)
            t = drive_text(db, "taxi", *s["route"], s["route_raw"])
            if t:
                p = copy.deepcopy(plan)
                set_field(p, s, t)
                seeds.append(p)
    if lc.get("transportation") != "no self-driving":          # every leg by car (no mixing with flights)
        p, ok = copy.deepcopy(plan), True
        for s in slots_of(plan):
            if s["kind"] in ("flight", "drive"):
                t = drive_text(db, "self-driving", *s["route"], s["route_raw"])
                if not t:
                    ok = False
                    break
                set_field(p, s, t)
        if ok:
            seeds.append(p)
    evals = 0
    for seed in seeds:
        if evals >= limit:
            break
        probs = new_violations(db, q, seed, base)
        cand = seed if not probs else repair(db, q, seed, probs, base)
        if cand is None:
            continue
        evals += 1
        if official(cc, hc, q, cand)[0]:
            return True, evals
    return False, evals


# ---- world changes (applied in place, reverted after each scenario) -------------------------------------
class Patch:
    def __init__(self):
        self.undo = []

    def set(self, df, idx, col, val):
        old = df.at[idx, col]
        if isinstance(old, (int,)) or str(df[col].dtype).startswith("int"):
            val = int(round(val))
        self.undo.append((df, idx, col, old))
        df.at[idx, col] = val

    def revert(self):
        for df, idx, col, old in reversed(self.undo):
            df.at[idx, col] = old
        self.undo.clear()


def priced_targets(db, q, plan):
    """(slot, rows to change, multiplier) for the flight or accommodation run that costs the most."""
    out = []
    for s in slots_of(plan):
        if s["kind"] == "flight":
            rows = db.rows("flight", s["key"])
            if len(rows):
                out.append((float(rows.iloc[0]["Price"]) * q["people_number"], s, [rows.index[0]], q["people_number"], "Price", db.f))
    for name, st, n in acc_runs(plan):
        rows = db.rows("accommodation", name_city(name))
        if len(rows):
            rooms = math.ceil(q["people_number"] / float(rows.iloc[0]["maximum occupancy"]))
            out.append((float(rows.iloc[0]["price"]) * rooms * n, {"kind": "accommodation", "day": st},
                        [rows.index[0]], rooms * n, "price", db.a))
    return max(out, key=lambda x: x[0]) if out else None


def apply_scenario(db, q, plan, name, rng, patch, ctx):
    """Returns a short description, or None when the scenario does not apply to this plan.
    ctx holds what the official evaluator read for this plan ("seen") and its budget slack ("slack"),
    so the changes are chosen without PeekIt's own notion of what the plan uses."""
    slack = ctx["slack"]
    cities = {s["key"][1] for s in slots_of(plan) if s["kind"] in ("restaurant", "accommodation", "attraction")}
    if name == "S0_none":
        return "no change"
    if name == "S1_noise":
        pool = []
        for df, ccol, kind, pcol in ((db.r, "City", "restaurant", "Average Cost"),
                                     (db.a, "city", "accommodation", "price"),
                                     (db.t, "City", "attraction", None)):
            sub = df[df[ccol].isin(cities)]
            for idx in sub.index:
                if (kind, idx) not in ctx["seen"]:          # rows the official evaluator never looked at
                    pool.append((df, idx, ccol, pcol))
        for s in slots_of(plan):
            if s["kind"] == "flight":
                for idx in flight_options(db, plan, s, q, {s["key"]}).index[:5]:
                    if ("flight", idx) not in ctx["seen"]:
                        pool.append((db.f, idx, None, "Price"))
        if not pool:
            return None
        picks = rng.sample(pool, min(10, len(pool)))
        for df, idx, ccol, pcol in picks:
            if pcol and rng.random() < 0.7:
                patch.set(df, idx, pcol, float(df.at[idx, pcol]) * rng.uniform(1.1, 1.5))
            elif ccol:
                patch.set(df, idx, ccol, CLOSED)
            else:
                patch.set(df, idx, "Flight Number", "X" + str(df.at[idx, "Flight Number"]))
        return f"{len(picks)} unrelated rows changed"
    if name in ("S2_price_within_budget", "S3_price_over_budget"):
        tgt = priced_targets(db, q, plan)
        if not tgt:
            return None
        _, s, idxs, mult, col, df = tgt
        if name == "S2_price_within_budget":
            delta = math.floor(0.5 * slack / mult)
            if delta < 1:
                return None
        else:
            delta = math.ceil((slack + 0.1 * q["budget"]) / mult)
        for idx in idxs:
            patch.set(df, idx, col, float(df.at[idx, col]) + delta)
        return f"{s['kind']} price +{delta}"
    if name == "S4_min_nights_up":
        for nm, st, n in acc_runs(plan):
            rows = db.rows("accommodation", name_city(nm))
            if len(rows) == 1:                       # unambiguous rows only (the evaluator checks only those)
                patch.set(db.a, rows.index[0], "minimum nights", float(n + 1))
                return f"minimum nights -> {n + 1} (stay {n})"
        return None
    if name == "S5_restaurant_closed":
        rs = [s for s in slots_of(plan) if s["kind"] == "restaurant" and s["key"][1] != q["org"]]
        if not rs:
            return None
        rows = db.rows("restaurant", rs[0]["key"])
        for idx in rows.index:
            patch.set(db.r, idx, "City", CLOSED)
        return f"restaurant closed ({len(rows)} rows)"
    if name == "S6_flight_cancelled":
        fs = [s for s in slots_of(plan) if s["kind"] == "flight"]
        if not fs:
            return None
        for idx in db.rows("flight", fs[0]["key"]).index:
            patch.set(db.f, idx, "Flight Number", "X" + str(db.f.at[idx, "Flight Number"]))
        return "flight cancelled"
    if name == "S7_rule_attribute_changed":
        lc, runs = q["local_constraint"], acc_runs(plan)
        if lc.get("house rule") and runs:
            rows = db.rows("accommodation", name_city(runs[0][0]))
            if len(rows):
                idx = rows.index[0]
                old = str(db.a.at[idx, "house_rules"])
                patch.set(db.a, idx, "house_rules", (old + " & " if old and old != "nan" else "") + f"No {lc['house rule']}")
                return f"house rule: No {lc['house rule']} added"
        if lc.get("room type") and runs:
            bad = {"entire room": "Private room", "private room": "Entire home/apt",
                   "shared room": "Private room", "not shared room": "Shared room"}[lc["room type"]]
            rows = db.rows("accommodation", name_city(runs[0][0]))
            if len(rows):
                patch.set(db.a, rows.index[0], "room type", bad)
                return f"room type -> {bad}"
        if lc.get("cuisine"):
            c, hit = lc["cuisine"][0], 0
            for s in slots_of(plan):
                if s["kind"] == "restaurant" and s["key"][1] != q["org"]:
                    rows = db.rows("restaurant", s["key"])
                    if len(rows) and c in str(rows.iloc[0]["Cuisines"]):
                        idx = rows.index[0]
                        rest = [x for x in str(db.r.at[idx, "Cuisines"]).split(", ") if c not in x]
                        patch.set(db.r, idx, "Cuisines", ", ".join(rest) or "Cafe")
                        hit += 1
            if hit:
                return f"cuisine {c} removed from {hit} restaurants"
        return None
    raise ValueError(name)


# ---- token cost of the two ways to re-check -------------------------------------------------------------
def message(db, q, verdict, changed, fixed, plan):
    lines = [f"PeekIt: checked {len(slots_of(plan))} items the plan uses; changed {len(changed)}; verdict {verdict}"]
    for s in changed:
        lines.append(f"- {s['kind']} {s['key']}: now {db.version(s)}")
    if verdict == "REPLAN" and fixed is not None:
        for a, b in zip(plan, fixed):
            for k in a:
                if a[k] != b[k]:
                    lines.append(f"- day {a.get('days')} {k}: {a[k]} -> {b[k]}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tp-root", required=True)
    ap.add_argument("--train-csv", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--check-costs", action="store_true", help="compare our plan cost with the evaluator's and exit")
    ap.add_argument("--queries", help="comma list of query numbers to run (smoke test); default all")
    a = ap.parse_args()
    only = {int(x) for x in a.queries.split(",")} if a.queries else None
    import tiktoken
    enc = tiktoken.get_encoding("cl100k_base")
    tok = lambda s: len(enc.encode(s, disallowed_special=()))
    csv.field_size_limit(10**9)
    rows = list(csv.DictReader(open(a.train_csv, newline="", encoding="utf-8")))
    cc, hc = load_evaluator(os.path.expanduser(a.tp_root))
    db = DB(cc)
    install_recorder(db)
    os.makedirs(a.out, exist_ok=True)
    out_rows, excluded = [], []
    for qi, row in enumerate(rows):
        if only is not None and qi not in only:
            continue
        parts = ast.literal_eval(row["annotated_plan"])
        q = next(p for p in parts if isinstance(p, dict))
        q.setdefault("level", row["level"])
        if isinstance(q.get("local_constraint"), str):
            q["local_constraint"] = ast.literal_eval(q["local_constraint"])
        plan = [d for d in next(p for p in parts if isinstance(p, list)) if isinstance(d, dict) and "days" in d]
        if a.check_costs:
            ours, theirs = total_cost(db, plan, q), hc.get_total_cost(q, plan)
            if abs(ours - theirs) > 1e-6:
                print(f"query {qi} days {q['days']} people {q['people_number']}: ours {ours} vs evaluator {theirs}")
                for s in slots_of(plan):
                    print(f"   day {s['day']} {s['kind']:13} {str(s['key'])[:60]:60} {slot_cost(db, s, q['people_number'])}")
                for d in plan:
                    print("   ", {k: d[k] for k in ('days', 'current_city', 'transportation', 'accommodation')})
            continue
        ok, failed = official(cc, hc, q, plan)
        if not ok:
            excluded.append((qi, failed))
            continue
        snapshot = [db.version(s) for s in slots_of(plan)]
        base = {desc(v) for v in violations(db, q, plan)}
        ref_tokens = tok(row["reference_information"])
        gt_value, gt_seen = evaluator_reads(cc, hc, q, plan)
        reg = registry_rows(db, plan)
        dep_recall = len(reg & gt_value) / len(gt_value) if gt_value else 1.0
        dep_precision = len(reg & gt_value) / len(reg) if reg else 1.0
        ctx = {"seen": gt_seen, "slack": q["budget"] - hc.get_total_cost(q, plan)}
        for name in SCENARIOS:
            patch = Patch()
            rng = random.Random(a.seed * 1000 + qi)
            try:
                change = apply_scenario(db, q, plan, name, rng, patch, ctx)
                if change is None:
                    continue
                old_ok, old_failed = official(cc, hc, q, plan)
                verdict, changed, fixed = peekit(db, q, plan, snapshot, base)
                fixed_ok = official(cc, hc, q, fixed)[0] if fixed is not None else None
                fixable, evals = broad_search(cc, hc, db, q, plan, base) if verdict == "BLOCK" else (None, 0)
                out_rows.append({
                    "query": qi, "level": q["level"], "days": q["days"], "people": q["people_number"],
                    "budget": q["budget"], "scenario": name, "change": change, "intended": INTENDED[name],
                    "official_old_pass": old_ok, "official_failed": "|".join(old_failed),
                    "peekit": verdict, "repaired_official_pass": fixed_ok, "items_checked": len(snapshot),
                    "dep_recall": round(dep_recall, 4), "dep_precision": round(dep_precision, 4),
                    "block_fixable_by_search": fixable, "search_evals": evals,
                    "reread_all_tokens": ref_tokens,
                    "peekit_tokens": tok(message(db, q, verdict, changed, fixed, plan))})
            finally:
                patch.revert()
        assert [db.version(s) for s in slots_of(plan)] == snapshot, "world not restored"
    if a.check_costs:
        return
    path = os.path.join(a.out, "pilot_shift.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0]))
        w.writeheader()
        w.writerows(out_rows)
    summarize(rows, excluded, out_rows, path)


def summarize(rows, excluded, out, path):
    print(f"human plans: {len(rows)}; pass the official evaluator unchanged: {len(rows) - len(excluded)}")
    for qi, failed in excluded:
        print(f"  excluded query {qi}: {failed}")
    print(f"\n{'scenario':26} {'n':>3} {'old plan passes':>16}  PeekIt verdicts                    agree  repaired pass")
    for name in SCENARIOS:
        sub = [r for r in out if r["scenario"] == name]
        if not sub:
            continue
        old = sum(r["official_old_pass"] for r in sub)
        verdicts = Counter(r["peekit"] for r in sub)
        agree = sum((r["peekit"] in ("KEEP", "REFRESH")) == r["official_old_pass"] for r in sub)
        rep = [r for r in sub if r["peekit"] == "REPLAN"]
        rp = sum(bool(r["repaired_official_pass"]) for r in rep)
        vs = ", ".join(f"{k} {v}" for k, v in sorted(verdicts.items()))
        print(f"{name:26} {len(sub):>3} {old:>9}/{len(sub):<6}  {vs:34} {agree:>2}/{len(sub):<3} "
              + (f"{rp}/{len(rep)}" if rep else "-"))
    cm = Counter((r["peekit"] in ("KEEP", "REFRESH"), r["official_old_pass"]) for r in out)
    print("\nPeekIt says still valid vs official evaluator passes the old plan:")
    print(f"  valid & passes {cm[(True, True)]} | valid & fails {cm[(True, False)]} (missed) | "
          f"broken & passes {cm[(False, True)]} (false alarm) | broken & fails {cm[(False, False)]}")
    fails = Counter(f for r in out if not r["official_old_pass"] for f in r["official_failed"].split("|") if f)
    print("  constraints the old plan failed:", dict(fails.most_common()))
    per_q = {r["query"]: (r["dep_recall"], r["dep_precision"]) for r in out}
    rec = [v[0] for v in per_q.values()]
    pre = [v[1] for v in per_q.values()]
    print(f"\nrows PeekIt registered vs rows the official evaluator took values from ({len(per_q)} plans):")
    print(f"  recall mean {sum(rec) / len(rec):.3f}, min {min(rec):.3f}; precision mean {sum(pre) / len(pre):.3f}, min {min(pre):.3f}")
    blocks = [r for r in out if r["peekit"] == "BLOCK"]
    fx = [r for r in blocks if r["block_fixable_by_search"]]
    print(f"BLOCK {len(blocks)}: a wider search found a fix the official evaluator accepts for {len(fx)} "
          f"(by scenario {dict(Counter(r['scenario'] for r in fx))}); none found for {len(blocks) - len(fx)}")
    print("\ntokens to re-check (cl100k): re-read all reference info vs PeekIt message")
    by = defaultdict(list)
    for r in out:
        by[r["peekit"]].append(r)
    allr = [r["reread_all_tokens"] for r in out]
    print(f"  all rows: re-read {sum(allr) / len(allr):,.0f} vs PeekIt {sum(r['peekit_tokens'] for r in out) / len(out):,.0f}")
    for k in ("KEEP", "REFRESH", "REPLAN", "BLOCK"):
        if by[k]:
            print(f"  {k:7}: n {len(by[k]):3}, PeekIt message {sum(r['peekit_tokens'] for r in by[k]) / len(by[k]):,.0f} tokens")
    print(f"  items checked per plan: {sum(r['items_checked'] for r in out) / len(out):.1f}")
    print(f"\nwrote {path}")


if __name__ == "__main__":
    main()
