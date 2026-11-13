"""정보 양 실험 분석 (SPEC 10절).

python analyze_volume.py results/v2/runs.jsonl results/volume/runs.jsonl [out.json]
0개 지점은 v2의 경우 2(반복 평균), 10, 50, 200개는 results/volume의 변형 작업(반복 1회)이다.
작업마다 (200개 토큰 - 0개 토큰) / 200 을 더한 항목 하나당 늘어난 토큰으로 보고, 작업 18개 단위로 bootstrap한다.
"""
import json
import math
import random
import re
import sys
from collections import OrderedDict, defaultdict

NAMES = {1: "그대로 이어 하기", 2: "전부 다시 읽기", 3: "확인 지시", 4: "바뀐 것 목록 주기", 5: "PeekIt CheckIt"}


def load(path):
    last = OrderedDict()
    for line in open(path, encoding="utf-8"):
        if line.strip():
            r = json.loads(line)
            last[(r["task"], r["case"], r["method"], r["rep"])] = r
    return [r for r in last.values() if r.get("status") == "ok"]


def wilcoxon(d):
    d = [x for x in d if abs(x) > 1e-12]
    n = len(d)
    if n == 0:
        return 1.0
    order = sorted(range(n), key=lambda i: abs(d[i]))
    ranks = [0.0] * n
    i, tie = 0, 0.0
    while i < n:
        j = i
        while j + 1 < n and abs(abs(d[order[j + 1]]) - abs(d[order[i]])) < 1e-12:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        tie += (j - i + 1) ** 3 - (j - i + 1)
        i = j + 1
    wp = sum(r for r, x in zip(ranks, d) if x > 0)
    mu, var = n * (n + 1) / 4, n * (n + 1) * (2 * n + 1) / 24 - tie / 48
    z = (wp - mu - math.copysign(0.5, wp - mu)) / math.sqrt(var) if var > 0 else 0.0
    return math.erfc(abs(z) / math.sqrt(2))


def main():
    base = [r for r in load(sys.argv[1]) if r["case"] == 2]
    vol = load(sys.argv[2])
    out_path = sys.argv[3] if len(sys.argv) > 3 else None
    tok = defaultdict(list)      # (task, size, method) -> [processed]
    rer = defaultdict(list)
    cor = defaultdict(list)
    for r in base:
        k = (r["task"], 0, r["method"])
        tok[k].append(r["processed_tokens"]); rer[k].append(r.get("reread_tokens") or 0); cor[k].append(bool(r["correct"]))
    for r in vol:
        m = re.match(r"^_vol(\d+)_(.+)$", r["task"])
        if not m or r["case"] != 2:
            continue
        k = (m.group(2), int(m.group(1)), r["method"])
        tok[k].append(r["processed_tokens"]); rer[k].append(r.get("reread_tokens") or 0); cor[k].append(bool(r["correct"]))
    tasks = sorted({k[0] for k in tok})
    sizes = sorted({k[1] for k in tok})
    full = [t for t in tasks if all((t, s, m) in tok for s in sizes for m in NAMES)]
    mean = lambda xs: sum(xs) / len(xs)
    print(f"작업 {len(full)}개, 더한 개수 {sizes}")
    res = {"tasks": full, "sizes": sizes, "by_method": {}, "slope": {}}
    print("\n방법별 처리 토큰 평균 (괄호는 다시 읽은 토큰, 정답 수)")
    for m, name in NAMES.items():
        row = {}
        cells = []
        for s in sizes:
            ts = [mean(tok[(t, s, m)]) for t in full]
            rs = [mean(rer[(t, s, m)]) for t in full]
            cs = [mean(cor[(t, s, m)]) for t in full]
            row[s] = {"tok": mean(ts), "reread": mean(rs), "correct_rate": mean(cs)}
            cells.append(f"{s}개 {mean(ts) / 1000:.1f}k ({mean(rs):.0f}, {sum(cs):.1f}/{len(full)})")
        res["by_method"][m] = row
        print(f"  {name}: " + " | ".join(cells))
    rng = random.Random(20261113)
    smax = max(sizes)
    per = {m: [(mean(tok[(t, smax, m)]) - mean(tok[(t, 0, m)])) / smax for t in full] for m in NAMES}
    print(f"\n더한 항목 하나당 늘어난 처리 토큰 (0개에서 {smax}개, 작업 {len(full)}개 평균, 95% CI)")
    idx = list(range(len(full)))
    samples = [[rng.choice(idx) for _ in idx] for _ in range(10000)]
    for m, name in NAMES.items():
        v = per[m]
        bs = sorted(sum(v[i] for i in s) / len(s) for s in samples)
        res["slope"][m] = {"mean": mean(v), "ci95": (bs[250], bs[9749])}
        print(f"  {name}: {mean(v):.1f} (95% CI {bs[250]:.1f}~{bs[9749]:.1f})")
    d = [a - b for a, b in zip(per[2], per[5])]
    p = wilcoxon(d)
    res["full_minus_peekit"] = {"mean": mean(d), "p": p, "n_full_larger": sum(1 for x in d if x > 0)}
    print(f"\n전부 다시 읽기 - PeekIt CheckIt (항목 하나당 증가량): 평균 {mean(d):.1f}, "
          f"전부 다시 읽기가 더 크게 는 작업 {sum(1 for x in d if x > 0)}/{len(d)}, Wilcoxon p = {p:.2g}")
    red = {s: 1 - res['by_method'][5][s]['tok'] / res['by_method'][2][s]['tok'] for s in sizes}
    res["reduction_vs_full"] = red
    print("PeekIt CheckIt의 전부 다시 읽기 대비 감소율: " + ", ".join(f"{s}개 {100 * v:.1f}%" for s, v in red.items()))
    if out_path:
        json.dump(res, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=list)
        print("저장:", out_path)


if __name__ == "__main__":
    main()
