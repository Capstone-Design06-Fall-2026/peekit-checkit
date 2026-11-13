"""Experiment 1: what the API budget buys (run-count table).

    ~/projects/TravelPlanner/.venv/bin/python -I research/travelplanner/budget.py \
        --data DATA_DIR --prompts PROMPTS_PY --pilot research/travelplanner/results/pilot_shift.csv

DATA_DIR has TravelPlanner train.csv and validation.csv (Hugging Face osunlp/TravelPlanner).
PROMPTS_PY is TravelPlanner's agents/prompts.py, parsed with ast, never imported.

Sizes are measured on the real inputs with cl100k. Claude's tokenizer is not available offline, so
Claude sizes are cl100k x CLAUDE_FACTOR. Numbers marked ASSUME are guesses: replace them with the
`usage` the APIs return in the 5-query smoke run, then run this again.
Prices are list prices per million tokens, checked 2026-11-09 on
platform.claude.com/docs/en/about-claude/pricing and developers.openai.com/api/docs/pricing.
Batch halves input and output on both; agent loops (B3) cannot use batch.
"""
import argparse
import ast
import csv
import statistics as st
from collections import Counter, defaultdict

import tiktoken

ENC = tiktoken.get_encoding("cl100k_base")
PRICES = {  # input, output, cache write (5 min), cache read
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),  # prompts up to 100k tokens
    "gpt-5.4-mini": (0.75, 4.50, 0.75, 0.075),      # OpenAI has no cache-write premium
    "gpt-5.4": (2.50, 15.00, 2.50, 0.25),
}
BUDGET = {"claude": 50.0, "gpt": 30.0}
RESERVE = 0.2          # kept back for the smoke run, prompt fixes and reruns
CLAUDE_FACTOR = 1.3    # ASSUME Claude tokens per cl100k token
B4_ROUNDS = 1.5        # ASSUME checker-feedback rounds per broken plan (cap 3)
START_ROUNDS = 1.9     # ASSUME calls per starting plan: 1 + 0.6 + 0.6 * 0.5 (cap 3)
START_YIELD = 0.5      # ASSUME share of validation queries that end with a plan the evaluator passes
TOOL_CALL = 80         # ASSUME output tokens per tool call in B3
TOOLS_PER_TURN = 1     # ASSUME B3 makes one tool call per turn (the expensive case)
TURN_LIMIT = 20        # same turn limit for every method
FIXED = dict(b2=60, b4=150, b3=900, p=350, a2=100, reg=400, dep=30, cand=10)  # ASSUME prompt parts

LLM_CONDITIONS = ["B1", "B2", "B3", "B4", "P", "P_agent", "A2"]
DESIGN = [  # model, query set, conditions, repeats, thinking/reasoning tokens per call (ASSUME, billed as output), purpose
    ("gpt-5.4", "val", ["start"], 1, 3000, "starting plans for validation queries (all 180 tried)"),
    ("claude-haiku-5-5", "all", ["B1", "B2", "B4", "P", "P_agent", "A2"], 3, 0, "main tests"),
    ("claude-haiku-5-5", "all", ["B3"], 1, 0, "main tests: B3 is an agent loop, once"),
    ("claude-sonnet-5-5", "human", ["B2", "B3", "B4", "P", "P_agent"], 1, 0, "stronger model, same direction?"),
    ("gpt-5.4-mini", "human", ["B1", "B2", "B4", "P", "P_agent"], 1, 800, "RQ4: another vendor"),
]


def tok(s):
    return len(ENC.encode(s, disallowed_special=()))


def planner_instruction(path):
    for node in ast.parse(open(path, encoding="utf-8").read()).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "PLANNER_INSTRUCTION":
            return node.value.value.replace("{text}", "").replace("{query}", "")
    raise SystemExit("PLANNER_INSTRUCTION not found in " + path)


def plan_text(days):
    keys = [("current_city", "Current City"), ("transportation", "Transportation"), ("breakfast", "Breakfast"),
            ("attraction", "Attraction"), ("lunch", "Lunch"), ("dinner", "Dinner"), ("accommodation", "Accommodation")]
    return "\n\n".join(f"Day {d['days']}:\n" + "\n".join(f"{n}: {d.get(k) or '-'}" for k, n in keys) for d in days)


