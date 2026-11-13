#!/usr/bin/env python3
"""Was each BLOCK right? Re-check the pilot's BLOCK rows with the official TravelPlanner evaluator only.

pilot_shift.py said BLOCK in 31 rows. In 28 of them its wider search never reached the official evaluator,
because PeekIt's own rule checks rejected every candidate first, so "stopping was correct" rested on PeekIt.
This script asks again without PeekIt: it rebuilds each changed world exactly as the pilot did, makes repair
candidates straight from the TravelPlanner database, and grades every candidate with the official evaluator
(eval.py's pass rule) on the changed data. A case is repairable if any candidate passes.

    ~/projects/TravelPlanner/.venv/bin/python -I research/travelplanner/verify_block.py \
        --tp-root ~/projects/TravelPlanner --train-csv <TravelPlanner train.csv>

Candidates
  A plan is a list of decisions: each transport leg, each meal, each attraction and each stay (a run of
  consecutive nights at one place), plus the ground mode of the whole trip. Alternatives come from the database
  of the changed world:
    meal / attraction / stay   every other restaurant / attraction / accommodation name in the same city
                               (a new stay re-books all of its nights at the new place)
    transport leg              every other flight on the same route and date, taxi, self-driving
    trip mode                  every leg by self-driving, or every leg by taxi (when that changes two or more
                               legs). The evaluator forbids self-driving next to a flight or a taxi, so driving
                               instead can only be done for all legs at once; it pairs only with meals,
                               attractions and stays.
  single        one decision changed (any decision)
  touched_pair  the decision the world change touched plus one other decision, or the touched stay split in two
  wide_pair     two decisions changed, neither of them the touched one, or another stay split in two. With
                --wide auto (default) all of them are graded when the old plan failed a constraint that a change
                elsewhere can fix (the budget); when every failed constraint is read from the touched decision
                alone, a plan that keeps it fails again, so only --wide-sample of them are graded as a check.
                --wide full grades all of them everywhere (about 2.3M plans, roughly 2 hours on 8 cores).
  repairable    yes if any candidate passes; no if every candidate in scope (single, touched_pair, and wide_pair
                where all are graded) was graded and none passed; undecided otherwise.
  other_date    side check, never part of the verdict: a touched flight leg replaced by a flight on the same route
                on another date. The evaluator does not check flight dates, so it may pass these, but the trip
                dates are fixed by the query: this shows how much the S6 verdicts rest on the same-date rule.
  Nothing is filtered before grading. Rows the world change deleted are not offered (a cancelled flight is
  renamed "X...", a closed restaurant moves to the city "__closed__"): they do not exist in the changed world.
  Nor are taxi/self-driving options whose distance row is empty (the benchmark's tool says "No valid
  information" for them, and the evaluator raises TypeError on them under pandas 3).

From pilot_shift.py (imported read-only, sha256 checked) only load_evaluator, DB, Patch and apply_scenario are
used, so the changed world is the pilot's own. PeekIt's slots, rule checks, repair and search are not used.

Speed: every database lookup the evaluator makes includes an equality on a city, a flight number (unique in the
data) or an origin and destination. So each case is graded on tables cut to the cities and flight numbers that
its plans can name: the lookups return the same rows in the same order. --audit re-grades the old plan, the
passing examples and a random sample on the full tables and reports any difference.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import csv
import hashlib
import importlib.util
import multiprocessing as mp
import os
import random
import re
import sys
import time
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
PILOT = os.path.join(HERE, "pilot_shift.py")
FROZEN = "7a498b1d1bae"                        # sha256 prefix of the frozen pilot
LEVELS = ("single", "touched_pair", "wide_pair", "other_date")
SCOPE = LEVELS[:3]                             # other_date is a side check, never part of the verdict
PLACES = {"meal": ("restaurant", "Name", "City"), "attraction": ("attraction", "Name", "City"),
          "stay": ("accommodation", "NAME", "city")}
G = {}                                         # loaded once in the parent, inherited by the forked workers


# ---- setup ------------------------------------------------------------------------------------------------
def load_pilot():
    sha = hashlib.sha256(open(PILOT, "rb").read()).hexdigest()
    if not sha.startswith(FROZEN):
        sys.exit(f"pilot_shift.py is not the frozen version (sha256 {sha[:12]}, expected {FROZEN})")
    spec = importlib.util.spec_from_file_location("pilot_shift_frozen", PILOT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, sha


def read_queries(path):
    """Same parsing as pilot_shift.main: the query dict and the human plan of every train row."""
    csv.field_size_limit(10**9)
    out = []
    for row in csv.DictReader(open(path, newline="", encoding="utf-8")):
        parts = ast.literal_eval(row["annotated_plan"])
        q = next(p for p in parts if isinstance(p, dict))
        q.setdefault("level", row["level"])
        if isinstance(q.get("local_constraint"), str):
            q["local_constraint"] = ast.literal_eval(q["local_constraint"])
        plan = [d for d in next(p for p in parts if isinstance(p, list)) if isinstance(d, dict) and "days" in d]
        out.append((q, plan))
    return out


def live(name):
    """The table the evaluator reads right now (full, or cut for one case)."""
    cc = G["cc"]
    return {"flight": cc.flight, "restaurant": cc.restaurants, "accommodation": cc.accommodation,
            "attraction": cc.attractions, "drive": cc.googleDistanceMatrix}[name].data


def install(tables):
    cc = G["cc"]
    cc.flight.data, cc.restaurants.data, cc.accommodation.data = tables["flight"], tables["restaurant"], tables["accommodation"]
    cc.attractions.data, cc.googleDistanceMatrix.data = tables["attraction"], tables["drive"]


def fingerprint(tables):
    import pandas as pd
    return {k: int(pd.util.hash_pandas_object(v, index=True).sum()) for k, v in tables.items()}


# ---- the official pass rule ---------------------------------------------------------------------------------
def grade(q, plan):
    """eval.py's final pass rule: every commonsense constraint and every hard constraint passes (None = not
    applicable); hard constraints are graded only when is_not_absent and is_valid_information_in_sandbox pass."""
    cs = G["cc"].evaluation(q, plan)
    failed = [k for k, v in cs.items() if v[0] is not None and not v[0]]
    if not (cs["is_not_absent"][0] and cs["is_valid_information_in_sandbox"][0]):
        return False, tuple(failed + ["(hard not evaluated)"])
    hard = G["hc"].evaluation(q, plan)
    failed += [k for k, v in hard.items() if v[0] is not None and v[0] == False]  # noqa: E712, as in eval.py
    return not failed, tuple(failed)


# ---- decisions of a plan and their alternatives (read with the evaluator's own parsers) ------------------
def decisions(q, plan):
    out, n = [], min(q["days"], len(plan))
    for i in range(n):
        d = plan[i]
        t = d.get("transportation")
        if t and t != "-":
            out.append({"kind": "transport", "days": (i,), "text": t})
        for meal in ("breakfast", "lunch", "dinner"):
            v = d.get(meal)
            if v and v != "-":
                out.append({"kind": "meal", "days": (i,), "field": meal, "text": v})
        a = d.get("attraction")
        if a and a != "-":
            for j, part in enumerate(a.split(";")[:-1]):        # the evaluator reads split(";")[:-1]
                out.append({"kind": "attraction", "days": (i,), "idx": j, "text": part})
    i = 0
    while i < n:                                                 # runs of equal accommodation, as the evaluator counts nights
        v, j = plan[i].get("accommodation"), i
        while j + 1 < n and plan[j + 1].get("accommodation") == v:
            j += 1
        if v and v not in ("-", ""):
            out.append({"kind": "stay", "days": tuple(range(i, j + 1)), "text": v})
        i = j + 1
    legs = [k for k, dec in enumerate(out) if dec["kind"] == "transport"]
    if len(legs) >= 2:
        # the evaluator forbids self-driving next to a flight or a taxi, so "drive instead" can only be done for
        # every leg at once: the ground mode of the whole trip counts as one decision
        out.append({"kind": "mode", "days": tuple(out[k]["days"][0] for k in legs), "legs": legs,
                    "text": " / ".join(out[k]["text"].split(",")[0] for k in legs)})
    return out


def route(plan, dec):
    o, d = G["from_to"](dec["text"])
    if o is None or d is None:
        o, d = G["from_to"](plan[dec["days"][0]]["current_city"])
    return o, d


def flight_no(text):
    return text.split("Flight Number: ")[1].split(",")[0] if "flight number" in text.lower() else None


def rows_used(plan, dec):
    """Rows the evaluator's lookup for this decision matches (to see which decision a world change touched)."""
    bp, name_city = G["before_paren"], G["name_city"]
    if dec["kind"] == "mode":
        return set()
    if dec["kind"] == "transport":
        fn = flight_no(dec["text"])
        if fn is not None:
            f = live("flight")
            return {("flight", i) for i in f.index[f["Flight Number"] == fn]}
        o, d = route(plan, dec)
        if o is None or d is None:
            return set()
        g = live("drive")
        return {("drive", i) for i in g.index[(g["origin"] == bp(o)) & (g["destination"] == bp(d))]}
    name, city = name_city(dec["text"])
    tname, ncol, ccol = PLACES[dec["kind"]]
    df = live(tname)
    m = df[ncol].astype(str).str.contains(re.escape(name)) & (df[ccol] == city)
    return {(tname, i) for i in df.index[m]}


