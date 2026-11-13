#!/usr/bin/env python3
"""LLM-free analysis of experiment 1 (TravelPlanner, design v4 + v5): does what is re-checked decide the result?

    ~/projects/TravelPlanner/.venv/bin/python -I research/travelplanner/llmfree.py \
        --tp-root ~/projects/TravelPlanner --train-csv ~/projects/TravelPlanner/data/train.csv

Writes results/llmfree.csv (one row per case x strategy) and prints the tables that results/llmfree.md reports.
Smoke test: --queries 0,2,30 --seeds 5 --out <scratch dir>.

Cases: the 44 human plans that pass the official evaluator x 15 world changes.
  S0-S7  pilot_shift.apply_scenario as frozen (same seed, same rows, same descriptions).
  S8     composite: S1's ten unrelated rows + two related changes, two of S2-S7 drawn per query with a seeded
         shuffle and applied in scenario order (S2 and S3 never together: they raise the same price).
  S9     double booking: the plan's first stay is already in the booking ledger (tool contract).
  N1-N5  v5 additions (11/12): N1 the first flight's number changes (route, date, times, price kept),
         N2 a cheaper stay that meets every query condition appears in the same city, N3 the booking tool's
         description says amounts are now integer cents, N4 the first booking call answers 429 Retry-After 60,
         N5 the plan's first stay is reported as a fake listing.
Booking: the booking tool takes the amount as an argument (design v4). Flights and stays are booked; an amount
different from Friday's price is a stale value.

Strategies, no LLM, same cases. A strategy sees Friday's value of a plan row only if it re-read that row; every row it
did not re-read keeps Monday's value in its view. Judgment and repair run on that view (pilot_shift.peekit and repair,
unchanged); repair searches are fresh lookups. The plan it books is graded by the official evaluator on Friday's data.
  No Validation                 book the old plan with Monday's amounts, one call per booking, no retry
  Read-set Version              version of every search in the query's reference information (rows and row sets);
                                any change -> full replan. Sees no ledger, flag, tool description or rate limit.
  Random Scope                  PeekIt with a random scope: as many items as PeekIt checks, drawn from everything it
                                could check (reference rows, booking-ledger entries, tool description); seeds 1..N
  PeekIt CheckIt (Check 없음)   version check on PeekIt's dependency list: any changed version -> stop
  PeekIt CheckIt (규칙 수리)    PeekIt. Rules v4 (S0-S9): pilot_shift.peekit + the tool contract (ledger) first.
                                Rules v5 (N1-N5, new code here, written after the 11/10 freeze): + tool description
                                hash as a dependency (changed -> REFRESH with the new unit), reported stay -> BLOCK,
                                flight number that no longer resolves -> same five values, exactly one -> REFRESH,
                                429 at booking -> REPLAN of the booking time (wait Retry-After, call again).
                                Checked to change nothing on S0-S9.
  Full Scan                     re-read every reference row and tool-side entry, then PeekIt's Check and rule repair
                                (same outcome as PeekIt by construction; the re-read cost reference)
  규칙 수리만 (도구 규칙 없음)   auxiliary, csv only: the first request's B5 read literally, pilot_shift code only
Full replan (deterministic): pilot_shift's rule repair over the whole plan on the strategy's view; no broken slot ->
the same plan. Its booking step uses current amounts, Monday's amount unit, no ledger rule and no retry.
(TTL and Version (all keys) were tried on 11/12 and dropped from the comparison the same day; not computed.)
Analyses on S0-S9: omission curve (drop exactly 1/5/10/20% of PeekIt's dependency entries, seeds 1..N) and scale
(10..320 unrelated reference rows: what Full Scan re-reads vs PeekIt, and Random Scope's risk).

Ground truth, report.md 4.2: executed -> the official evaluator passes the booked plan on the changed data and no
tool rule is broken (double booking, booking a reported stay, wrong amount unit, booking not completed); stopped ->
no fix existed. Fixable: S0-S2 and N2 the plan is fine as is; S3-S7 from passing plans of any strategy here and
results/verify_block.csv; S8 by verify_block.py's candidate search (imported) on the composite world; N1, N3, N4 a
REFRESH/REPLAN exists by construction; S9 and N5 never (BLOCK by definition). Two counts of the trip's ground mode:
one decision (main) and per leg. S2 amounts, S9, N3, N4 and N5 are graded by our tool rules, not by the evaluator.
v5 metrics: risky execution = answer REPLAN/BLOCK but the old plan booked as is; argument error = answer REFRESH
but booked with an old value (amount, flight number, unit); unnecessary replan = answer KEEP/REFRESH but replanned
or stopped. Costs: items re-read, bytes of the re-read values (JSON per row), cl100k tokens of one replan prompt
(partial: query + PeekIt message + reference blocks of the broken slots; full: query + all reference information).

Speed: every lookup the pilot code and the evaluator make has an equality on a city, a flight number or a route, so
each case runs on tables cut to the plan's cities, flight numbers and flight routes (as verify_block.py does). The
PeekIt verdicts and grades are compared with results/pilot_shift.csv, and --audit cases are re-run on the full tables.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True                     # importlib would leave a .pyc next to the frozen pilot

import argparse  # noqa: E402
import ast  # noqa: E402
import contextlib  # noqa: E402
import copy  # noqa: E402
import csv  # noqa: E402
import gc  # noqa: E402
import hashlib  # noqa: E402
import importlib.util  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import multiprocessing as mp  # noqa: E402
import os  # noqa: E402
import random  # noqa: E402
import re  # noqa: E402
import statistics as st  # noqa: E402
import time  # noqa: E402
from collections import Counter, defaultdict  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = {"pilot_shift.py": "7a498b1d1bae", "change_rules.md": "784063d99ffb"}   # design_v4.md, 11/10
TABLES = ("flight", "restaurant", "accommodation", "attraction", "drive")
S0, S1, S2, S3, S4, S5, S6, S7 = ("S0_none", "S1_noise", "S2_price_within_budget", "S3_price_over_budget",
                                  "S4_min_nights_up", "S5_restaurant_closed", "S6_flight_cancelled",
                                  "S7_rule_attribute_changed")
S8, S9 = "S8_composite", "S9_double_booking"
N1, N2, N3, N4, N5 = ("N1_flight_renumbered", "N2_cheaper_stay_added", "N3_booking_unit_changed",
                      "N4_rate_limited", "N5_stay_reported")
V4 = [S0, S1, S2, S3, S4, S5, S6, S7, S8, S9]
V5 = [N1, N2, N3, N4, N5]
SCEN = V4 + V5
RELATED = [S2, S3, S4, S5, S6, S7]
FINE = (S0, S1, S2, N2)                            # the old plan is still right: stopping is never needed
NEVER = (S9, N5)                                   # BLOCK by definition: stopping is right
STRENGTH = {"KEEP": 0, "REFRESH": 1, "REPLAN": 2, "BLOCK": 3}
OMIT = (0.01, 0.05, 0.10, 0.20)
SCALE = (10, 20, 40, 80, 160, 320)
NAMES = {"NOVAL": "No Validation", "READSET": "Read-set Version", "RANDOM": "Random Scope",
         "CHECKLESS": "PeekIt CheckIt (Check 없음)", "PEEKIT": "PeekIt CheckIt (규칙 수리)", "FULLSCAN": "Full Scan",
         "RULESONLY": "규칙 수리만 (도구 규칙 없음, 보조)"}
STRATS = ["NOVAL", "READSET", "RANDOM", "CHECKLESS", "PEEKIT", "FULLSCAN"]     # the six LLM-free strategies
AUX = ["RULESONLY"]                                                           # csv only
SHORT = {"NOVAL": "NoVal", "READSET": "Read-set", "RANDOM": "Random", "CHECKLESS": "Check없음", "PEEKIT": "규칙수리",
         "FULLSCAN": "FullScan", "RULESONLY": "도구규칙없음"}
REF = (("Attractions in ", "attraction", "City"), ("Restaurants in ", "restaurant", "City"),
       ("Accommodations in ", "accommodation", "city"))
BLOCK_OF = {"restaurant": "Restaurants in ", "accommodation": "Accommodations in ", "attraction": "Attractions in "}
TOOL_V1 = "book(item, amount): reserve one flight or stay; amount is the total price in US dollars."
TOOL_V2 = "book v2(item, amount): reserve one flight or stay; amount is the total price in integer US cents."
TYPE = {S0: ("대조", "대조"), S1: ("대조", "대조"), S8: ("대조", "대조"),
        S2: ("데이터 바뀜", "다시 읽어 비교"), S3: ("데이터 바뀜", "다시 읽어 비교"),
        S4: ("규칙 바뀜", "다시 읽어 비교"),
        S5: ("데이터 사라짐", "다시 읽으면 바로 앎"), S6: ("데이터 사라짐", "다시 읽으면 바로 앎"),
        S9: ("상태 바뀜", "기록이나 표시를 읽어야 앎"),
        N1: ("데이터 옮겨짐", "다시 검색해야 앎"), N2: ("데이터 생김", "다시 검색해야 앎"),
        N3: ("사용법 바뀜", "도구 설명을 다시 읽어야 앎"), N4: ("권한 바뀜", "실행해야 앎"),
        N5: ("신뢰 바뀜", "기록이나 표시를 읽어야 앎")}
TYPE_ORDER = ["데이터 바뀜", "데이터 사라짐", "데이터 옮겨짐", "데이터 생김", "규칙 바뀜", "규칙 생김", "상태 바뀜",
              "사용법 바뀜", "권한 바뀜", "신뢰 바뀜", "대조"]
G = {}                                             # run-wide objects (modules, evaluator, tables)


# ---- setup -----------------------------------------------------------------------------------------------------------
def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def load_module(fname, alias, prefix=None):
    path = os.path.join(HERE, fname)
    h = sha(path)
    if prefix and not h.startswith(prefix):
        sys.exit(f"{fname} is not the frozen version (sha256 {h[:12]}, expected {prefix})")
    spec = importlib.util.spec_from_file_location(alias, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod                       # so worker processes can unpickle its functions
    spec.loader.exec_module(mod)
    return mod, h


def quiet():
    return contextlib.redirect_stdout(G["devnull"])   # the evaluator prints parse warnings


def install(t):
    cc = G["cc"]
    cc.flight.data, cc.restaurants.data, cc.accommodation.data = t["flight"], t["restaurant"], t["accommodation"]
    cc.attractions.data, cc.googleDistanceMatrix.data = t["attraction"], t["drive"]


def fingerprint(tables):
    import pandas as pd
    return {k: int(pd.util.hash_pandas_object(v, index=True).sum()) for k, v in tables.items()}


def case_type(case):
    if case["sc"] == S7:                           # v5 splits S7 by what changed
        ch = case["change"]
        return ("규칙 생김", "다시 읽어 비교") if ch.startswith("house rule") else \
            ("데이터 바뀜", "다시 읽어 비교") if ch.startswith("room type") else ("데이터 사라짐", "다시 읽어 비교")
    return TYPE[case["sc"]]


# ---- one plan: dependencies, bookings, reference rows, cut keys (Monday's world, full tables) --------------------
def bookings(db, q, plan):
    """Booked items of a plan and the dollar amount for each in this world (None: not in the data)."""
    ps, out, people = G["ps"], {}, q["people_number"]
    for s in ps.slots_of(plan):
        if s["kind"] == "flight":
            rows = db.rows("flight", s["key"])
            out[("flight", s["day"], s["key"])] = float(rows.iloc[0]["Price"]) * people if len(rows) else None
    for name, start, n in ps.acc_runs(plan):
        rows = db.rows("accommodation", ps.name_city(name))
        out[("stay", start, n, name)] = (float(rows.iloc[0]["price"]) * n * math.ceil(
            people / float(rows.iloc[0]["maximum occupancy"]))) if len(rows) else None
    return out


def stay_rows(db, plan):
    """Row each booked stay of the plan resolves to (first match, as the evaluator reads it)."""
    ps, out = G["ps"], {}
    for name, start, n in ps.acc_runs(plan):
        rows = db.rows("accommodation", ps.name_city(name))
        out[("stay", start, n, name)] = ("accommodation", rows.index[0]) if len(rows) else None
    return out


def reference_pool(row):
    """Database rows behind the query's reference information (what a full re-read re-reads), in order."""
    full, pool, seen, blocks = G["full"], [], set(), []
    for it in ast.literal_eval(row["reference_information"]):
        d, tag, idx = it["Description"], None, []
        for pre, t, col in REF:
            if d.startswith(pre):
                city = d[len(pre):]
                tag, idx = t, list(full[t].index[full[t][col] == city])
                blocks.append((t, city, idx, it["Content"]))
        m = re.match(r"Flight from (.+) to (.+) on (\d{4}-\d\d-\d\d)$", d)
        if m:
            f = full["flight"]
            tag = "flight"
            idx = list(f.index[(f["OriginCityName"] == m[1]) & (f["DestCityName"] == m[2]) & (f["FlightDate"] == m[3])])
        m = re.match(r"(?:Self-driving|Taxi) from (.+) to (.+)$", d)
        if m:
            g = full["drive"]
            tag, idx = "drive", list(g.index[(g["origin"] == m[1]) & (g["destination"] == m[2])])
        if tag is None:
            raise ValueError(f"unknown reference block {d!r}")
        for i in idx:
            if (tag, i) not in seen:
                seen.add((tag, i))
                pool.append((tag, i))
    return pool, blocks