def measure(path):
    out = []
    for row in csv.DictReader(open(path, newline="", encoding="utf-8")):
        items = ast.literal_eval(row["reference_information"])
        lines = [l for it in items if "There is no" not in it.get("Content", "")
                 for l in it.get("Content", "").split("\n")[1:] if l.strip()]
        rec = dict(R=tok(row["reference_information"]), Q=tok(row["query"]), days=int(row["days"]),
                   items=[tok(it.get("Description", "") + "\n" + it.get("Content", "")) for it in items],
                   row=st.mean(tok(l) for l in lines) if lines else 0.0)
        if row.get("annotated_plan"):
            parts = ast.literal_eval(row["annotated_plan"])
            days = [d for d in next(p for p in parts if isinstance(p, list)) if isinstance(d, dict) and "days" in d]
            rec["P"] = tok(plan_text(days))
        out.append(rec)
    return out


def pilot(path):
    verdicts, used, msg = defaultdict(Counter), {}, defaultdict(list)
    for r in csv.DictReader(open(path, newline="", encoding="utf-8")):
        q = int(r["query"])
        verdicts[q][r["peekit"]] += 1
        used[q] = int(r["items_checked"])
        msg[r["peekit"]].append(int(r["peekit_tokens"]))
    return verdicts, used, {k: st.mean(v) for k, v in msg.items()}


def batch_calls(cond, s, v, used, msg, instr):
    """(number of calls, input tokens per call, output tokens per call) for one query, batchable."""
    n = sum(v.values())
    replan, broken = v["REPLAN"], v["REPLAN"] + v["BLOCK"]
    changed = broken + v["REFRESH"]
    full, P, cand = instr + s["R"] + s["Q"], s["P"], FIXED["cand"] * s["row"]
    fix = FIXED["p"] + s["Q"] + P + msg["REPLAN"] + cand
    if cond == "B1":
        return [(n, full, P)]
    if cond == "B2":
        return [(n, full + P + FIXED["b2"], P)]
    if cond == "B4":
        return [(broken * B4_ROUNDS, full + P + FIXED["b4"], P)]
    if cond == "P":
        return [(replan, fix, P)]
    if cond == "P_agent":  # the agent registers its own dependencies once, then the same repairs
        return [(1, FIXED["reg"] + s["R"] + s["Q"] + P, FIXED["dep"] * used), (replan, fix, P)]
    if cond == "A2":  # no verdict types: any change to a used item means replan
        return [(changed, FIXED["p"] + s["Q"] + P + FIXED["a2"] + cand, P)]
    if cond == "start":
        later = (START_ROUNDS - 1) / START_ROUNDS * (P + FIXED["b4"])
        return [(START_ROUNDS, full + later, P)]
    return []