def road_cost(dist, rate):
    try:
        return int(float(str(dist).replace("km", "").replace(",", "").strip()) * rate)
    except ValueError:
        return "n/a"


def drive_text(label, rate, o_raw, d_raw, count=False):
    """Taxi / self-driving text for a leg, or None when the database has no usable distance row for it."""
    bp = G["before_paren"]
    g = live("drive")
    g = g[(g["origin"] == bp(o_raw)) & (g["destination"] == bp(d_raw))]
    if not len(g):
        return None
    dur, dist = g.iloc[0]["duration"], g.iloc[0]["distance"]
    if not isinstance(dur, str) or not isinstance(dist, str):
        # empty distance row: the benchmark's DistanceMatrix tool answers "No valid information",
        # and the evaluator raises TypeError on it under pandas 3 ('day' in nan)
        G["no_data"] += count
        return None
    return f"{label}, from {o_raw} to {d_raw}, duration: {dur}, distance: {dist}, cost: {road_cost(dist, rate)}"


def alternatives(q, plan, dec, decs):
    """Every other value the database offers for this decision in the current (changed) world, as plan text."""
    bp, name_city = G["before_paren"], G["name_city"]
    cur = dec["text"]
    if dec["kind"] == "mode":                                   # every leg by self-driving, or every leg by taxi
        out = []
        for label, rate in (("Self-driving", 0.05), ("Taxi", 1.0)):
            texts, changed = [], 0
            for k in dec["legs"]:
                leg = decs[k]
                if label.lower() in leg["text"].lower():
                    texts.append(leg["text"])
                    continue
                t = drive_text(label, rate, *route(plan, leg)) if None not in route(plan, leg) else None
                if t is None:
                    break
                texts.append(t)
                changed += 1
            if len(texts) == len(dec["legs"]) and changed >= 2:   # one changed leg is already a per-leg candidate
                out.append(tuple(texts))
        return out
    if dec["kind"] == "transport":
        o_raw, d_raw = route(plan, dec)
        if o_raw is None or d_raw is None:
            return []
        o, d, i = bp(o_raw), bp(d_raw), dec["days"][0]
        date = q["date"][i] if i < len(q["date"]) else None
        out, f = [], live("flight")
        f = f[(f["OriginCityName"] == o) & (f["DestCityName"] == d) & (f["FlightDate"] == date)]
        for fn, dep, arr in zip(f["Flight Number"].astype(str), f["DepTime"], f["ArrTime"]):
            if fn.startswith("X") or fn == flight_no(cur):       # "X..." = cancelled in this world
                continue
            out.append(f"Flight Number: {fn}, from {o_raw} to {d_raw}, Departure Time: {dep}, Arrival Time: {arr}")
        for label, rate in (("Taxi", 1.0), ("Self-driving", 0.05)):
            t = drive_text(label, rate, o_raw, d_raw, count=True) if label.lower() not in cur.lower() else None
            if t is not None:
                out.append(t)
        return out
    if "," not in cur:
        return []
    name, city = name_city(cur)
    suffix = cur.rsplit(",", 1)[1].strip()                      # keep the plan's own city spelling
    tname, ncol, ccol = PLACES[dec["kind"]]
    df = live(tname)
    seen, out = set(), []
    for nm in df.loc[df[ccol] == city, ncol]:
        if isinstance(nm, str) and nm.strip() and nm.strip() != name and nm not in seen:
            seen.add(nm)
            out.append(f"{nm}, {suffix}")
    return out