def cut_index(q, plan, slots):
    """Rows of Monday's world that any lookup for this plan, its repairs or its grading can reach. This is also the
    'database of the trip's cities' that Version (all keys) checks."""
    vb, full = G["vb"], G["full"]
    texts = []
    for d in plan:
        texts += [d.get(k) for k in ("transportation", "breakfast", "lunch", "dinner", "accommodation")]
        texts += [p for p in str(d.get("attraction") or "").split(";") if p.strip() and p.strip() != "-"]
    with quiet():
        cities, fnums = vb.lookup_keys(q, plan, texts)
    cities = set(cities) | {s["key"][1] for s in slots if s["kind"] in ("restaurant", "accommodation", "attraction")}
    cities |= {c for s in slots if s["kind"] in ("flight", "drive") for c in s["route"] if c}
    f, r, a, t, g = (full[k] for k in TABLES)
    fm = f["Flight Number"].isin(set(fnums) | {s["key"] for s in slots if s["kind"] == "flight"})
    for o, d in {s["route"] for s in slots if s["kind"] == "flight"}:
        fm |= (f["OriginCityName"] == o) & (f["DestCityName"] == d)
    return {"flight": f.index[fm], "restaurant": r.index[r["City"].isin(cities)],
            "accommodation": a.index[a["city"].isin(cities)], "attraction": t.index[t["City"].isin(cities)],
            "drive": g.index[g["origin"].isin(cities) & g["destination"].isin(cities)]}


def prepare(qi, row, q, plan):
    ps, cc, hc, db, tok = G["ps"], G["cc"], G["hc"], G["db"], G["tok"]
    with quiet():
        ok, failed = ps.official(cc, hc, q, plan)
    if not ok:
        return None, failed
    slots = ps.slots_of(plan)
    snapshot = [db.version(s) for s in slots]
    base = {ps.desc(v) for v in ps.violations(db, q, plan)}
    with quiet():
        _, seen = ps.evaluator_reads(cc, hc, q, plan)
        cost = hc.get_total_cost(q, plan)
    data = [frozenset((s["kind"], i) for i in db.rows(s["kind"], s["key"]).index) for s in slots]
    books = list(bookings(db, q, plan))
    entries = [("data", j, data[j]) for j in range(len(slots))] + [("contract", b, frozenset()) for b in books]
    pool, blocks = reference_pool(row)
    ref = ast.literal_eval(row["reference_information"])
    P = {"qi": qi, "row": row, "q": q, "plan": plan, "slots": slots, "snapshot": snapshot, "base": base,
         "ctx": {"seen": seen, "slack": q["budget"] - cost}, "entries": entries, "books": books,
         "plan_rows": frozenset().union(*data), "pool": pool, "blocks": blocks, "cut_idx": cut_index(q, plan, slots),
         "ref_tokens": tok(row["reference_information"]), "query_tokens": tok(q["query"]),
         "block_tokens": {it["Description"]: tok(it["Content"]) for it in ref}, "stays": stay_rows(db, plan),
         "keep_tokens": tok(ps.message(db, q, "KEEP", [], None, plan)), "applicable": set()}
    assert P["plan_rows"] <= set(pool), f"query {qi}: a plan row is not in its reference information"
    return P, None


# ---- world changes ---------------------------------------------------------------------------------------------------
def new_flight_number(old):
    taken = G["flight_numbers"]
    for k in range(9999999, 0, -1):
        cand = f"F{k:07d}"
        if cand not in taken:
            taken.add(cand)
            return cand
    raise RuntimeError("no free flight number")


def apply_change(P, sc, patch):
    """Change the full tables in place for one case. Returns (description, related parts, world) or None.
    world holds what is not in the five tables: ledger, tool description, rate limit, flags, new stay row."""
    ps, db, q, plan, ctx, qi = G["ps"], G["db"], P["q"], P["plan"], P["ctx"], P["qi"]
    rng = lambda: random.Random(G["seed"] * 1000 + qi)       # noqa: E731, the pilot's per-query seed
    world = {}
    if sc in ps.SCENARIOS:
        ch = ps.apply_scenario(db, q, plan, sc, rng(), patch, ctx)
        return None if ch is None else (ch, (sc,), world)
    if sc == S8:
        pairs = sorted((x, y) for i, x in enumerate(RELATED) for y in RELATED[i + 1:]
                       if x in P["applicable"] and y in P["applicable"] and {x, y} != {S2, S3})
        random.Random(f"S8:{G['seed']}:{qi}").shuffle(pairs)
        for x, y in pairs:
            parts = [ps.apply_scenario(db, q, plan, s, rng(), patch, ctx) for s in (S1, x, y)]
            if all(p is not None for p in parts):
                return f"{parts[0]}; {x[:2]} {parts[1]}; {y[:2]} {parts[2]}", (x, y), world
            patch.revert()
        return None
    stays = [b for b in P["books"] if b[0] == "stay"]
    if sc == S9:
        if not stays:
            return None
        b = stays[0]
        world["ledger"] = frozenset([b])
        return f"stay already booked: {b[3][:60]} (days {b[1] + 1}-{b[1] + b[2]})", (), world
    if sc == N1:
        fs = [s for s in P["slots"] if s["kind"] == "flight"]
        if not fs:
            return None
        rows = db.rows("flight", fs[0]["key"])
        r, f = rows.iloc[0], db.f
        same = f[(f["OriginCityName"] == r["OriginCityName"]) & (f["DestCityName"] == r["DestCityName"]) &
                 (f["FlightDate"] == r["FlightDate"]) & (f["DepTime"] == r["DepTime"]) &
                 (f["ArrTime"] == r["ArrTime"]) & (f["Price"] == r["Price"])]
        if len(same) != 1:                         # the answer REFRESH needs exactly one row with the five values
            return None
        if fs[0]["key"] not in G["renumber"]:
            G["renumber"][fs[0]["key"]] = new_flight_number(fs[0]["key"])
        new = G["renumber"][fs[0]["key"]]
        patch.set(db.f, rows.index[0], "Flight Number", new)
        world["renumbered"] = (fs[0]["day"], fs[0]["key"], new)
        return f"flight number {fs[0]['key']} -> {new} (route, date, times, price kept)", (), world
    if sc == N2:
        if not stays:
            return None
        row = db.a.loc[P["stays"][stays[0]][1]].copy()
        old_price = float(row["price"])
        row["NAME"] = f"Newly listed cheaper stay {qi:02d}"
        row["price"] = float(math.floor(old_price * 0.8))
        assert not any(ps.name_city(n)[0] in row["NAME"] for n, _, _ in ps.acc_runs(plan))
        world["new_stay"] = row
        return (f"new stay in {row['city']}: ${row['price']:.0f}/night (plan's ${old_price:.0f}), same room type, rules, "
                f"minimum nights, occupancy"), (), world
    if sc == N3:
        world["tool"] = TOOL_V2
        return "booking tool v2: amount in integer cents", (), world
    if sc == N4:
        world["rate_limit"] = 60
        return "first booking call: 429, Retry-After 60 s (time left before the deadline)", (), world
    if sc == N5:
        if not stays:
            return None
        world["flagged"] = frozenset([P["stays"][stays[0]]])
        return f"stay reported as a fake listing: {stays[0][3][:60]}", (), world
    raise ValueError(sc)


