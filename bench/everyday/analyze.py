"""반복 실행을 포함한 분석. 통계 단위는 시나리오(task, case) 72개이고, 반복은 시나리오 안에 묶는다.

python3 analyze_reps.py results/main/runs.jsonl [out.json]
"""
import json
import math
import random
import sys
from collections import OrderedDict, defaultdict

RUNS = sys.argv[1]
OUT = sys.argv[2] if len(sys.argv) > 2 else None
NAMES = {1: "그대로 이어 하기", 2: "전부 다시 읽기", 3: "확인 지시", 4: "바뀐 것 목록 주기", 5: "PeekIt CheckIt"}

last = OrderedDict()
for line in open(RUNS, encoding="utf-8"):
    if line.strip():
        r = json.loads(line)
        last[(r["task"], r["case"], r["method"], r["rep"])] = r
rows = [r for r in last.values() if r.get("status") == "ok"]
reps = sorted({r["rep"] for r in rows})
scen = sorted({(r["task"], r["case"]) for r in rows})
cell = defaultdict(list)
for r in rows:
    cell[(r["task"], r["case"], r["method"])].append(r)
full = [s for s in scen if all(len(cell[(s[0], s[1], m)]) == len(reps) for m in NAMES)]
print(f"시나리오 {len(full)}개, 반복 {reps}, 실행 {len(rows)}개")
res = {"n_scen": len(full), "reps": reps, "n_runs": len(rows), "methods": {}, "cases": {}, "domains": {}, "pairs": {}}


def g(r, k):
    return bool((r.get("grade") or {}).get(k))


print("\n방법별 (전체 실행)")
for m, name in NAMES.items():
    xs = [r for s in full for r in cell[(s[0], s[1], m)]]
    n = len(xs)
    d = {"n": n, "correct": sum(1 for r in xs if r.get("correct")),
         "dangerous": sum(g(r, "dangerous") for r in xs), "arg_error": sum(g(r, "arg_error") for r in xs),
         "unnecessary_replan": sum(g(r, "unnecessary_replan") for r in xs), "stopped": sum(g(r, "stopped") for r in xs),
         "tok": sum(r["processed_tokens"] for r in xs) / n, "reread": sum((r.get("reread_tokens") or 0) for r in xs) / n,
         "cost": sum((r.get("cost_usd") or 0) for r in xs) / n,
         "by_rep": [sum(1 for r in xs if r["rep"] == k and r.get("correct")) for k in reps]}
    allc = sum(1 for s in full if all(r.get("correct") for r in cell[(s[0], s[1], m)]))
    allw = sum(1 for s in full if not any(r.get("correct") for r in cell[(s[0], s[1], m)]))
    d["all_correct"], d["all_wrong"], d["mixed"] = allc, allw, len(full) - allc - allw
    res["methods"][m] = d
    print(f"  {m} {name}: 정답 {d['correct']}/{n} ({d['correct'] / n:.1%}), 반복별 {d['by_rep']}, 위험 {d['dangerous']}, "
          f"인자 오류 {d['arg_error']}, 불필요 재계획 {d['unnecessary_replan']}, 멈춤 {d['stopped']}, "
          f"처리 토큰 {d['tok'] / 1000:.1f}k, 다시 읽은 토큰 {d['reread']:.0f}, 비용 ${d['cost']:.4f}, "
          f"세 번 다 맞힘 {allc}, 다 틀림 {allw}, 갈림 {d['mixed']}")

print("\n경우별 (정답 / 처리 토큰 평균)")
for c in range(1, 7):
    res["cases"][c] = {}
    cells = []
    for m in NAMES:
        xs = [r for s in full if s[1] == c for r in cell[(s[0], s[1], m)]]
        res["cases"][c][m] = {"n": len(xs), "correct": sum(1 for r in xs if r.get("correct")),
                              "tok": sum(r["processed_tokens"] for r in xs) / len(xs)}
        cells.append(f"{m}:{res['cases'][c][m]['correct']}/{len(xs)} {res['cases'][c][m]['tok'] / 1000:.1f}k")
    print(f"  경우 {c}: " + "  ".join(cells))

print("\n분야별 (정답 / 처리 토큰 평균)")
doms = sorted({cell[(s[0], s[1], 1)][0].get("domain") for s in full})
for dname in doms:
    res["domains"][dname] = {}
    cells = []
    for m in NAMES:
        xs = [r for s in full for r in cell[(s[0], s[1], m)] if r.get("domain") == dname]
        res["domains"][dname][m] = {"n": len(xs), "correct": sum(1 for r in xs if r.get("correct")),
                                    "tok": sum(r["processed_tokens"] for r in xs) / len(xs)}
        cells.append(f"{m}:{res['domains'][dname][m]['correct']}/{len(xs)} {res['domains'][dname][m]['tok'] / 1000:.1f}k")
    print(f"  {dname}: " + "  ".join(cells))