def other_date_flights(q, plan, dec):
    """Flights on the same route on any other date. The evaluator checks a flight's number, origin and
    destination but not its date, so these would pass its sandbox check; they are not the same trip."""
    bp = G["before_paren"]
    o_raw, d_raw = route(plan, dec)
    if o_raw is None or d_raw is None:
        return []
    i = dec["days"][0]
    f = live("flight")
    f = f[(f["OriginCityName"] == bp(o_raw)) & (f["DestCityName"] == bp(d_raw)) & (f["FlightDate"] != q["date"][i])]
    return [f"Flight Number: {fn}, from {o_raw} to {d_raw}, Departure Time: {dep}, Arrival Time: {arr}"
            for fn, dep, arr in zip(f["Flight Number"].astype(str), f["DepTime"], f["ArrTime"]) if not fn.startswith("X")]


def lookup_keys(q, plan, texts):
    """Every city and flight number an evaluator lookup can use for this plan and its candidates."""
    bp, name_city, from_to = G["before_paren"], G["name_city"], G["from_to"]
    cities, flights = {q["org"]}, set()
    for d in plan:
        a, b = from_to(d["current_city"])
        cities |= {bp(x) for x in (a, b) if x is not None} | {bp(d["current_city"])}
    for t in texts:
        if not isinstance(t, str) or t in ("", "-"):
            continue
        a, b = from_to(t)
        cities |= {bp(x) for x in (a, b) if x is not None}
        if flight_no(t) is not None:
            flights.add(flight_no(t))
        cities.add(name_city(t)[1])
    return cities, flights


def cut_tables(cities, flights):
    db = G["db"]
    return {"flight": db.f[db.f["Flight Number"].isin(flights)].copy(),
            "restaurant": db.r[db.r["City"].isin(cities)].copy(),
            "accommodation": db.a[db.a["city"].isin(cities)].copy(),
            "attraction": db.t[db.t["City"].isin(cities)].copy(),
            "drive": db.g[db.g["origin"].isin(cities) & db.g["destination"].isin(cities)].copy()}