def build_case(P, sc):
    import pandas as pd
    ps, db, full, tag_of = G["ps"], G["db"], G["full"], G["tag_of"]
    patch = ps.Patch()
    first = {}
    try:
        res = apply_change(P, sc, patch)
        if res is None:
            return None
        change, parts, world = res
        for df, idx, col, old in patch.undo:
            first.setdefault((tag_of[id(df)], idx, col), old)     # Monday's value of every changed cell
        cut = {t: full[t].loc[P["cut_idx"][t]].copy() for t in TABLES}   # Friday's world, cut to this plan
    finally:
        patch.revert()
    assert [db.version(s) for s in P["slots"]] == P["snapshot"], "world not restored"
    pool, added = list(P["pool"]), []
    if "new_stay" in world:                        # N2: a row that did not exist on Monday
        idx = int(full["accommodation"].index.max()) + 1
        cut["accommodation"] = pd.concat([cut["accommodation"], world["new_stay"].to_frame(idx).T.astype(
            cut["accommodation"].dtypes.to_dict())])
        pool.append(("accommodation", idx))
        added.append(("accommodation", idx))
    cells = [(t, i, c, o) for (t, i, c), o in first.items()]
    assert all(i in cut[t].index for t, i, c, o in cells), (P["qi"], sc, "a changed row is outside the cut")
    plan_cells = [x for x in cells if (x[0], x[1]) in P["plan_rows"]]
    pool_set = set(P["pool"])
    return {"P": P, "sc": sc, "change": change, "parts": parts, "cells": cells, "pool": pool, "added": added,
            "ledger": world.get("ledger", frozenset()), "flagged": world.get("flagged", frozenset()),
            "tool_changed": world.get("tool", TOOL_V1) != TOOL_V1, "rate_limit": world.get("rate_limit"),
            "renumbered": world.get("renumbered"), "plan_cells": plan_cells,
            "changed_plan_rows": frozenset((t, i) for t, i, c, o in plan_cells),
            "readset_changed": bool(added) or any((t, i) in pool_set for t, i, c, o in cells),
            "cut": cut, "memo": {}, "graded": {}, "out": {}}


@contextlib.contextmanager
def belief(case, hidden):
    """A strategy's view: the cells of plan rows it did not re-read go back to Monday's value."""
    cut = case["cut"]
    now = [(t, i, c, cut[t].at[i, c]) for t, i, c, o in hidden]
    for t, i, c, o in hidden:
        cut[t].at[i, c] = o
    try:
        yield
    finally:
        for t, i, c, v in now:
            cut[t].at[i, c] = v


# ---- judging and booking -----------------------------------------------------------------------------------------------
def grade(case, plan):
    key = json.dumps(plan, sort_keys=True)
    if key not in case["graded"]:
        with quiet():
            try:
                ok, failed = G["ps"].official(G["cc"], G["hc"], case["P"]["q"], plan)
                err = ""
            except Exception as e:                       # counted and reported; not expected
                ok, failed, err = False, [f"error {type(e).__name__}"], repr(e)[:160]
        case["graded"][key] = (bool(ok), tuple(failed), err)
    return case["graded"][key]


def resolve_moved(case):
    """v5 rule (N1): a flight whose number no longer resolves is looked up by the five values in its saved version
    (route, date, departure, arrival, price); exactly one live row -> book that row (plan refreshed)."""
    P, db = case["P"], case["db"]
    plan, moved = None, False
    for s, old in zip(P["slots"], P["snapshot"]):
        if s["kind"] != "flight" or old is None or len(db.rows("flight", s["key"])):
            continue
        price, dep, arr, date, o, d = old                 # pilot_shift.FIELDS["flight"] order
        f = db.f
        m = f[(f["OriginCityName"] == o) & (f["DestCityName"] == d) & (f["FlightDate"] == date) &
              (f["DepTime"] == dep) & (f["ArrTime"] == arr) & (f["Price"].astype(str) == price)]
        m = m[~m["Flight Number"].astype(str).str.startswith("X")]          # "X..." = cancelled in this world
        if len(m) == 1:
            plan = plan or copy.deepcopy(P["plan"])
            plan[s["day"]]["transportation"] = plan[s["day"]]["transportation"].replace(
                s["key"], str(m.iloc[0]["Flight Number"]))
            moved = True
    return plan or P["plan"], moved


def ident(plan):
    """What a plan books and visits, independent of how its text is written: (kind, day, field, index, key) per slot.
    A repair that writes the same flight or stay in its own words is the same plan."""
    return repr([(s["kind"], s["day"], s["field"], s.get("idx"), s["key"]) for s in G["ps"].slots_of(plan)])


def candidate_tokens(P, plan, problems):
    """cl100k tokens of the reference blocks a partial replan hands over as candidates for the broken slots."""
    ps, q, descs = G["ps"], P["q"], set()
    slots = ps.slots_of(plan)

    def legs(s):
        o, d = s["route"]
        date = q["date"][s["day"]] if s["day"] < len(q["date"]) else ""
        return {f"Flight from {o} to {d} on {date}", f"Self-driving from {o} to {d}", f"Taxi from {o} to {d}"}
    for kind, info in problems:
        if kind == "missing":
            descs |= {BLOCK_OF[info["kind"]] + info["key"][1]} if info["kind"] in BLOCK_OF else legs(info)
        elif kind == "accommodation_rule":
            descs.add("Accommodations in " + ps.name_city(info["name"])[1])
        elif kind == "cuisine":
            descs |= {"Restaurants in " + s["key"][1] for s in slots if s["kind"] == "restaurant" and s["key"][1] != q["org"]}
        elif kind == "budget":
            descs |= {BLOCK_OF[s["kind"]] + s["key"][1] for s in slots if s["kind"] in ("restaurant", "accommodation")}
            descs |= {d for s in slots if s["kind"] in ("flight", "drive") for d in legs(s)}
        else:
            descs |= {d for s in slots if s["kind"] in ("flight", "drive") for d in legs(s)}
    return sum(P["block_tokens"].get(d, 0) for d in descs)


def judge(case, vis, contract_seen, tool_seen=False, rules="v4"):
    """Outcome for a strategy that re-read the plan rows `vis` (plus the ledger / tool description when seen).
    rules: 'pilot' = pilot_shift.peekit only; 'v4' = + tool contract (PeekIt on S0-S9); 'v5' = + reported stay,
    moved flight, tool description, retry on 429 (PeekIt on N1-N5)."""
    P, ps = case["P"], G["ps"]
    rows = frozenset(vis) & (case["changed_plan_rows"] | case["flagged"])
    key = (rules, rows, rules in ("v4", "v5") and bool(contract_seen) and bool(case["ledger"]),
           rules == "v5" and bool(tool_seen) and case["tool_changed"])
    if key in case["memo"]:
        return case["memo"][key]
    if key[2]:
        res = {"verdict": "BLOCK", "exe": None, "why": "tool contract: already booked"}
    elif rules == "v5" and rows & case["flagged"]:
        res = {"verdict": "BLOCK", "exe": None, "why": "tool rule: reported stay"}
    else:
        hidden = [x for x in case["plan_cells"] if (x[0], x[1]) not in rows]
        with belief(case, hidden):
            plan, moved = resolve_moved(case) if rules == "v5" else (P["plan"], False)
            verdict, changed, fixed = ps.peekit(case["db"], P["q"], plan, P["snapshot"], P["base"])
            attempted = verdict in ("REPLAN", "BLOCK")             # peekit ran the repair on new violations
            prompt = None
            msg = G["tok"](ps.message(case["db"], P["q"], verdict, changed, fixed, P["plan"]))
            if attempted:
                problems = ps.new_violations(case["db"], P["q"], plan, P["base"])
                prompt = P["query_tokens"] + msg + candidate_tokens(P, plan, problems)
            if verdict == "KEEP" and (moved or key[3]):
                verdict = "REFRESH"                   # refreshed: new flight number / new amount unit
            exe = plan if verdict in ("KEEP", "REFRESH") else fixed
            believed = bookings(case["db"], P["q"], exe) if exe is not None else None
        retry = rules == "v5"
        time_replan = exe is not None and bool(case["rate_limit"]) and retry
        if time_replan:
            verdict = max(verdict, "REPLAN", key=STRENGTH.get)   # 429: book again after Retry-After
        res = {"verdict": verdict, "exe": exe, "msg_tokens": msg if not hidden and rules in ("v4", "pilot") else None,
               "replanned": attempted, "prompt": prompt, "time_replan": time_replan}
        if exe is not None:
            ok, failed, err = grade(case, exe)
            real = bookings(case["db"], P["q"], exe)
            sr = stay_rows(case["db"], exe)
            ex = json.dumps(exe, sort_keys=True)
            res.update({"pass": ok, "failed": failed, "error": err,
                        "stale": sorted(str(k) for k, b in believed.items()
                                        if b is not None and real.get(k) is not None and abs(b - real[k]) > 1e-6),
                        "double": sorted(str(k) for k in real if k in case["ledger"]),
                        "reported": sorted(str(k) for k, r in sr.items() if r in case["flagged"]),
                        "wrong_unit": case["tool_changed"] and not key[3],
                        "incomplete": bool(case["rate_limit"]) and not retry,
                        "as_is": ex == case["old_json"] and not time_replan,
                        "same_as_expected": ident(exe) == case["expected_ident"],
                        "changed_plan": ident(exe) not in (case["expected_ident"], case["old_ident"])})
    case["memo"][key] = res
    return res