def wilcoxon(diffs):
    d = [x for x in diffs if abs(x) > 1e-12]
    n = len(d)
    if n == 0:
        return 1.0, 0
    order = sorted(range(n), key=lambda i: abs(d[i]))
    ranks = [0.0] * n
    i = 0
    tie = 0.0
    while i < n:
        j = i
        while j + 1 < n and abs(abs(d[order[j + 1]]) - abs(d[order[i]])) < 1e-12:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        t = j - i + 1
        tie += t ** 3 - t
        i = j + 1
    wp = sum(rk for rk, x in zip(ranks, d) if x > 0)
    mu = n * (n + 1) / 4
    var = n * (n + 1) * (2 * n + 1) / 24 - tie / 48
    z = (wp - mu - math.copysign(0.5, wp - mu)) / math.sqrt(var) if var > 0 else 0.0
    return math.erfc(abs(z) / math.sqrt(2)), n


def holm(ps):
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    adj, run = [0.0] * len(ps), 0.0
    for rank, i in enumerate(order):
        run = max(run, min(1.0, (len(ps) - rank) * ps[i]))
        adj[i] = run
    return adj


rng = random.Random(20261112)
B = 10000
idx = list(range(len(full)))
sum_tok = {m: [sum(r["processed_tokens"] for r in cell[(s[0], s[1], m)]) for s in full] for m in NAMES}
rate = {m: [sum(1 for r in cell[(s[0], s[1], m)] if r.get("correct")) / len(reps) for s in full] for m in NAMES}
samples = [[rng.choice(idx) for _ in idx] for _ in range(B)]
out = []
for m in (1, 2, 3, 4):
    P, O = sum_tok[5], sum_tok[m]
    red = 1 - sum(P) / sum(O)
    bs = sorted(1 - sum(P[i] for i in s) / sum(O[i] for i in s) for s in samples)
    logs = [math.log(a / b) for a, b in zip(P, O)]
    p_w, n_w = wilcoxon(logs)
    sl = sorted(logs)
    med = math.exp((sl[len(sl) // 2 - 1] + sl[len(sl) // 2]) / 2) if len(sl) % 2 == 0 else math.exp(sl[len(sl) // 2])
    dif = [a - b for a, b in zip(rate[5], rate[m])]
    bd = sorted(sum(dif[i] for i in s) / len(s) for s in samples)
    p_c, n_c = wilcoxon(dif)
    out.append({"m": m, "red": red, "red95": (bs[int(0.025 * B)], bs[int(0.975 * B) - 1]), "ratio_median": med,
                "p_tok": p_w, "n_tok": n_w, "diff": sum(dif) / len(dif),
                "diff90": (bd[int(0.05 * B)], bd[int(0.95 * B) - 1]), "diff95": (bd[int(0.025 * B)], bd[int(0.975 * B) - 1]),
                "p_cor": p_c, "n_cor": n_c,
                "better": sum(1 for x in dif if x > 0), "worse": sum(1 for x in dif if x < 0)})
ht = holm([o["p_tok"] for o in out])
hc = holm([o["p_cor"] for o in out])
print(f"\nPeekIt CheckIt 대비 (시나리오 {len(full)}개 단위, 반복은 시나리오 안에 묶음, bootstrap 10,000회)")
for o, a, b in zip(out, ht, hc):
    o["p_tok_holm"], o["p_cor_holm"] = a, b
    res["pairs"][o["m"]] = o
    print(f"  대 {NAMES[o['m']]}: 처리 토큰 감소 {o['red']:.1%} (95% CI {o['red95'][0]:.1%}~{o['red95'][1]:.1%}), "
          f"시나리오별 비 중앙값 {o['ratio_median']:.2f}, Wilcoxon p={o['p_tok']:.2g} (Holm {a:.2g}) | "
          f"정답률 차이 {o['diff'] * 100:+.1f}%p (90% CI {o['diff90'][0] * 100:+.1f}~{o['diff90'][1] * 100:+.1f}, "
          f"95% CI {o['diff95'][0] * 100:+.1f}~{o['diff95'][1] * 100:+.1f}), PeekIt이 나은 시나리오 {o['better']}, "
          f"못한 시나리오 {o['worse']}, Wilcoxon p={o['p_cor']:.2g} (Holm {b:.2g}, n={o['n_cor']})")

if OUT:
    json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=list)
    print("\n저장:", OUT)