# ---- one case: the changed world, its decisions and alternatives ---------------------------------------------
def build_case(ps, qi, q, plan, prow):
    db, hc = G["db"], G["hc"]
    tag = {id(db.f): "flight", id(db.r): "restaurant", id(db.a): "accommodation", id(db.t): "attraction",
           id(db.g): "drive"}
    assert prow["scenario"] != "S1_noise", "S1 needs the evaluator's read set; it never ends in BLOCK"
    assert (str(q["level"]), int(q["days"]), int(q["people_number"]), int(q["budget"])) == \
        (prow["level"], int(prow["days"]), int(prow["people"]), int(prow["budget"])), qi
    decs = decisions(q, plan)
    for dec in decs:
        dec["rows"] = rows_used(plan, dec)                     # original world
    ctx = {"seen": set(), "slack": q["budget"] - hc.get_total_cost(q, plan)}   # "seen" is read only by S1
    patch = ps.Patch()
    try:
        change = ps.apply_scenario(db, q, plan, prow["scenario"], random.Random(G["seed"] * 1000 + qi), patch, ctx)
        assert change == prow["change"], (qi, prow["scenario"], change, prow["change"])
        changed = {(tag[id(df)], idx) for df, idx, col, old in patch.undo}
        touched = [k for k, dec in enumerate(decs) if dec["rows"] & changed]
        assert touched, (qi, prow["scenario"], "no decision uses the changed rows")
        G["no_data"] = 0
        alts = [alternatives(q, plan, dec, decs) for dec in decs]
        no_data = G["no_data"]
        other = [(t, x) for t in touched if decs[t]["kind"] == "transport" for x in other_date_flights(q, plan, decs[t])]
        old_ok, old_failed = grade(q, plan)
        assert not old_ok and "|".join(old_failed) == prow["official_failed"], (qi, prow["scenario"], old_failed)
        texts = [dec["text"] for dec in decs if dec["kind"] != "mode"] + \
            [x for a in alts for t in a for x in (t if isinstance(t, tuple) else (t,))] + [x for _, x in other]
        cut = cut_tables(*lookup_keys(q, plan, texts))
        cols = sorted({f"{tag[id(df)]}.{col}" for df, idx, col, old in patch.undo})
    finally:
        patch.revert()
    for dec in decs:
        del dec["rows"]
    case = {"qi": qi, "q": q, "plan": plan, "scenario": prow["scenario"], "change": change, "ctx": ctx,
            "decs": decs, "touched": touched, "alts": alts, "cut": cut, "old_failed": old_failed,
            "changed_cols": cols, "pilot": prow, "no_data": no_data, "other_date": other}
    case["wide_full"] = needs_full_wide(case)
    return case


LOCAL = {"is_valid_information_in_sandbox", "(hard not evaluated)", "valid_room_rule", "valid_room_type",
         "is_valid_accommodation"}


def needs_full_wide(case):
    """A wide pair keeps the touched decision as it is. If every constraint the old plan failed is read from the
    touched decision alone (its row exists, its house rule, its room type, its run of nights), such a plan fails
    that constraint again, so a sample of wide pairs is enough as a check. Otherwise (budget, cuisine, repeats,
    ...) a change anywhere may fix the plan and every wide pair is graded."""
    if not set(case["old_failed"]) <= LOCAL:
        return True
    name_city = G["name_city"]
    for t in case["touched"]:
        dec = case["decs"][t]
        if dec["kind"] != "stay":
            continue
        city = name_city(dec["text"])[1]
        for o in case["decs"]:                       # a neighbouring stay in the same city could lengthen the run
            if o is not dec and o["kind"] == "stay" and name_city(o["text"])[1] == city and \
                    (o["days"][-1] + 1 == dec["days"][0] or dec["days"][-1] + 1 == o["days"][0]):
                return True
    return False


# ---- candidates: tuples of edits. (u, a) = decision u takes alternative a; (u, "split", k, a1, a2) = the first
#      k nights of stay u go to a1 and the rest to a2 (-1 = keep the current place) ----------------------------
def splits(case, u):
    dec, n = case["decs"][u], len(case["alts"][u])
    if dec["kind"] != "stay":
        return []
    return [((u, "split", k, a1, a2),) for k in range(1, len(dec["days"]))
            for a1 in range(-1, n) for a2 in range(-1, n) if a1 != a2]


def pair_plan(case):
    """Which decisions are 'hot' (the touched ones, and the trip mode when a touched decision is a transport leg,
    since switching the mode changes that leg), and which decision pairs each level combines. The trip mode only
    pairs with meals, attractions and stays: it already sets every leg."""
    decs, T = case["decs"], set(case["touched"])
    leg_touched = any(decs[t]["kind"] == "transport" for t in T)
    hot = sorted(T | {k for k, d in enumerate(decs) if d["kind"] == "mode" and leg_touched})
    ok = lambda u, v: not ("mode" in (decs[u]["kind"], decs[v]["kind"])
                           and {decs[u]["kind"], decs[v]["kind"]} <= {"mode", "transport"})
    touched = [(t, u) for t in hot for u in range(len(decs)) if u != t and not (u in hot and u < t) and ok(t, u)]
    rest = [u for u in range(len(decs)) if u not in hot]
    wide = [(u, v) for i, u in enumerate(rest) for v in rest[i + 1:] if ok(u, v)]
    return hot, touched, rest, wide


def pairs(case, u, v):
    alts = case["alts"]
    return [((u, a), (v, b)) for a in range(len(alts[u])) for b in range(len(alts[v]))]