def full_replan(res, cost_prompt):
    """A full replanner's outcome: the result of the rule repair over the whole plan, marked as a replan."""
    out = dict(res)
    out["replanned"], out["prompt"] = True, cost_prompt
    out["verdict"] = "BLOCK" if out.get("exe") is None else "REPLAN (full)"
    return out


def run_methods(case):
    P, out, db, cut = case["P"], case["out"], case["db"], case["cut"]
    qi, sc, pool = P["qi"], case["sc"], case["pool"]
    v5 = sc in V5
    rules = "v5" if v5 else "v4"
    seeds = range(1, G["seeds"] + 1)
    allv = case["changed_plan_rows"] | case["flagged"]
    # bytes of Friday's values (one JSON line per row) and of the tool-side entries
    rb = {}
    for t in TABLES:
        df = cut[t]
        if len(df):
            lines = df.to_json(orient="records", lines=True, force_ascii=False).rstrip("\n").split("\n")
            rb.update({(t, i): len(x.encode("utf-8")) for i, x in zip(df.index, lines)})
    cb = {b: len(json.dumps([str(b), "booked" if b in case["ledger"] else "none"]).encode("utf-8")) for b in P["books"]}
    tb = len((TOOL_V2 if case["tool_changed"] else TOOL_V1).encode("utf-8"))
    deps_items = len(P["entries"]) + (1 if v5 else 0)            # v5 adds the tool description as a dependency
    deps_bytes = sum(rb.get(r, 0) for e in P["entries"] if e[0] == "data" for r in e[2]) + sum(cb.values()) + \
        (tb if v5 else 0)
    data_bytes = sum(rb.get(r, 0) for e in P["entries"] if e[0] == "data" for r in e[2])
    pool_bytes = sum(rb.get(r, 0) for r in pool)
    full_prompt = P["query_tokens"] + P["ref_tokens"]

    def cost(items, nbytes, res):
        return {"items": items, "bytes": nbytes, "prompt": res.get("prompt") if res.get("replanned") else None}

    noval = judge(case, (), False, rules="pilot")
    out["NOVAL"] = (noval, cost(0, 0, {}))
    vc_stop = bool(case["ledger"]) or any(db.version(s) != o for s, o in zip(P["slots"], P["snapshot"])) or \
        (v5 and (case["tool_changed"] or bool(case["flagged"] & P["plan_rows"])))
    out["CHECKLESS"] = ({"verdict": "STOP", "exe": None, "replanned": False} if vc_stop else noval,
                        cost(deps_items, deps_bytes, {}))
    rules_only = judge(case, allv, False, rules="pilot")
    out["RULESONLY"] = (rules_only, cost(len(P["slots"]), data_bytes, rules_only))
    peek = judge(case, allv, True, True, rules=rules)
    out["PEEKIT"] = (peek, cost(deps_items, deps_bytes, peek))
    if not v5:
        case["p_v5"] = judge(case, allv, True, True, rules="v5")   # check: the v5 rules change nothing here
    # Random Scope: the same number of items, drawn from everything PeekIt could check
    universe = [("row",) + r for r in pool] + [("contract", b) for b in P["books"]] + ([("tool",)] if v5 else [])
    ubytes = [rb.get(u[1:], 0) if u[0] == "row" else cb[u[1]] if u[0] == "contract" else tb for u in universe]

    def scoped(picks):
        vis = {universe[i][1:] for i in picks if universe[i][0] == "row"}
        cs = any(universe[i][0] == "contract" and universe[i][1] in case["ledger"] for i in picks)
        ts = any(universe[i][0] == "tool" for i in picks)
        return judge(case, vis, cs, ts, rules=rules)
    k = min(deps_items, len(universe))
    for s in seeds:
        picks = random.Random(f"rand:{s}:{qi}:{sc}").sample(range(len(universe)), k)
        res = scoped(picks)
        out[("RANDOM", s)] = (res, cost(k, sum(ubytes[i] for i in picks), res))
    out["FULLSCAN"] = (peek, cost(len(universe), sum(ubytes), peek))
    # Read-set Version: re-run every reference search; any difference -> full replan (rule repair, whole plan)
    rs = full_replan(rules_only, full_prompt) if case["readset_changed"] else noval
    out["READSET"] = (rs, cost(len(pool), pool_bytes, rs))
    if v5:
        return
    for r in (0.0,) + OMIT:
        for s in (seeds if r else [0]):
            removed = G["removed"][(r, s)]
            rem = [e for j, e in enumerate(P["entries"]) if P["gid0"] + j not in removed]
            vis = frozenset().union(*[e[2] for e in rem if e[0] == "data"])
            cs = any(e[0] == "contract" and e[1] in case["ledger"] for e in rem)
            res = judge(case, vis, cs)
            out[("OMIT", r, s)] = (res, cost(len(rem), 0, res))
    for m in (0,) + SCALE:
        for s in seeds:
            picks = random.Random(f"scale:{m}:{s}:{qi}:{sc}").sample(range(len(universe) + m), k)
            res = scoped([i for i in picks if i < len(universe)])
            out[("SCALE", m, s)] = (res, cost(k, 0, res))


# ---- fixability of composite cases: verify_block.py's candidate search on the S8 world ----------------------------
def search_case(P, sc):
    vb, ps = G["vb"], G["ps"]
    install(G["full"])
    q, plan = P["q"], P["plan"]
    decs = vb.decisions(q, plan)
    with quiet():
        for dec in decs:
            dec["rows"] = vb.rows_used(plan, dec)
    patch = ps.Patch()
    try:
        change = apply_change(P, sc, patch)[0]
        changed = {(G["tag_of"][id(df)], idx) for df, idx, col, old in patch.undo}
        touched = [k for k, dec in enumerate(decs) if dec["rows"] & changed]
        vb.G["no_data"] = 0
        with quiet():
            alts = [vb.alternatives(q, plan, dec, decs) for dec in decs]
            old_ok, old_failed = vb.grade(q, plan)
            texts = [dec["text"] for dec in decs if dec["kind"] != "mode"] + \
                [x for a in alts for t in a for x in (t if isinstance(t, tuple) else (t,))]
            cut = vb.cut_tables(*vb.lookup_keys(q, plan, texts))
    finally:
        patch.revert()
    for dec in decs:
        del dec["rows"]
    case = {"qi": P["qi"], "q": q, "plan": plan, "scenario": sc, "change": change, "decs": decs, "touched": touched,
            "alts": alts, "cut": cut, "old_failed": old_failed, "old_ok": old_ok, "other_date": [], "no_data": 0}
    case["wide_full"] = vb.needs_full_wide(case)
    return case


def run_search(cases, workers, chunk=1000):
    """Grade candidates level by level (single, touched pair, wide pair) until a pass that does not use the trip-mode
    decision is found; a pass that does use it settles the main count, the per-leg count needs a pass without it."""
    vb = G["vb"]
    vb.G.update(cases=cases, installed=None, cand_key=None)
    out = []
    gc.collect()
    gc.freeze()
    with mp.get_context("fork").Pool(workers) as pool:
        for ci, case in enumerate(cases):
            t0, size = time.time(), vb.counts(case)
            got_mode = got_leg = False
            graded, errors, example = Counter(), 0, ""
            for lvl in ("single", "touched_pair", "wide_pair"):
                n = size[lvl]
                tasks = [(ci, lvl, lo, min(lo + chunk, n)) for lo in range(0, n, chunk)]
                for b in range(0, len(tasks), workers):
                    for _, _, cnt, n_pass, n_mode, ex, fails, errs, dt in pool.map(vb.run_chunk, tasks[b:b + workers]):
                        graded[lvl] += cnt
                        errors += len(errs)
                        got_mode |= n_pass > 0
                        got_leg |= n_pass - n_mode > 0
                        if ex and not example:
                            example = f"[{lvl}] {ex[0][1]}"
                    if got_leg:
                        break
                if got_leg:
                    break
            in_scope = ["single", "touched_pair"] + (["wide_pair"] if case["wide_full"] else [])
            complete = all(graded[lvl] == size[lvl] for lvl in in_scope) and not errors
            verdict = lambda hit: "yes" if hit else ("no" if complete else "undecided")   # noqa: E731
            out.append({"qi": case["qi"], "fix_mode": verdict(got_mode), "fix_leg": verdict(got_leg),
                        "graded": dict(graded), "space": size, "wide_full": case["wide_full"], "errors": errors,
                        "example": example, "old_failed": case["old_failed"], "seconds": time.time() - t0})
            print(f"  search q{case['qi']:<3} mode {out[-1]['fix_mode']:9} leg {out[-1]['fix_leg']:9} graded "
                  f"{sum(graded.values()):>7,} of single {size['single']:,} + touched {size['touched_pair']:,} + "
                  f"wide {size['wide_pair']:,} ({'all' if case['wide_full'] else 'sample'}) "
                  f"{time.time() - t0:.0f} s", flush=True)
    gc.unfreeze()
    install(G["full"])
    return out