def b3_loop(s, per_turn=TOOLS_PER_TURN):
    """One B3 run: tool calls re-read every reference item, the prefix is a cache hit each turn."""
    ctx = write = FIXED["b3"] + s["Q"] + s["P"]
    read = out = 0
    items = s["items"][:(TURN_LIMIT - 1) * per_turn]
    for i in range(0, len(items), per_turn):
        new = sum(TOOL_CALL + r for r in items[i:i + per_turn])
        read, out = read + ctx, out + TOOL_CALL * len(items[i:i + per_turn])
        write, ctx = write + new, ctx + new
    return dict(write=write, read=read + ctx, out=out + s["P"], calls=-(-len(items) // per_turn) + 1, peak=ctx)


def cost(model, inp=0.0, out=0.0, write=0.0, read=0.0, calls=0.0, batch=True, reasoning=0):
    pin, pout, pw, pr = PRICES[model]
    f = CLAUDE_FACTOR if model.startswith("claude") else 1.0
    d = 0.5 if batch else 1.0
    return (f * inp * pin * d + (f * out + reasoning * calls) * pout * d + f * write * pw + f * read * pr) / 1e6


def query_cost(model, cond, s, v, used, msg, instr, reasoning=0, per_turn=TOOLS_PER_TURN):
    """Dollars, calls, LLM tokens (in + out, cl100k) and the largest prompt for one query, one condition."""
    if cond == "B3":
        n = sum(v.values())
        b = b3_loop(s, per_turn)
        dollars = n * cost(model, out=b["out"], write=b["write"], read=b["read"], calls=b["calls"], batch=False,
                           reasoning=reasoning)
        return dollars, n * b["calls"], n * (b["write"] + b["read"] + b["out"]), b["peak"]
    dollars = calls = tokens = peak = 0.0
    for k, i, o in batch_calls(cond, s, v, used, msg, instr):
        dollars += cost(model, inp=k * i, out=k * o, calls=k, reasoning=reasoning)
        calls, tokens, peak = calls + k, tokens + k * (i + o), max(peak, i)
    return dollars, calls, tokens, peak


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--prompts", required=True)
    ap.add_argument("--pilot", required=True)
    a = ap.parse_args()

    instr = tok(planner_instruction(a.prompts))
    train, val = measure(f"{a.data}/train.csv"), measure(f"{a.data}/validation.csv")
    verdicts, used, msg = pilot(a.pilot)
    per_day = st.mean(t["P"] / t["days"] for t in train)
    used_per_day = st.mean(used[q] / train[q]["days"] for q in verdicts)
    mean_v = Counter({k: sum(verdicts[q][k] for q in verdicts) / len(verdicts) for k in msg})
    for s in val:
        s["P"] = per_day * s["days"]
    human = [(train[q], verdicts[q], used[q]) for q in sorted(verdicts)]
    val_q = [(s, mean_v, used_per_day * s["days"]) for s in val]
    n_val = round(len(val) * START_YIELD)

    print(f"planner instruction {instr} tokens (cl100k); Claude sizes x{CLAUDE_FACTOR}")
    for name, rows in (("train (44 human plans)", [train[q] for q in verdicts]), ("validation (180)", val)):
        print(f"  {name:24} reference info mean {st.mean(r['R'] for r in rows):7,.0f}  "
              f"max {max(r['R'] for r in rows):7,}  items mean {st.mean(len(r['items']) for r in rows):4.1f}  "
              f"plan mean {st.mean(r['P'] for r in rows):5,.0f}")
    print(f"  cases per query {sum(mean_v.values()):.2f}: " + ", ".join(f"{k} {v:.2f}" for k, v in sorted(mean_v.items())))
    print(f"  validation queries kept as starting plans (ASSUME {START_YIELD:.0%}): {n_val}\n")

    def run(model, qset, cond, reasoning=0, per_turn=TOOLS_PER_TURN):
        if qset == "human":
            parts = [query_cost(model, cond, *h, msg, instr, reasoning, per_turn) for h in human]
            return [sum(p[i] for p in parts) for i in range(3)] + [max(p[3] for p in parts)]
        parts = [query_cost(model, cond, *x, msg, instr, reasoning, per_turn) for x in val_q]
        scale = 1 if (qset == "val" and cond == "start") else n_val / len(val_q)
        tot = [scale * sum(p[i] for p in parts) for i in range(3)] + [max(p[3] for p in parts)]
        if qset == "all":
            h = run(model, "human", cond, reasoning, per_turn)
            tot = [tot[i] + h[i] for i in range(3)] + [max(tot[3], h[3])]
        return tot

    queries = {"human": len(human), "val": len(val), "all": len(human) + n_val}
    spent = Counter()
    print(f"{'model':18} {'queries':>7} {'repeat':>6}  {'condition':9} {'calls':>8} {'M tokens':>8} {'USD':>7}  purpose")
    for model, qset, conds, rep, reasoning, why in DESIGN:
        for c in conds:
            dollars, calls, tokens, peak = run(model, qset, c, reasoning)
            spent[model.split("-")[0]] += rep * dollars
            print(f"{model:18} {queries[qset]:7} {rep:6}  {c:9} {rep * calls:8,.0f} {rep * tokens / 1e6:8.2f} "
                  f"{rep * dollars:7.2f}  {why if c == conds[0] else ''}")
            if model.startswith("claude-haiku") and peak * CLAUDE_FACTOR > 100_000:
                print("    !! a Haiku prompt goes over 100k tokens: higher price applies")
    print()
    for vendor, b in BUDGET.items():
        use = b * (1 - RESERVE)
        print(f"{vendor:6} planned {spent[vendor]:6.2f} USD of {use:.2f} usable ({b:.0f} minus {RESERVE:.0%} reserve)"
              f" -> {'fits' if spent[vendor] <= use else 'OVER'}")
    one, three = run("claude-sonnet-5-5", "human", "B3")[0], run("claude-sonnet-5-5", "human", "B3", 0, 3)[0]
    print(f"B3 with 3 tool calls per turn instead of 1: {three:.2f} USD instead of {one:.2f} (Sonnet, 44 queries)")

    print("\nLLM tokens per case (cl100k, in + out), human-plan queries:")
    n_cases = sum(sum(v.values()) for v in verdicts.values())
    for c in LLM_CONDITIONS:
        print(f"  {c:8} {run('claude-haiku-5-5', 'human', c)[2] / n_cases:9,.0f}")


if __name__ == "__main__":
    main()