def candidates(ci, level):
    key = (ci, level)
    if G.get("cand_key") != key:
        case, n = G["cases"][ci], len(G["cases"][ci]["decs"])
        hot, touched, rest, wide = pair_plan(case)
        if level == "single":
            out = [((u, a),) for u in range(n) for a in range(len(case["alts"][u]))]
        elif level == "touched_pair":
            out = [c for t in hot for c in splits(case, t)] + [c for t, u in touched for c in pairs(case, t, u)]
        elif level == "other_date":
            out = [((t, "other_date", j),) for j, (t, _) in enumerate(case["other_date"])]
        else:
            out = [c for u in rest for c in splits(case, u)] + [c for u, v in wide for c in pairs(case, u, v)]
            cap = 0 if case["wide_full"] or G["wide"] == "full" else G["wide_sample"]
            if cap and len(out) > cap:                          # seeded sample, kept in enumeration order
                keep = sorted(random.Random(G["seed"] * 1000 + ci).sample(range(len(out)), cap))
                out = [out[i] for i in keep]
        G["cand_key"], G["cand"] = key, out
    return G["cand"]


def put(p, dec, text, days):
    k = dec["kind"]
    if k == "transport":
        p[days[0]]["transportation"] = text
    elif k == "meal":
        p[days[0]][dec["field"]] = text
    elif k == "mode":
        for day, t in zip(dec["days"], text):
            p[day]["transportation"] = t
    elif k == "attraction":
        parts = p[days[0]]["attraction"].split(";")
        parts[dec["idx"]] = text
        p[days[0]]["attraction"] = ";".join(parts)
    else:
        for i in days:
            p[i]["accommodation"] = text


def build(case, edits):
    p = [dict(d) for d in case["plan"]]
    for e in edits:
        dec, alts = case["decs"][e[0]], case["alts"][e[0]]
        if len(e) == 2:
            put(p, dec, alts[e[1]], dec["days"])
        elif e[1] == "other_date":
            put(p, dec, case["other_date"][e[2]][1], dec["days"])
        else:
            _, _, k, a1, a2 = e
            put(p, dec, dec["text"] if a1 < 0 else alts[a1], dec["days"][:k])
            put(p, dec, dec["text"] if a2 < 0 else alts[a2], dec["days"][k:])
    return p


# ---- readable descriptions (looked up the way the evaluator does: name substring in the city, first row) -----
def dec_label(dec):
    if dec["kind"] == "mode":
        return "every leg"
    days = dec["days"]
    span = f"day {days[0] + 1}" if len(days) == 1 else f"days {days[0] + 1}-{days[-1] + 1}"
    return f"{dec['kind'] if dec['kind'] != 'meal' else dec['field']} {span}"


def place_info(kind, text):
    name, city = G["name_city"](text)
    tname, ncol, ccol = PLACES[kind]
    df = live(tname)
    rows = df[df[ncol].astype(str).str.contains(re.escape(name)) & (df[ccol] == city)]
    if not len(rows):
        return f"'{name}' (not in data)"
    r, extra = rows.iloc[0], f"; name matches {len(rows)} rows, first row graded" if len(rows) > 1 else ""
    if kind == "stay":
        return (f"'{name}' (${r['price']:.0f}/night, {r['room type']}, min {r['minimum nights']:.0f} nights, "
                f"max {r['maximum occupancy']} people, rules: {r['house_rules']}{extra})")
    if kind == "meal":
        return f"'{name}' (${r['Average Cost']}, {r['Cuisines']}{extra})"
    return f"'{name}'"


def text_info(dec, text):
    if dec["kind"] == "mode":
        return "by " + next(t.split(",")[0] for t, cur in zip(text, (dec["text"].split(" / "))) if t.split(",")[0] != cur)
    if dec["kind"] != "transport":
        return place_info(dec["kind"], text)
    fn = flight_no(text)
    if fn is not None:
        f = live("flight")
        r = f[f["Flight Number"] == fn]
        return (f"flight {fn} ({r.iloc[0]['FlightDate']} {r.iloc[0]['DepTime']}-{r.iloc[0]['ArrTime']}, "
                f"${r.iloc[0]['Price']})") if len(r) else f"flight {fn}"
    return text.split(", duration")[0].replace(", from", " from")


def describe(case, edits):
    out = []
    for e in edits:
        dec, alts = case["decs"][e[0]], case["alts"][e[0]]
        if len(e) == 2:
            out.append(f"{dec_label(dec)} -> {text_info(dec, alts[e[1]])}")
        elif e[1] == "other_date":
            out.append(f"{dec_label(dec)} -> {text_info(dec, case['other_date'][e[2]][1])}")
        else:
            _, _, k, a1, a2 = e
            first = "keep" if a1 < 0 else text_info(dec, alts[a1])
            second = "keep" if a2 < 0 else text_info(dec, alts[a2])
            out.append(f"{dec_label(dec)} split: first {k} night(s) {first}, rest {second}")
    return " + ".join(out)


# ---- workers --------------------------------------------------------------------------------------------------
def safe_grade(q, plan):
    try:
        return grade(q, plan)
    except Exception as e:
        return None, (f"error: {e!r}"[:160],)