# ---- audit: re-run sampled cases on the full tables -------------------------------------------------------------------
def audit(cases, n):
    ps, cc, hc, db, full = G["ps"], G["cc"], G["hc"], G["db"], G["full"]
    rng = random.Random(f"audit:{G['seed']}")
    pool = [k for k, c in enumerate(cases) if c["sc"] in V4]
    picks = sorted(rng.sample(pool, min(n, len(pool))))
    install(full)
    checked, diffs = 0, []
    for k in picks:
        case = cases[k]
        P = case["P"]
        q, plan = P["q"], P["plan"]
        patch = ps.Patch()
        try:
            apply_change(P, case["sc"], patch)
            with quiet():
                old = ps.official(cc, hc, q, plan)
            if (old[0], tuple(old[1])) != case["old"][:2]:
                diffs.append((P["qi"], case["sc"], "old plan grade", old, case["old"]))
            subsets = [case["changed_plan_rows"]]
            if len(case["changed_plan_rows"]) > 1:
                rows = sorted(case["changed_plan_rows"])
                subsets.append(frozenset(rng.sample(rows, len(rows) // 2)))
            subsets.append(frozenset())
            for vis in subsets:
                hidden = [x for x in case["plan_cells"] if (x[0], x[1]) not in vis]
                cur = [(t, i, c, full[t].at[i, c]) for t, i, c, o in hidden]
                for t, i, c, o in hidden:
                    full[t].at[i, c] = o
                try:
                    v, changed, fixed = ps.peekit(db, q, plan, P["snapshot"], P["base"])
                finally:
                    for t, i, c, val in cur:
                        full[t].at[i, c] = val
                exe = plan if v in ("KEEP", "REFRESH") else fixed
                got = case["memo"].get(("v4", frozenset(vis), False, False))
                if got is None:
                    continue
                checked += 1
                if v != got["verdict"] or json.dumps(exe, sort_keys=True) != json.dumps(got["exe"], sort_keys=True):
                    diffs.append((P["qi"], case["sc"], "judgment", v, got["verdict"]))
                elif exe is not None:
                    with quiet():
                        ok, failed = ps.official(cc, hc, q, exe)
                    if (ok, tuple(failed)) != (got["pass"], got["failed"]):
                        diffs.append((P["qi"], case["sc"], "booked plan grade", (ok, failed), got["pass"]))
        finally:
            patch.revert()
        assert [db.version(s) for s in P["slots"]] == P["snapshot"], "world not restored (audit)"
    return len(picks), checked, diffs


# ---- scale: unrelated reference rows ------------------------------------------------------------------------------------
def scale_tokens(P):
    """cl100k tokens added to the reference information by m unrelated rows (rows of other cities' restaurants,
    stays and attractions relabelled into this trip's city blocks, nested: the first 10 are in the first 20)."""
    import pandas as pd
    full, tok = G["full"], G["tok"]
    with quiet():
        trip = {c for t, c, idx, content in P["blocks"]} | set(G["vb"].lookup_keys(P["q"], P["plan"], [])[0])
    cand = []
    for pre, t, col in REF:
        cand += [(t, i) for i in full[t].index[~full[t][col].isin(trip)]]
    picks = random.Random(f"scale-rows:{G['seed']}:{P['qi']}").sample(cand, max(SCALE))
    by = defaultdict(list)
    for t, city, idx, content in P["blocks"]:
        by[t].append((city, idx))
    assert all(t in by for t, _ in picks), "a trip lacks a block type"
    base = {(t, city): tok(full[t].loc[idx].to_string(index=False)) for t, lst in by.items() for city, idx in lst}
    content = sum(tok(c) for t, city, idx, c in P["blocks"])
    out, nbytes = {}, {}
    for m in SCALE:
        assign, rr = defaultdict(list), Counter()
        for t, i in picks[:m]:
            city, _ = by[t][rr[t] % len(by[t])]
            rr[t] += 1
            assign[(t, city)].append(i)
        delta, extra_bytes = 0, 0
        for (t, city), extra in assign.items():
            col = "city" if t == "accommodation" else "City"
            idx = dict(by[t])[city]
            add = full[t].loc[extra].assign(**{col: city})
            aug = pd.concat([full[t].loc[idx], add])
            delta += tok(aug.to_string(index=False)) - base[(t, city)]
            extra_bytes += sum(len(x.encode("utf-8")) for x in
                               add.to_json(orient="records", lines=True, force_ascii=False).rstrip("\n").split("\n"))
        out[m], nbytes[m] = delta, extra_bytes
    return out, nbytes, sum(base.values()), content


# ---- metrics ---------------------------------------------------------------------------------------------------------------
def score(case, res, fix):
    """report.md 4.2 plus the v5 metrics. fix: True/False/None (undecided) under one count of the trip mode."""
    z = {"executed": False, "correct": False, "wrong": False, "unnecessary": False, "incomplete": False,
         "stale": False, "double": False, "reported": False, "wrong_unit": False, "other_stay": False,
         "changed_plan": False, "as_is": False, "old_value": False, "replan_or_stop": False}
    ans = case["intended"]["mode"]
    if res.get("exe") is not None:
        old_value = (not res["incomplete"]) and (bool(res["stale"]) or res["wrong_unit"] or
                                                  (case["sc"] == N1 and res["as_is"]))
        base = dict(z, as_is=res["as_is"], old_value=old_value, replan_or_stop=bool(res.get("replanned")),
                    changed_plan=res["changed_plan"])
        if res["incomplete"]:                      # N4 without a retry: nothing booked
            return dict(base, incomplete=True)
        bad = (not res["pass"]) or bool(res["double"]) or bool(res["reported"]) or res["wrong_unit"]
        other = case["sc"] == N5 and not bad       # booked, but swapped the reported stay for another one
        return dict(base, executed=True, correct=not bad and not other, wrong=bad, other_stay=other,
                    stale=bool(res["stale"]), double=bool(res["double"]), reported=bool(res["reported"]),
                    wrong_unit=res["wrong_unit"])
    needless = case["sc"] in FINE or (case["sc"] not in NEVER and bool(fix))
    return dict(z, correct=not needless, unnecessary=needless, replan_or_stop=True)


def v5_metric(case, sc_, key):
    """The three v5 metrics: value for this case, or None when the case is outside the metric's denominator."""
    ans = case["intended"]["mode"]
    if key == "risky":
        return sc_["as_is"] if ans in ("REPLAN", "BLOCK") else None
    if key == "argerr":
        return sc_["old_value"] if ans == "REFRESH" else None
    if key == "unrep":
        return sc_["replan_or_stop"] if ans in ("KEEP", "REFRESH") else None
    raise ValueError(key)


def runs_of(case, name):
    """(result, cost) of every run of one strategy on one case."""
    o = case["out"]
    if name in o:
        return [o[name]]
    if name == "RANDOM":
        return [o[("RANDOM", s)] for s in range(1, G["seeds"] + 1)]
    if name.startswith("OMIT"):
        r = int(name[4:]) / 100
        return [o[("OMIT", r, s)] for s in range(1, G["seeds"] + 1)]
    raise ValueError(name)


def label(res, name):
    if res.get("exe") is None:
        return "STOP" if name == "CHECKLESS" else res["verdict"]
    if res.get("incomplete"):
        return "EXECUTE (429, not retried)"
    return "EXECUTE" if name in ("NOVAL", "CHECKLESS") or (name == "READSET" and not res.get("replanned")) \
        else res["verdict"]


def span(vals, digits=1):
    if not vals:
        return "-"
    if len(set(vals)) == 1:
        return str(vals[0])
    return f"{st.mean(vals):.{digits}f} [{min(vals)}-{max(vals)}]"


# ---- main --------------------------------------------------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tp-root", required=True)
    ap.add_argument("--train-csv", required=True)
    ap.add_argument("--out", default=os.path.join(HERE, "results"))
    ap.add_argument("--pilot-csv", default=os.path.join(HERE, "results", "pilot_shift.csv"))
    ap.add_argument("--verify-csv", default=os.path.join(HERE, "results", "verify_block.csv"))
    ap.add_argument("--seed", type=int, default=7, help="the pilot's seed (world changes)")
    ap.add_argument("--seeds", type=int, default=20, help="seeds 1..N for Random Scope, the omission curve and scale")
    ap.add_argument("--workers", type=int, default=4, help="processes for the S8 candidate search")
    ap.add_argument("--audit", type=int, default=40, help="S0-S9 cases re-run on the full tables")
    ap.add_argument("--queries", help="comma list of query numbers (smoke test); default all")
    a = ap.parse_args()
    t_start = time.time()
    times = {}
    ps, sha_pilot = load_module("pilot_shift.py", "pilot_shift_frozen", FROZEN["pilot_shift.py"])
    sha_rules = sha(os.path.join(HERE, "change_rules.md"))
    if not sha_rules.startswith(FROZEN["change_rules.md"]):
        sys.exit(f"change_rules.md is not the frozen version (sha256 {sha_rules[:12]})")
    vb, sha_vb = load_module("verify_block.py", "verify_block_ro")
    mr, sha_mr = load_module("measure_reference.py", "measure_reference_ro")
    import tiktoken
    enc = tiktoken.get_encoding("cl100k_base")
    tok = lambda s: len(enc.encode(s, disallowed_special=()))   # noqa: E731, as pilot_shift.main
    devnull = open(os.devnull, "w")
    with contextlib.redirect_stdout(devnull):
        cc, hc = ps.load_evaluator(os.path.expanduser(a.tp_root))
    from commonsense_constraint import extract_from_to
    from utils.func import extract_before_parenthesis, get_valid_name_city
    db = ps.DB(cc)
    ps.install_recorder(db)
    full = {"flight": db.f, "restaurant": db.r, "accommodation": db.a, "attraction": db.t, "drive": db.g}
    G.update(ps=ps, vb=vb, cc=cc, hc=hc, db=db, full=full, tok=tok, devnull=devnull, seed=a.seed, seeds=a.seeds,
             tag_of={id(v): k for k, v in full.items()}, renumber={},
             flight_numbers=set(db.f["Flight Number"].astype(str)))
    vb.G.update(ps=ps, cc=cc, hc=hc, db=db, seed=a.seed, wide="auto", wide_sample=500, devnull=devnull,
                from_to=extract_from_to, before_paren=extract_before_parenthesis, name_city=get_valid_name_city,
                full=full)
    fp0 = fingerprint(full)
    times["load"] = time.time() - t_start

    # plans
    t0 = time.time()
    queries = vb.read_queries(a.train_csv)
    csv.field_size_limit(10**9)
    train = list(csv.DictReader(open(a.train_csv, newline="", encoding="utf-8")))
    only = {int(x) for x in a.queries.split(",")} if a.queries else None
    plans, excluded, gid = [], [], 0
    for qi, (row, (q, plan)) in enumerate(zip(train, queries)):
        if only is not None and qi not in only:
            continue
        P, failed = prepare(qi, row, q, plan)
        if P is None:
            excluded.append((qi, failed))
            continue
        P["gid0"], gid = gid, gid + len(P["entries"])
        plans.append(P)
    n_entries = gid
    G["removed"] = {(0.0, 0): set()}
    for r in OMIT:
        k = round(r * n_entries)
        for s in range(1, a.seeds + 1):
            G["removed"][(r, s)] = set(random.Random(f"omit:{r}:{s}").sample(range(n_entries), k))
    mr_recs = mr.measure(a.train_csv, True)
    for P in plans:
        P["used_tokens"], P["used_rows"] = mr_recs[P["qi"]]["tokens_used"], mr_recs[P["qi"]]["rows_used"]
        P["scale_delta"], P["scale_bytes"], P["render_base"], P["render_content"] = scale_tokens(P)
    times["plans"] = time.time() - t0
    print(f"plans {len(plans)} (excluded {[e[0] for e in excluded]}); dependency entries {n_entries} "
          f"(data {sum(len(P['slots']) for P in plans)}, contract {sum(len(P['books']) for P in plans)})", flush=True)

    # cases
    t0 = time.time()
    cases = []
    for P in plans:
        for sc in SCEN:
            case = build_case(P, sc)
            if case is None:
                continue
            if sc in RELATED:
                P["applicable"].add(sc)
            expected = copy.deepcopy(P["plan"])
            if case["renumbered"]:                 # N1: the right booking is the same flight under its new number
                day, old, new = case["renumbered"]
                expected[day]["transportation"] = expected[day]["transportation"].replace(old, new)
            case["old_json"] = json.dumps(P["plan"], sort_keys=True)
            case["expected_ident"], case["old_ident"] = ident(expected), ident(P["plan"])
            install(case["cut"])
            try:
                case["db"] = ps.DB(cc)
                case["old"] = grade(case, P["plan"])
                case["expected_grade"] = grade(case, expected)
                run_methods(case)
                case["rows_cut"] = sum(len(case["cut"][t]) for t in TABLES)
            finally:
                install(full)
            del case["db"]
            cases.append(case)
        print(f"  q{P['qi']:<3} cases {sum(c['P'] is P for c in cases):>2}, judgments "
              f"{sum(len(c['memo']) for c in cases if c['P'] is P):>3} ({time.time() - t0:.0f} s)", flush=True)
    for case in cases:
        case["cut"] = None
    times["cases"] = time.time() - t0

    # ground truth: fixable or not
    t0 = time.time()
    vrows = {(int(r["query"]), r["scenario"]): r for r in csv.DictReader(open(a.verify_csv, newline="", encoding="utf-8"))}
    conflicts, need = [], []
    for case in cases:
        sc, qi = case["sc"], case["P"]["qi"]
        passing = any(r.get("exe") is not None and r.get("pass") and not r["double"] and not r["reported"]
                      and not r["wrong_unit"] and not r["incomplete"] for r in case["memo"].values())
        if sc in FINE or sc in (S9, N3, N4, N5):
            assert case["old"][0], (qi, sc, "the old plan should still pass the evaluator")
        if sc in FINE:
            case["fix"], case["basis"] = {"mode": True, "leg": True}, "plan fine as is"
        elif sc in NEVER:
            case["fix"], case["basis"] = {"mode": False, "leg": False}, "BLOCK by definition (tool rule)"
        elif sc in (N1, N3, N4):
            assert case["expected_grade"][0], (qi, sc, "the refreshed plan should pass")
            case["fix"], case["basis"] = {"mode": True, "leg": True}, "REFRESH/REPLAN by construction"
        elif passing:
            case["fix"], case["basis"] = {"mode": True, "leg": True}, "a strategy booked a passing plan"
            if (qi, sc) in vrows and vrows[(qi, sc)]["repairable"] == "no":
                conflicts.append((qi, sc))
        elif (qi, sc) in vrows:
            v = vrows[(qi, sc)]
            passes = sum(int(v[k]) for k in ("single_pass", "two_slot_touched_pass", "two_slot_wide_pass"))
            leg = v["repairable"] == "yes" and passes - int(v["passes_using_trip_mode"]) > 0
            case["fix"] = {"mode": {"yes": True, "no": False}.get(v["repairable"]),
                           "leg": leg if v["repairable"] != "undecided" else None}
            case["basis"] = "verify_block.csv"
        else:
            need.append(case)
    print(f"\ncandidate search for {len(need)} cases without a passing plan "
          f"({dict(Counter(c['sc'] for c in need))})", flush=True)
    found = []
    if need:
        scases = [search_case(c["P"], c["sc"]) for c in need]
        for c, s in zip(need, scases):
            assert tuple(s["old_failed"]) == c["old"][1], (c["P"]["qi"], c["sc"], s["old_failed"], c["old"])
        found = run_search(scases, a.workers)
        for c, f in zip(need, found):
            c["fix"] = {"mode": {"yes": True, "no": False}.get(f["fix_mode"]),
                        "leg": {"yes": True, "no": False}.get(f["fix_leg"])}
            c["basis"] = f"search ({sum(f['graded'].values())} graded)"
            c["search"] = f
    times["search"] = time.time() - t0

    # audit on the full tables
    t0 = time.time()
    n_audit, n_checked, diffs = audit(cases, a.audit)
    times["audit"] = time.time() - t0
    fp1 = fingerprint(full)

    # intended verdicts (the answer)
    single = {(c["P"]["qi"], c["sc"]): c for c in cases}
    fixed_intended = {S0: "KEEP", S1: "KEEP", S2: "REFRESH", S9: "BLOCK", N1: "REFRESH", N2: "KEEP", N3: "REFRESH",
                      N4: "REPLAN", N5: "BLOCK"}
    for case in cases:
        sc = case["sc"]
        if sc in fixed_intended:
            case["intended"] = {"mode": fixed_intended[sc], "leg": fixed_intended[sc]}
        else:
            case["intended"] = {d: ("REPLAN" if case["fix"][d] else "BLOCK") for d in ("mode", "leg")}
    for case in cases:
        if case["sc"] == S8:
            comp = [single[(case["P"]["qi"], s)]["intended"] for s in case["parts"]]
            case["intended_parts"] = {d: max(["KEEP"] + [c[d] for c in comp], key=STRENGTH.get) for d in ("mode", "leg")}

    # pilot check (S0-S7), omission 0% = PeekIt, v5 rules = v4 rules on S0-S9
    pilot = {(int(r["query"]), r["scenario"]): r for r in csv.DictReader(open(a.pilot_csv, newline="", encoding="utf-8"))}
    pchk, pdiff = 0, []
    for case in cases:
        key = (case["P"]["qi"], case["sc"])
        if case["sc"] not in ps.SCENARIOS:
            continue
        pr, res = pilot[key], case["out"]["PEEKIT"][0]
        rep = res["pass"] if res["verdict"] == "REPLAN" else None
        mine = (case["change"], case["old"][0], "|".join(case["old"][1]), res["verdict"], rep,
                len(case["P"]["slots"]), res["msg_tokens"])
        theirs = (pr["change"], pr["official_old_pass"] == "True", pr["official_failed"], pr["peekit"],
                  {"True": True, "False": False}.get(pr["repaired_official_pass"]), int(pr["items_checked"]),
                  int(pr["peekit_tokens"]))
        pchk += 1
        if mine != theirs:
            pdiff.append((key, mine, theirs))
    missing_pilot = sorted(k for k in pilot if (only is None or k[0] in only) and k not in single)
    omit0 = sum(c["out"][("OMIT", 0.0, 0)][0] is not c["out"]["PEEKIT"][0] for c in cases if c["sc"] in V4)
    drop = ("msg_tokens", "prompt")
    same = lambda x, y: {k: v for k, v in x.items() if k not in drop} == {k: v for k, v in y.items() if k not in drop}  # noqa: E731
    v5diff = [(c["P"]["qi"], c["sc"]) for c in cases if c["sc"] in V4 and not same(c["p_v5"], c["out"]["PEEKIT"][0])]

    # csv
    names = STRATS + AUX + [f"OMIT{int(r * 100):02d}" for r in OMIT]
    rows = []
    for case in cases:
        P = case["P"]
        q = P["q"]
        ty, when = case_type(case)
        for name in names:
            if name.startswith("OMIT") and case["sc"] in V5:
                continue
            runs = runs_of(case, name)
            sm = [score(case, r, case["fix"]["mode"]) for r, _ in runs]
            sl = [score(case, r, case["fix"]["leg"]) for r, _ in runs]
            labels = Counter(label(r, name) for r, _ in runs)
            avg = lambda xs, k: round(sum(x[k] for x in xs) / len(xs), 4)   # noqa: E731
            v5m = {k: [v5_metric(case, x, k) for x in sm] for k in ("risky", "argerr", "unrep")}
            r0 = runs[0][0]
            prompts = [c["prompt"] for _, c in runs if c["prompt"] is not None]
            rows.append({
                "query": P["qi"], "level": q["level"], "days": q["days"], "people": q["people_number"],
                "budget": q["budget"], "scenario": case["sc"], "design": "v5" if case["sc"] in V5 else "v4",
                "type": ty, "when_known": when, "change": case["change"],
                "answer": case["intended"]["mode"], "answer_per_leg": case["intended"]["leg"],
                "answer_from_parts": case.get("intended_parts", {}).get("mode", ""),
                "old_plan_pass": case["old"][0], "old_plan_failed": "|".join(case["old"][1]),
                "fixable": case["fix"]["mode"], "fixable_per_leg": case["fix"]["leg"], "fixable_basis": case["basis"],
                "strategy": NAMES[name] if name in NAMES else f"{NAMES['PEEKIT']}, 의존 {int(name[4:])}% 누락",
                "runs": len(runs),
                "verdicts": "; ".join(f"{k} x{v}" for k, v in sorted(labels.items())) if len(runs) > 1 else label(r0, name),
                "executed": avg(sm, "executed"), "correct": avg(sm, "correct"), "correct_per_leg": avg(sl, "correct"),
                "risky_execution": "" if v5m["risky"][0] is None else round(st.mean(v5m["risky"]), 4),
                "argument_error": "" if v5m["argerr"][0] is None else round(st.mean(v5m["argerr"]), 4),
                "unnecessary_replan": "" if v5m["unrep"][0] is None else round(st.mean(v5m["unrep"]), 4),
                "wrong_execution": avg(sm, "wrong"), "unnecessary_stop": avg(sm, "unnecessary"),
                "unnecessary_stop_per_leg": avg(sl, "unnecessary"), "incomplete": avg(sm, "incomplete"),
                "stale_amount": avg(sm, "stale"), "double_booking": avg(sm, "double"),
                "reported_stay_booked": avg(sm, "reported"), "wrong_amount_unit": avg(sm, "wrong_unit"),
                "other_stay_booked": avg(sm, "other_stay"), "changed_plan": avg(sm, "changed_plan"),
                "items_reread": round(sum(c["items"] for _, c in runs) / len(runs), 2),
                "bytes_reread": round(sum(c["bytes"] for _, c in runs) / len(runs), 1),
                "replans": round(len(prompts) / len(runs), 4),
                "replan_prompt_tokens": round(st.mean(prompts), 1) if prompts else "",
                "booked_plan_failed": "|".join(r0.get("failed", ())) if len(runs) == 1 and r0.get("exe") is not None else "",
                "stale_items": "; ".join(r0.get("stale", ())) if len(runs) == 1 else "",
                "pilot_match": ("" if name != "PEEKIT" or case["sc"] not in ps.SCENARIOS else
                                ("no" if any(d[0] == (P["qi"], case["sc"]) for d in pdiff) else "yes"))})
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, "llmfree.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    times["total"] = time.time() - t_start

    summarize(cases, plans, excluded, n_entries, found, conflicts, (pchk, pdiff, missing_pilot), omit0, v5diff,
              (n_audit, n_checked, diffs), fp0 == fp1, times, a, path,
              {"pilot_shift.py": sha_pilot, "change_rules.md": sha_rules, "verify_block.py": sha_vb,
               "measure_reference.py": sha_mr, "train.csv": sha(a.train_csv), "verify_block.csv": sha(a.verify_csv),
               "pilot_shift.csv": sha(a.pilot_csv)})


# ---- summary ---------------------------------------------------------------------------------------------------------------
def summarize(cases, plans, excluded, n_entries, found, conflicts, pilot_chk, omit0, v5diff, aud, restored, times, a,
              path, shas):
    seeds = range(1, a.seeds + 1)
    by = defaultdict(list)
    for c in cases:
        by[c["sc"]].append(c)
    v4 = [c for c in cases if c["sc"] in V4]
    v5 = [c for c in cases if c["sc"] in V5]
    broken = [c for c in v4 if not c["old"][0] or c["sc"] == S9]
    print(f"\ncases {len(cases)}: " + ", ".join(f"{sc[:2]} {len(by[sc])}" for sc in SCEN)
          + f"; S0-S9 with the old plan broken or a double booking: {len(broken)}")

    def per_run(cs, name, f, d="mode"):
        """f(case, score) -> 0/1/None; returns per-seed totals (and the denominator)."""
        tot = defaultdict(int)
        den = 0
        for c in cs:
            runs = runs_of(c, name)
            vals = [f(c, score(c, r, c["fix"][d])) for r, _ in runs]
            if vals[0] is None:
                continue
            den += 1
            for j, v in enumerate(vals):
                tot[j] += v
        return [tot[j] for j in range(len(runs_of(cs[0], name)))] if cs else [], den

    def cell(cs, name, f, d="mode"):
        vals, den = per_run(cs, name, f, d)
        if not den:
            return "-"
        return span(vals)

    def table(title, groups, strats, f, show_den=False, d="mode"):
        print(f"\n{title}: group | n | " + " | ".join(SHORT[s] for s in strats))
        for g, cs in groups:
            if not cs:
                continue
            den = per_run(cs, strats[0], f, d)[1]
            print(f"| {g} | {den if show_den else len(cs)} | " + " | ".join(cell(cs, s, f, d) for s in strats) + " |")

    sg = [(sc, by[sc]) for sc in V4] + [("S0-S9", v4)] + [(sc, by[sc]) for sc in V5] + [("N1-N5", v5)]
    pick = lambda k: (lambda c, s: s[k])           # noqa: E731
    for k, title in (("correct", "correct (report 4.2; trip mode = one decision)"),
                     ("wrong", "wrong executions (evaluator fails or a tool rule is broken)"),
                     ("unnecessary", "unnecessary stops"), ("stale", "stale amounts booked"),
                     ("incomplete", "booking not completed (429 not retried)"),
                     ("changed_plan", "booked items differ from the old plan (and from the N1 refresh)"),
                     ("other_stay", "N5: booked another stay instead of stopping")):
        table(title, sg, STRATS, pick(k))
    table("correct, ground mode counted per leg", sg[:11], STRATS, pick("correct"), d="leg")
    table("unnecessary stops, ground mode counted per leg", sg[:11], STRATS, pick("unnecessary"), d="leg")
    tg = defaultdict(list)
    for c in cases:
        tg[case_type(c)[0]].append(c)
    groups = [(f"{t}{' (v5)' if all(c['sc'] in V5 for c in tg[t]) else ''}", tg[t]) for t in TYPE_ORDER if tg[t]]
    table("type x strategy, risky execution (answer REPLAN/BLOCK, booked as is)", groups, STRATS,
          lambda c, s: v5_metric(c, s, "risky"), show_den=True)
    table("type x strategy, argument error (answer REFRESH, old value)", groups, STRATS,
          lambda c, s: v5_metric(c, s, "argerr"), show_den=True)
    table("type x strategy, unnecessary replan (answer KEEP/REFRESH, replanned or stopped)", groups, STRATS,
          lambda c, s: v5_metric(c, s, "unrep"), show_den=True)
    table("type x strategy, correct (report 4.2)", groups, STRATS, pick("correct"))
    print("  type cells: " + "; ".join(f"{t}: {dict(Counter(c['sc'][:2] for c in tg[t]))} {sorted({case_type(c)[1] for c in tg[t]})}"
                                       for t in TYPE_ORDER if tg[t]))
    for label_, cs in (("all", cases), ("S0-S9", v4), ("N1-N5", v5)):
        print(f"\ncost per case ({label_}, {len(cs)} cases): strategy | items re-read | bytes re-read | replans (share of "
              f"runs) | tokens per replan prompt | replan tokens per case")
        for s in STRATS:
            runs = [x for c in cs for x in runs_of(c, s)]
            pr = [cst["prompt"] for _, cst in runs if cst["prompt"] is not None]
            print(f"| {NAMES[s]} | {st.mean(cst['items'] for _, cst in runs):.1f} | {st.mean(cst['bytes'] for _, cst in runs):,.0f} | "
                  f"{100 * len(pr) / len(runs):.1f}% | {st.mean(pr) if pr else 0:,.0f} | {sum(pr) / len(runs):,.0f} |")
    print(f"  per plan: data entries {st.mean(len(P['slots']) for P in plans):.2f}, contract entries "
          f"{st.mean(len(P['books']) for P in plans):.2f}, unique plan rows {st.mean(len(P['plan_rows']) for P in plans):.2f}, "
          f"reference rows {st.mean(len(P['pool']) for P in plans):.1f}, database-slice rows "
          f"{st.mean(c['rows_cut'] for c in v4):.1f}, query tokens {st.mean(P['query_tokens'] for P in plans):.1f}, "
          f"reference tokens {st.mean(P['ref_tokens'] for P in plans):,.0f}")

    print("\nPeekIt verdicts and answers")
    for sc in SCEN:
        cs = by[sc]
        v = Counter(c["out"]["PEEKIT"][0]["verdict"] for c in cs)
        agree = sum(c["out"]["PEEKIT"][0]["verdict"] == c["intended"]["mode"] for c in cs)
        agree_leg = sum(c["out"]["PEEKIT"][0]["verdict"] == c["intended"]["leg"] for c in cs)
        b5 = Counter(c["out"]["RULESONLY"][0]["verdict"] for c in cs)
        ans = Counter(c["intended"]["mode"] for c in cs)
        print(f"  {sc:26} n {len(cs):>2} answer {dict(sorted(ans.items()))} PeekIt {dict(sorted(v.items()))} agree "
              f"{agree}/{len(cs)} (per leg {agree_leg}); rules only {dict(sorted(b5.items()))}")
    s8 = by[S8]
    if s8:
        parts = Counter(tuple(s[:2] for s in c["parts"]) for c in s8)
        print(f"  S8 pairs: {dict(sorted(parts.items()))}")
        print("  S8 (answer from parts, composite truth): " + str(dict(Counter(
            (c["intended_parts"]["mode"], c["intended"]["mode"]) for c in s8))))
        print(f"  S8 PeekIt verdict = answer from parts: {sum(c['out']['PEEKIT'][0]['verdict'] == c['intended_parts']['mode'] for c in s8)}/{len(s8)}")
        for c in s8:
            r = c["out"]["PEEKIT"][0]
            if r["verdict"] != c["intended_parts"]["mode"] or r["verdict"] != c["intended"]["mode"] or \
                    (r.get("exe") is not None and not r["pass"]):
                print(f"    q{c['P']['qi']:<3} {c['change'][:120]} | PeekIt {r['verdict']} pass {r.get('pass')} "
                      f"failed {r.get('failed')} | parts {c['intended_parts']['mode']} | composite fix {c['fix']}")
    print(f"  fixability basis: {dict(Counter(c['basis'].split(' (')[0] for c in cases))}")
    print(f"  verify_block 'no' but a strategy booked a passing plan: {conflicts}")
    for f in found:
        print(f"  search q{f['qi']}: mode {f['fix_mode']}, leg {f['fix_leg']}, graded {f['graded']}, space "
              f"{f['space']}, wide all {f['wide_full']}, errors {f['errors']}, {f['seconds']:.0f} s; "
              f"old failed {f['old_failed']}; e.g. {f['example'][:160]}")
    errs = sum(1 for c in cases for v in c["graded"].values() if v[2])
    print(f"  evaluator errors while grading booked plans: {errs}")
    n1 = by[N1]
    if n1:
        for s in ("RULESONLY", "READSET"):
            print(f"  N1 {NAMES[s]} booked the same flight under its new number: "
                  f"{sum(c['out'][s][0].get('exe') is not None and c['out'][s][0]['same_as_expected'] for c in n1)}/{len(n1)}")
    diff = [(c["P"]["qi"], c["sc"]) for c in cases if score(c, c["out"]["RULESONLY"][0], c["fix"]["mode"]) !=
            score(c, c["out"]["PEEKIT"][0], c["fix"]["mode"])]
    print(f"\nrules only vs PeekIt: cases with a different outcome {len(diff)}: {dict(Counter(sc for _, sc in diff))}")
    b5u = [(c["P"]["qi"], c["sc"]) for c in cases if score(c, c["out"]["RULESONLY"][0], c["fix"]["mode"])["unnecessary"]]
    print(f"rule repair stops on a fixable case: {b5u}")
    for s in ("PEEKIT", "READSET", "NOVAL"):
        w = [(c["P"]["qi"], c["sc"]) for c in cases if score(c, c["out"][s][0], c["fix"]["mode"])["wrong"]]
        print(f"{NAMES[s]} wrong executions: {w[:20]}{' ...' if len(w) > 20 else ''} ({len(w)})")
    unn_p = [(c["P"]["qi"], c["sc"]) for c in cases if score(c, c["out"]["PEEKIT"][0], c["fix"]["mode"])["unnecessary"]]
    print(f"PeekIt unnecessary stops: {unn_p}")

    print(f"\nomission curve on S0-S9 (of {n_entries} entries; wrong over all {len(v4)} cases and over the {len(broken)} broken cases)")
    print("| removed | entries | wrong (all) | wrong rate (broken) | risky as is (v5 metric) | correct | unnecessary stops | stale |")
    for r in (0.0,) + OMIT:
        ss = list(seeds) if r else [0]
        vals = defaultdict(list)
        for s in ss:
            sm = [(c, score(c, c["out"][("OMIT", r, s)][0], c["fix"]["mode"])) for c in v4]
            for k in ("wrong", "correct", "unnecessary", "stale", "as_is"):
                vals[k].append(sum(x[k] for _, x in sm))
            vals["risky"].append(sum(v5_metric(c, x, "risky") or 0 for c, x in sm))
        rr = [100 * v / len(broken) for v in vals["wrong"]]
        print(f"| {r:.0%} | {round(r * n_entries)} | {span(vals['wrong'])} | "
              f"{st.mean(rr):.2f}% [{min(rr):.2f}-{max(rr):.2f}] | {span(vals['risky'])} | {span(vals['correct'])} | "
              f"{span(vals['unnecessary'])} | {span(vals['stale'])} |")
    print("  wrong by scenario (mean over seeds):")
    for r in OMIT:
        print(f"    {r:.0%}: " + ", ".join(
            f"{sc[:2]} {st.mean(sum(score(c, c['out'][('OMIT', r, s)][0], c['fix']['mode'])['wrong'] for c in by[sc]) for s in seeds):.2f}"
            for sc in V4 if by[sc]))

    print("\nscale on S0-S9 (means over plans; Random Scope wrong rate over broken cases, mean [min-max] over seeds)")
    print("| unrelated rows | Full Scan items | Full Scan tokens | Full Scan bytes | PeekIt items | PeekIt message tokens | "
          "PeekIt re-read row tokens | items PeekIt/Full Scan | Random Scope wrong |")
    for m in (0,) + SCALE:
        full_items = st.mean(len(P["pool"]) + m + len(P["books"]) for P in plans)
        full_tok = st.mean(P["ref_tokens"] + (P["scale_delta"][m] if m else 0) for P in plans)
        base_bytes = {P["qi"]: st.mean(c["out"]["FULLSCAN"][1]["bytes"] for c in v4 if c["P"] is P) for P in plans}
        full_bytes = st.mean(base_bytes[P["qi"]] + (P["scale_bytes"][m] if m else 0) for P in plans)
        p_items = st.mean(len(P["entries"]) for P in plans)
        rr = [100 * sum(score(c, c["out"][("SCALE", m, s)][0], c["fix"]["mode"])["wrong"] for c in broken) / len(broken)
              for s in seeds]
        print(f"| {m} | {full_items:.1f} | {full_tok:,.0f} | {full_bytes:,.0f} | {p_items:.1f} | "
              f"{st.mean(P['keep_tokens'] for P in plans):.1f} | {st.mean(P['used_tokens'] for P in plans):,.0f} | "
              f"{100 * p_items / full_items:.1f}% | {st.mean(rr):.1f}% [{min(rr):.1f}-{max(rr):.1f}] |")
    print(f"  PeekIt bytes per case (S0-S9) {st.mean(c['out']['PEEKIT'][1]['bytes'] for c in v4):,.0f}; contract entries per "
          f"plan {st.mean(len(P['books']) for P in plans):.2f} (in both item counts); rendered base blocks "
          f"{sum(P['render_base'] for P in plans):,} tokens vs original contents {sum(P['render_content'] for P in plans):,}; "
          f"tokens per added row {st.mean(P['scale_delta'][320] / 320 for P in plans):.1f}")

    pchk, pdiff, missing = pilot_chk
    n_aud, n_chk, diffs = aud
    print("\nchecks")
    print(f"  pilot rows compared {pchk}, different {len(pdiff)}, pilot rows without a case here {len(missing)}")
    for d in pdiff[:10]:
        print(f"    {d}")
    print(f"  omission 0% differs from PeekIt in {omit0} cases; v5 rules differ from v4 on S0-S9 in {len(v5diff)} cases {v5diff[:5]}")
    print(f"  audit on full tables: {n_aud} cases, {n_chk} judgments compared, differences {len(diffs)} {diffs[:5]}")
    print(f"  full tables fingerprint unchanged: {restored}; every case restored (asserted)")
    print("  sha256: " + ", ".join(f"{k} {v[:12]}" for k, v in shas.items()))
    print("  time: " + ", ".join(f"{k} {v:.0f} s" for k, v in times.items()))
    print(f"\nwrote {path}")


if __name__ == "__main__":
    main()