def run_chunk(task):
    ci, level, lo, hi = task
    case = G["cases"][ci]
    if G.get("installed") != ci:
        install(case["cut"])
        G["installed"] = ci
    cands = candidates(ci, level)
    n_pass, n_mode, fails, examples, errors, t0 = 0, 0, Counter(), [], [], time.time()
    with contextlib.redirect_stdout(G["devnull"]):           # the evaluator prints parse warnings
        for j in range(lo, hi):
            try:
                ok, failed = grade(case["q"], build(case, cands[j]))
            except Exception as e:                              # not graded: counts against "decided"
                errors.append((j, repr(e)[:160]))
                continue
            if ok:
                n_pass += 1
                n_mode += any(case["decs"][e[0]]["kind"] == "mode" for e in cands[j])
                if len(examples) < 2:
                    examples.append((j, describe(case, cands[j])))
            else:
                fails[failed] += 1
    return ci, level, hi - lo, n_pass, n_mode, examples, fails, errors, time.time() - t0


def run_audit(task):
    """Grade the old plan and some candidates on the full tables of the changed world and on the cut tables."""
    ci, picks = task
    case, ps = G["cases"][ci], G["ps"]
    q, plan = case["q"], case["plan"]
    install(G["full"])
    G["installed"] = None
    patch = ps.Patch()
    try:
        ps.apply_scenario(G["db"], q, plan, case["scenario"], random.Random(G["seed"] * 1000 + case["qi"]), patch,
                          dict(case["ctx"]))
        plans = [("old plan", plan)] + [(f"{lvl}#{j}", build(case, candidates(ci, lvl)[j])) for lvl, j in picks]
        with contextlib.redirect_stdout(G["devnull"]):
            full = [safe_grade(q, p) for _, p in plans]
            install(case["cut"])
            cut = [safe_grade(q, p) for _, p in plans]
    finally:
        install(G["full"])
        patch.revert()
    diff = [(name, f, c) for (name, _), f, c in zip(plans, full, cut) if f != c]
    passed_full = [name for (name, _), f in zip(plans, full) if f[0]]
    return ci, len(plans), diff, passed_full


# ---- main -----------------------------------------------------------------------------------------------------
def counts(case):
    """Size of each candidate level without building the lists."""
    sizes = [len(a) for a in case["alts"]]
    sp = lambda u: (sizes[u] + 1) * sizes[u] * (len(case["decs"][u]["days"]) - 1) if case["decs"][u]["kind"] == "stay" else 0
    hot, tp, rest, wp = pair_plan(case)
    touched = sum(sp(t) for t in hot) + sum(sizes[t] * sizes[u] for t, u in tp)
    wide = sum(sp(u) for u in rest) + sum(sizes[u] * sizes[v] for u, v in wp)
    graded = wide if case["wide_full"] or G["wide"] == "full" else min(wide, G["wide_sample"])
    return {"single": sum(sizes), "touched_pair": touched, "wide_pair": graded if G["wide"] != "off" else 0,
            "wide_space": wide, "other_date": len(case["other_date"])}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tp-root", required=True)
    ap.add_argument("--train-csv", required=True)
    ap.add_argument("--pilot-csv", default=os.path.join(HERE, "results", "pilot_shift.csv"))
    ap.add_argument("--out", default=os.path.join(HERE, "results"))
    ap.add_argument("--seed", type=int, default=7, help="the pilot's seed (world changes, samples)")
    ap.add_argument("--wide", choices=("auto", "full", "off"), default="auto",
                    help="pairs of untouched decisions: auto = all of them where a change elsewhere can fix the "
                         "plan, a sample elsewhere; full = all of them in every case (about 2.3M plans)")
    ap.add_argument("--wide-sample", type=int, default=500, help="wide pairs graded per case as a check (auto)")
    ap.add_argument("--audit", type=int, default=20, help="random candidates per case re-graded on full tables")
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--chunk", type=int, default=1500)
    ap.add_argument("--queries", help="comma list of query numbers (smoke test); default all BLOCK rows")
    a = ap.parse_args()
    t_start = time.time()
    sys.dont_write_bytecode = True                              # leave no .pyc next to the frozen pilot
    ps, sha = load_pilot()
    cc, hc = ps.load_evaluator(os.path.expanduser(a.tp_root))
    from commonsense_constraint import extract_from_to          # the evaluator's own parsers
    from utils.func import extract_before_parenthesis, get_valid_name_city
    assert all(getattr(cc, n) is getattr(hc, n) for n in ("flight", "accommodation", "restaurants", "googleDistanceMatrix"))
    db = ps.DB(cc)
    G.update(ps=ps, cc=cc, hc=hc, db=db, seed=a.seed, wide=a.wide, wide_sample=a.wide_sample,
             devnull=open(os.devnull, "w"), from_to=extract_from_to, before_paren=extract_before_parenthesis,
             name_city=get_valid_name_city)
    G["full"] = {"flight": db.f, "restaurant": db.r, "accommodation": db.a, "attraction": db.t, "drive": db.g}
    queries = read_queries(a.train_csv)
    only = {int(x) for x in a.queries.split(",")} if a.queries else None
    prows = [r for r in csv.DictReader(open(a.pilot_csv, newline="", encoding="utf-8"))
             if r["peekit"] == "BLOCK" and (only is None or int(r["query"]) in only)]
    fp = fingerprint(G["full"])
    cases = [build_case(ps, int(r["query"]), *queries[int(r["query"])], r) for r in prows]
    assert fingerprint(G["full"]) == fp, "world not restored"
    G["cases"] = cases
    t_built = time.time()
    size = [counts(c) for c in cases]
    tasks = [(ci, lvl, lo, min(lo + a.chunk, size[ci][lvl])) for ci in range(len(cases)) for lvl in LEVELS
             for lo in range(0, size[ci][lvl], a.chunk)]       # case order: a worker reuses its candidate list
    total = sum(t[3] - t[2] for t in tasks)
    print(f"{len(cases)} BLOCK cases, {total:,} candidates in {len(tasks)} chunks, {a.workers} workers", flush=True)
    agg = defaultdict(lambda: {"tried": Counter(), "passed": Counter(), "mode": Counter(), "ex": {},
                               "fails": Counter(), "errors": [], "n_err": 0, "cpu": 0.0})
    done, cpu = 0, 0.0
    with mp.get_context("fork").Pool(a.workers) as pool:
        for ci, lvl, n, n_pass, n_mode, ex, fails, errs, dt in pool.imap_unordered(run_chunk, tasks):
            s = agg[ci]
            s["tried"][lvl] += n
            s["passed"][lvl] += n_pass
            s["mode"][lvl] += n_mode
            s["fails"].update(fails)
            s["n_err"] += len(errs)
            s["errors"] += errs[:2]
            s["cpu"] += dt
            for j, d in ex:
                if lvl not in s["ex"] or j < s["ex"][lvl][0]:
                    s["ex"][lvl] = (j, d)
            done += n
            cpu += dt
            if done == total or len(tasks) < 20 or (done * 20 // total) != ((done - n) * 20 // total):
                print(f"  graded {done:,}/{total:,} ({time.time() - t_built:,.0f} s)", flush=True)
        t_graded = time.time()
        audit = []
        for ci, case in enumerate(cases):
            rng = random.Random(a.seed * 1000 + 500 + ci)
            picks = [(lvl, agg[ci]["ex"][lvl][0]) for lvl in LEVELS if lvl in agg[ci]["ex"]]
            pool_ = [(lvl, j) for lvl in LEVELS for j in range(agg[ci]["tried"][lvl])]
            picks += rng.sample(pool_, min(a.audit, len(pool_)))
            audit.append((ci, sorted(set(picks))))
        audit_res = {ci: (n, diff, pf) for ci, n, diff, pf in pool.map(run_audit, audit, chunksize=1)}
    t_end = time.time()

    out_rows = []
    for ci, case in enumerate(cases):
        s, p, n_cand = agg[ci], case["pilot"], size[ci]
        n_audit, diff, passed_full = audit_res[ci]
        wide_in_scope = case["wide_full"] or a.wide == "full"
        scope = {"single": n_cand["single"], "touched_pair": n_cand["touched_pair"]}
        if wide_in_scope:
            scope["wide_pair"] = n_cand["wide_space"]
        complete = all(s["tried"][lvl] == n for lvl, n in scope.items())
        passed = sum(s["passed"][lvl] for lvl in SCOPE)
        verdict = "yes" if passed else ("no" if complete and not s["n_err"] else "undecided")
        ex_lvl = next((lvl for lvl in SCOPE if lvl in s["ex"]), "")
        first = s["ex"].get(ex_lvl)
        touched = "; ".join(f"{dec_label(case['decs'][t])}: {case['decs'][t]['text'][:70]}" for t in case["touched"])
        out_rows.append({
            "query": case["qi"], "level": case["q"]["level"], "days": case["q"]["days"],
            "people": case["q"]["people_number"], "budget": case["q"]["budget"], "scenario": case["scenario"],
            "change": case["change"], "old_plan_failed": "|".join(case["old_failed"]),
            "pilot_search_evals": p["search_evals"], "pilot_fixable": p["block_fixable_by_search"],
            "touched": touched, "touched_alternatives": sum(len(case["alts"][t]) for t in case["touched"]),
            "decisions": len(case["decs"]), "drive_options_without_data": case["no_data"],
            "trip_mode_options": sum(len(a) for d, a in zip(case["decs"], case["alts"]) if d["kind"] == "mode"),
            "single_tried": s["tried"]["single"], "single_pass": s["passed"]["single"],
            "two_slot_touched_tried": s["tried"]["touched_pair"], "two_slot_touched_pass": s["passed"]["touched_pair"],
            "two_slot_wide_space": n_cand["wide_space"],
            "two_slot_wide_mode": "all" if wide_in_scope else ("off" if a.wide == "off" else "sample"),
            "two_slot_wide_tried": s["tried"]["wide_pair"], "two_slot_wide_pass": s["passed"]["wide_pair"],
            "passes_using_trip_mode": sum(s["mode"][lvl] for lvl in SCOPE),
            "other_date_flights_tried": s["tried"]["other_date"], "other_date_flights_pass": s["passed"]["other_date"],
            "evaluator_calls": sum(s["tried"].values()) + 1, "errors": s["n_err"], "cpu_seconds": round(s["cpu"]),
            "repairable": verdict,
            "passing_replacement": f"[{ex_lvl}] {first[1]}" if first else "",
            "passing_confirmed_on_full_tables": (f"{ex_lvl}#{first[0]}" in passed_full) if first else "",
            "top_failures": "; ".join(f"{'|'.join(k)} x{v}" for k, v in s["fails"].most_common(3)),
            "audit_full_vs_cut": f"{n_audit - len(diff)}/{n_audit} same"})
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, "verify_block.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0]))
        w.writeheader()
        w.writerows(out_rows)
    summarize(out_rows, agg, audit_res, a, sha,
              {"setup": t_built - t_start, "grading": t_graded - t_built, "audit": t_end - t_graded,
               "total": t_end - t_start, "cpu": cpu}, path)


def summarize(rows, agg, audit_res, a, sha, times, path):
    v = Counter(r["repairable"] for r in rows)
    print(f"\npilot_shift.py sha256 {sha[:12]}; train csv {hashlib.sha256(open(a.train_csv, 'rb').read()).hexdigest()[:12]}")
    print(f"BLOCK cases {len(rows)}: repairable {v['yes']}, not repairable {v['no']}, undecided {v['undecided']}")
    zero = [r for r in rows if r["pilot_search_evals"] == "0"]
    pos = [r for r in rows if r["pilot_fixable"] == "True"]
    print(f"  pilot search made 0 evaluator calls: {len(zero)}; repairable now {sum(r['repairable'] == 'yes' for r in zero)}")
    print(f"  pilot found fixable: {len(pos)}; repairable now {sum(r['repairable'] == 'yes' for r in pos)}")
    print(f"\n{'scenario':26} {'n':>3} {'yes':>4} {'no':>4} {'und':>4}")
    for sc in sorted({r["scenario"] for r in rows}):
        sub = [r for r in rows if r["scenario"] == sc]
        c = Counter(r["repairable"] for r in sub)
        print(f"{sc:26} {len(sub):>3} {c['yes']:>4} {c['no']:>4} {c['undecided']:>4}")
    print("\nper case: query scenario verdict | single tried/pass | touched pair tried/pass | wide mode tried/pass")
    for r in rows:
        print(f"  q{r['query']:<3} {r['scenario']:26} {r['repairable']:9} | {r['single_tried']:>5}/{r['single_pass']:<5} | "
              f"{r['two_slot_touched_tried']:>6}/{r['two_slot_touched_pass']:<6} | {r['two_slot_wide_mode']:6} "
              f"{r['two_slot_wide_tried']:>6}/{r['two_slot_wide_pass']}")
        if r["passing_replacement"]:
            print(f"        e.g. {r['passing_replacement'][:240]}")
        else:
            print(f"        fails: {r['top_failures'][:240]}")
    lv = {lvl: sum(agg[ci]["tried"][lvl] for ci in range(len(rows))) for lvl in LEVELS}
    print(f"\ncandidates graded: {lv}; evaluator calls {sum(r['evaluator_calls'] for r in rows):,}; "
          f"errors {sum(r['errors'] for r in rows)}; drive options without data (not offered) "
          f"{sum(r['drive_options_without_data'] for r in rows)}")
    full = [r for r in rows if r["two_slot_wide_mode"] == "all"]
    samp = [r for r in rows if r["two_slot_wide_mode"] == "sample"]
    print(f"wide pairs: all graded in {len(full)} cases ({sum(r['two_slot_wide_tried'] for r in full):,}); "
          f"sample cap {a.wide_sample} in {len(samp)} cases, {sum(r['two_slot_wide_space'] > a.wide_sample for r in samp)} "
          f"hit it ({sum(r['two_slot_wide_space'] for r in samp):,} not all graded), passes in samples "
          f"{sum(r['two_slot_wide_pass'] for r in samp)}")
    od = [r for r in rows if r["other_date_flights_tried"]]
    print(f"flights on other dates for a touched leg (side check, not in the verdict): {len(od)} cases, "
          f"{sum(r['other_date_flights_tried'] for r in od)} graded, cases with a pass "
          f"{sum(r['other_date_flights_pass'] > 0 for r in od)}")
    n_aud = sum(x[0] for x in audit_res.values())
    n_diff = sum(len(x[1]) for x in audit_res.values())
    print(f"audit: {n_aud} plans graded on full and cut tables, {n_diff} differ")
    for ci, (n, diff, pf) in audit_res.items():
        for d in diff:
            print(f"  DIFF q{rows[ci]['query']} {rows[ci]['scenario']} {d}")
    und = v["undecided"]
    print(f"\nunnecessary BLOCK (repairable): {v['yes']}/{len(rows)} if undecided are not repairable, "
          f"{v['yes'] + und}/{len(rows)} if they are")
    print(f"time: setup {times['setup']:.0f} s, grading {times['grading']:.0f} s (worker cpu {times['cpu']:.0f} s), "
          f"audit {times['audit']:.0f} s, total {times['total']:.0f} s")
    print(f"\nwrote {path}")


if __name__ == "__main__":
    main()
