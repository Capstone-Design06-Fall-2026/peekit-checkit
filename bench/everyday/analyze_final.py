"""마지막 크레딧 실험(prereg/2026-12-12.md)의 분석. 표준 라이브러리만 쓴다.

    python analyze_final.py [--results results] [--out results/final_report.md] [--csv results/final_runs.csv]

결과 폴더 이름은 <실험>-<모델>-s<계획>이다(f2-claude-opus-5-5-s1). 확장(탐색)은 f2e, f4e로 시작한다. F3은 F2 폴더 안의 방법 7이다.
같은 (작업, 경우, 방법, 반복)은 runs.jsonl의 마지막 줄을 쓰고, status가 ok인 실행만 센다(API 오류만 ok가 아님).
짝은 (모델, 작업, 경우, 계획, 반복)이 같은 두 실행이고, bootstrap은 (모델, 작업, 계획)을 묶음으로 다시 뽑는다.
F6(rejudge.py)의 rejudge.jsonl이 폴더에 있으면 검증 서버만의 판정 정확도도 적는다.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import os
import random
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from statistics import median

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from agent import price  # noqa: E402

HYPOTHESES = ("H1-F2", "H2-F2", "H1-F1", "H2-F1", "H3", "H4-F2")  # 사전 등록한 확증 가설. Holm은 늘 6개로 보정함
HIGH = ("claude-opus-5-5", "claude-sonnet-5-5", "gpt-6.2-sol", "gpt-6.1-terra")
LOW = ("claude-haiku-5-5", "gpt-6-luna")
SHORT = {"claude-opus-5-5": "opus", "claude-sonnet-5-5": "sonnet", "claude-haiku-5-5": "haiku",
         "gpt-6.2-sol": "sol", "gpt-6.1-terra": "terra", "gpt-6-luna": "luna"}
B = 10_000
MARGIN = -0.05
DIR = re.compile(r"(f\de?)-(.+)-(s\d+)$")


# 기록 읽기 -------------------------------------------------------------------------------------
def read_jsonl(path: str) -> list[dict]:
    out = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    return out


def load(results: str) -> tuple[list[dict], list[dict], dict, list[dict]]:
    """(ok인 실행, ok가 아닌 실행, 폴더별 1회차 기록, F6 판정)."""
    ok, bad, phase1, rejudge = [], [], {}, []
    for d in sorted(glob.glob(os.path.join(results, "f*-*-s*"))):
        m = DIR.match(os.path.basename(d))
        if not m or not os.path.isdir(d):
            continue
        exp, model, plan = m.groups()
        name = os.path.basename(d)
        last = {}
        for r in read_jsonl(os.path.join(d, "runs.jsonl")):
            last[(r.get("task"), r.get("case"), r.get("method"), r.get("rep"))] = r
        pre = {}
        p1 = read_jsonl(os.path.join(d, "phase1.jsonl"))
        for p in p1:
            if p.get("accepted"):
                pre[p["task"]] = (p.get("preprocess") or {}).get("cost_usd") or 0.0
        phase1[name] = p1
        try:
            with open(os.path.join(d, "sessions.json"), encoding="utf-8") as f:
                sessions = json.load(f)
        except (OSError, ValueError):
            sessions = {}
        invalid = {t for t, s in sessions.items() if (s.get("registration") or {}).get("invalid")}
        reg_error = {t: "; ".join(((sessions[t].get("registration") or {}).get("preprocess") or {}).get("errors") or [])
                     for t in invalid}
        n5 = Counter(r["task"] for r in last.values() if r.get("method") in (5, 7) and r.get("status") == "ok")
        for r in last.values():
            r = dict(r, exp=exp, model=r.get("model") or model, plan=plan, dir=name,
                     reg_invalid=r.get("task") in invalid and r.get("method") in (5, 7),
                     reg_error=reg_error.get(r.get("task"), "") if r.get("method") in (5, 7) else "")
            r["lenient"] = bool(r.get("correct")) or r.get("outcome") == "stopped"
            (ok if r.get("status") == "ok" else bad).append(r)
        prefix_fix([r for r in ok if r["dir"] == name])
        for r in ok:
            if r["dir"] != name:
                continue
            if r.get("method") in (5, 7) and r.get("cost_adj") is not None:
                # 1회차 전처리를 계획마다 한 번만 센 비용 (기본 cost_usd는 방법 5 실행마다 다시 셈)
                c = pre.get(r["task"], 0.0)
                r["cost_once"] = r["cost_adj"] - c + c / max(1, n5[r["task"]])
            else:
                r["cost_once"] = r.get("cost_adj")
        mixed = sorted(t for t, s in sessions.items()
                       if ((s.get("registration") or {}).get("preprocess") or {}).get("attempts", 0)
                       > len(s.get("preprocess_usages") or []))
        meta = read_jsonl(os.path.join(d, "meta.jsonl"))
        COMPLETE[name] = {"sessions": set(sessions), "mixed": mixed, "meta": meta, "phase1": p1,
                          "runs": list(last.values())}
        for j in read_jsonl(os.path.join(d, "rejudge.jsonl")):
            rejudge.append(dict(j, exp=exp, model=model, plan=plan, dir=name))
    return ok, bad, phase1, rejudge


COMPLETE: dict = {}


def start_time(r: dict) -> float:
    try:
        return datetime.strptime(r["time"], "%Y-%m-%d %H:%M:%S").timestamp() - float(r.get("wall_s") or 0)
    except (KeyError, TypeError, ValueError):
        return math.inf


def prefix_fix(runs: list[dict]) -> None:
    """cost_adj: 1회차 공통 앞부분의 캐시 쓰기를 어느 방법에도 매기지 않은 비용 (바꾼 기록 12/12).
    2회차 실행은 모두 같은 1회차 대화에서 갈라져 나와, (폴더, 과제, 방법, 반복)에서 가장 먼저 시작한 실행이 그 앞부분을
    새로 쓴다(Anthropic은 캐시 쓰기, OpenAI는 캐시 없는 입력). 누가 내는지는 실행 순서와 시각이 정하므로, 그 실행이
    나머지 실행의 중앙값보다 더 쓴 토큰을 캐시 읽기 값으로 다시 매긴다. 실행이 3개 미만인 묶음은 그대로 둔다."""
    groups = defaultdict(list)
    for r in runs:
        r["prefix_tokens"], r["cost_adj"] = 0, r.get("cost_usd")
        groups[(r["dir"], r["task"], r["method"], r["rep"])].append(r)
    for g in groups.values():
        if len(g) < 3:
            continue
        first, *rest = sorted(g, key=start_time)
        openai = str(first.get("model", "")).startswith("gpt")
        key = "input_tokens" if openai else "cache_creation_input_tokens"
        x = lambda r: int((r.get("usage") or {}).get(key) or 0)  # noqa: E731
        extra = max(0, x(first) - median(x(r) for r in rest))
        p = price(str(first.get("model")), 0)
        if extra and p and first.get("cost_usd") is not None:
            first["prefix_tokens"] = extra
            first["cost_adj"] = first["cost_usd"] - extra * ((p[0] if openai else p[1]) - p[2]) / 1e6


# 통계 -----------------------------------------------------------------------------------------
def binom_cdf(k: int, n: int, p: float) -> float:
    """항을 로그로 더한다. math.comb(n, i)를 그대로 곱하면 n이 수천(F6 묶음)일 때 실수로 바꿀 수 없다."""
    if p <= 0.0:
        return 1.0 if k >= 0 else 0.0
    if p >= 1.0:
        return 1.0 if k >= n else 0.0
    lp, lq, ln = math.log(p), math.log1p(-p), math.lgamma(n + 1)
    return min(1.0, sum(math.exp(ln - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq)
                        for i in range(0, k + 1)))


def bisect(f, lo=0.0, hi=1.0, it=80):
    for _ in range(it):
        mid = (lo + hi) / 2
        if f(mid):
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def clopper(k: int, n: int, conf: float = 0.95) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    a = (1 - conf) / 2
    lo = 0.0 if k == 0 else bisect(lambda p: 1 - binom_cdf(k - 1, n, p) >= a)
    hi = 1.0 if k == n else bisect(lambda p: binom_cdf(k, n, p) <= a)
    return lo, hi


def upper_zero(n: int, conf: float = 0.95) -> float:
    return 1 - (1 - conf) ** (1 / n) if n else 1.0


def mcnemar(b: int, c: int) -> dict:
    """b: 앞 방법만 맞힘, c: 뒤 방법만 맞힘. exact 양측과 '앞이 더 낫다' 단측."""
    n = b + c
    if n == 0:
        return {"b": b, "c": c, "p2": 1.0, "p_greater": 1.0}
    p_greater = 1 - binom_cdf(b - 1, n, 0.5)
    p2 = min(1.0, 2 * binom_cdf(min(b, c), n, 0.5))
    return {"b": b, "c": c, "p2": p2, "p_greater": p_greater}


def holm(ps: list[float]) -> list[float]:
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    adj, run = [0.0] * len(ps), 0.0
    for rank, i in enumerate(order):
        run = max(run, min(1.0, (len(ps) - rank) * ps[i]))
        adj[i] = run
    return adj


def quant(vals: list[float], q: float) -> float:
    if not vals:
        return float("nan")
    x = q * (len(vals) - 1)
    lo, hi = math.floor(x), math.ceil(x)
    return vals[lo] + (vals[hi] - vals[lo]) * (x - lo)


def num(r: dict, field: str) -> float:
    v = r.get(field)
    return float(bool(v)) if field in ("correct", "lenient") else float(v or 0)


def boot(pairs: list[tuple[dict, dict]], field: str, kind: str, seed: int = 0) -> dict:
    """짝 목록의 비(ratio: 합 a / 합 b) 또는 평균 차이(diff: (합 a - 합 b) / 짝 수)와 묶음 bootstrap 구간.
    묶음마다 합을 먼저 내 두고 묶음을 다시 뽑는다."""
    agg: dict = defaultdict(lambda: [0.0, 0.0, 0])
    for a, b in pairs:
        s = agg[(a["dir"], a["task"])]
        s[0] += num(a, field)
        s[1] += num(b, field)
        s[2] += 1
    keys = sorted(agg)
    rows = [agg[k] for k in keys]

    def stat(sa, sb, n):
        if kind == "ratio":
            return sa / sb if sb else None
        return (sa - sb) / n if n else None

    est = stat(sum(r[0] for r in rows), sum(r[1] for r in rows), sum(r[2] for r in rows)) if rows else None
    rng = random.Random(seed)
    vals = []
    for _ in range(B if rows else 0):
        sa = sb = 0.0
        n = 0
        for _ in rows:
            r = rows[rng.randrange(len(rows))]
            sa += r[0]
            sb += r[1]
            n += r[2]
        v = stat(sa, sb, n)
        if v is not None:
            vals.append(v)
    vals.sort()
    return {"est": est, "lo": quant(vals, 0.025), "hi": quant(vals, 0.975), "vals": vals,
            "n_pairs": len(pairs), "n_clusters": len(keys)}


def p_beyond(vals: list[float], test) -> float:
    return (sum(1 for v in vals if test(v)) + 1) / (len(vals) + 1)


# 짝과 표 ----------------------------------------------------------------------------------------
def pairs(runs: list[dict], a: int, b: int, keep=lambda r: True) -> list[tuple[dict, dict]]:
    idx = {(r["dir"], r["task"], r["case"], r["rep"], r["method"]): r for r in runs if keep(r)}
    out = []
    for (d, task, case, rep, method), r in sorted(idx.items(), key=lambda kv: str(kv[0])):
        if method == a and (d, task, case, rep, b) in idx:
            out.append((r, idx[(d, task, case, rep, b)]))
    return out


def pct(x) -> str:
    return "-" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{100 * x:.1f}%"


def pp(x) -> str:
    return "-" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{100 * x:+.1f}%p"


def ci(b: dict, f=pp) -> str:
    return f"{f(b['est'])} [{f(b['lo'])}, {f(b['hi'])}]"


def ratio_ci(b: dict) -> str:
    return "-" if b["est"] is None else f"{b['est']:.3f} [{b['lo']:.3f}, {b['hi']:.3f}]"


def table(head: list[str], rows: list[list]) -> list[str]:
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return out + [""]


def first_verdict(r: dict):
    return (r.get("peekit_verdicts") or [None])[0]


def fv_class(r: dict) -> str:
    """방법 5(또는 7) 실행의 첫 판정 갈래."""
    fv, want = first_verdict(r), r.get("verdict")
    if r.get("reg_invalid"):
        return "등록 실패"
    if fv is None:
        return "안 부름"
    if fv == want:
        return "맞음"
    if fv == "KEEP":
        return "KEEP으로 놓침"
    if fv == "BLOCK":
        return "필요 없는 BLOCK"
    return "그 밖"


def failure(r: dict) -> tuple[str, str]:
    """방법 5(또는 7) 오답 한 건의 원인 (큰 갈래, 세부)."""
    c = fv_class(r)
    if c == "등록 실패":
        if "(조건 contains" in r.get("reg_error", ""):
            return "0 1회차 등록 실패", "글자열에 contains (엔진이 목록만 봄, 제품 버그)"
        return "0 1회차 등록 실패", "전처리가 낸 규칙 오류"
    if c == "안 부름":
        return "3 peekit_check 안 부름", r.get("outcome", "")
    if c != "맞음":
        return "1 판정 오류", f"{c} (정답 {r.get('verdict')}, 첫 판정 {first_verdict(r)})"
    return "2 판정 맞고 실행이 틀림", r.get("outcome", "")


def dangerous(r: dict) -> bool:
    return bool((r.get("grade") or {}).get("dangerous"))


def high(exp):
    return lambda r: r["exp"] == exp and r["model"] in HIGH and r["rep"] == 1


def mc_of(ps: list[tuple[dict, dict]]) -> dict:
    return mcnemar(sum(bool(x["correct"]) and not y["correct"] for x, y in ps),
                   sum(bool(y["correct"]) and not x["correct"] for x, y in ps))


def acc_pair(ps: list[tuple[dict, dict]]) -> str:
    return (f"정답 {pct(sum(bool(x['correct']) for x, _ in ps) / len(ps))} 대 "
            f"{pct(sum(bool(y['correct']) for _, y in ps) / len(ps))}")


# 보고서 ---------------------------------------------------------------------------------------
def basic(runs: list[dict], bad: list[dict], exp: str) -> list[str]:
    rs = [r for r in runs if r["exp"] == exp]
    L = [f"## {exp} 기본 표", ""]
    rows = []
    for model in [m for m in HIGH + LOW if any(r["model"] == m for r in rs)]:
        for method in sorted({r["method"] for r in rs if r["model"] == model}):
            g = [r for r in rs if r["model"] == model and r["method"] == method]
            n = len(g)
            cost = sum(r.get("cost_usd") or 0 for r in g)
            k = sum(bool(r["correct"]) for r in g)
            adj = sum(r.get("cost_adj") or 0 for r in g)
            rows.append([SHORT.get(model, model), method, n, f"{k} ({pct(k / n)})", sum(dangerous(r) for r in g),
                         sum(1 for r in g if r.get("unfinished")), f"${cost:.2f}", f"{1000 * cost / n:.2f}",
                         f"{1000 * adj / k:.2f}" if k else "-",
                         f"{sum(r.get('main_processed_tokens') or 0 for r in g) / n:,.0f}",
                         f"{sum(r.get('n_read') or 0 for r in g) / n:.2f}", len({r['plan'] for r in g})])
    L += table(["모델", "방법", "실행", "정답", "위험", "끝내지 못함", "비용", "1,000회당 $", "정답 1,000개당 $(보정)",
                "주 모델 토큰/회",
                "읽은 항목/회", "계획"], rows)
    nb = Counter((SHORT.get(r.get("model"), r.get("model")), r.get("method")) for r in bad if r["exp"] == exp)
    if nb:
        L += ["뺀 실행(API 오류): " + ", ".join(f"{m} 방법 {k} {v}개" for (m, k), v in sorted(nb.items(), key=str)), ""]
    return L


def confirm(runs: list[dict]) -> list[str]:
    L = ["## 확증 가설", ""]
    hyp = []
    for exp in ("f2", "f1"):
        ps = pairs(runs, 5, 2, high(exp))
        if ps:
            c, raw = boot(ps, "cost_adj", "ratio"), boot(ps, "cost_usd", "ratio")
            hyp.append((f"H1-{exp.upper()}", f"비용 5/2 = {ratio_ci(c)} (보정 전 {ratio_ci(raw)})",
                        p_beyond(c["vals"], lambda v: v >= 1),
                        f"짝 {c['n_pairs']}, 묶음 {c['n_clusters']}"))
            a, mc = boot(ps, "correct", "diff"), mc_of(ps)
            hyp.append((f"H2-{exp.upper()}", f"{acc_pair(ps)}, 차이 {ci(a)}, 한쪽만 맞힘 5:{mc['b']} 2:{mc['c']}",
                        p_beyond(a["vals"], lambda v: v <= MARGIN), f"짝 {a['n_pairs']}, 묶음 {a['n_clusters']}"))
    ps = pairs(runs, 5, 3, lambda r: r["exp"] == "f4" and r["model"] == "claude-haiku-5-5" and r["rep"] == 1)
    if ps:
        a, mc = boot(ps, "correct", "diff"), mc_of(ps)
        hyp.append(("H3", f"{acc_pair(ps)}, 차이 {ci(a)}, 한쪽만 맞힘 5:{mc['b']} 3:{mc['c']} "
                    f"(exact McNemar 단측 p={mc['p_greater']:.4f}, 보고만)", p_beyond(a["vals"], lambda v: v <= 0),
                    f"짝 {a['n_pairs']}, 묶음 {a['n_clusters']}"))
    ps = pairs(runs, 5, 3, high("f2"))
    if ps:
        a, mc = boot(ps, "correct", "diff"), mc_of(ps)
        hyp.append(("H4-F2", f"{acc_pair(ps)}, 차이 {ci(a)}, 한쪽만 맞힘 5:{mc['b']} 3:{mc['c']}",
                    p_beyond(a["vals"], lambda v: v <= MARGIN), f"짝 {a['n_pairs']}, 묶음 {a['n_clusters']}"))
    have = {h[0] for h in hyp}
    hyp += [(name, "자료 없음", 1.0, "-") for name in HYPOTHESES if name not in have]
    hyp.sort(key=lambda h: HYPOTHESES.index(h[0]))
    if hyp:
        adj = holm([h[2] for h in hyp])
        L += table(["가설", "결과 [95% 구간]", "단측 p", "Holm p", "판정", "n"],
                   [[h[0], h[1], f"{h[2]:.4f}", f"{q:.4f}", "지지" if q < 0.05 else "지지 안 됨", h[3]]
                    for h, q in zip(hyp, adj)])
        L += [f"- 사전 등록한 가설 {len(HYPOTHESES)}개로 Holm 보정함(자료가 없는 가설은 p=1). H1의 비용은 1회차 공통 앞부분의 "
              f"캐시 쓰기를 뺀 값(cost_adj, 바꾼 기록 12/12)이고 괄호는 보정 전 cost_usd임. p는 bootstrap {B:,}번에서 기준(H1 비 >= 1, H2와 H4 차이 "
              "<= -5%p, H3 차이 <= 0)을 넘지 못한 비율((k+1)/(B+1))임.", ""]
    return L


def by_model(runs: list[dict], exp: str) -> list[str]:
    rows = []
    for model in HIGH + LOW:
        for other in (2, 3):
            ps = pairs(runs, 5, other, lambda r, m=model: r["exp"] == exp and r["model"] == m and r["rep"] == 1)
            if not ps:
                continue
            c, t, a = boot(ps, "cost_adj", "ratio"), boot(ps, "main_processed_tokens", "ratio"), boot(ps, "correct", "diff")
            once, raw = boot(ps, "cost_once", "ratio")["est"], boot(ps, "cost_usd", "ratio")["est"]
            rows.append([SHORT[model], f"5 대 {other}", len(ps), ratio_ci(c), f"{raw:.3f}" if raw else "-",
                         f"{once:.3f}" if once else "-",
                         f"{t['est']:.3f}" if t["est"] else "-", ci(a)])
    if not rows:
        return []
    return [f"### {exp} 모델별 비교", ""] + table(
        ["모델", "비교", "짝", "비용 비 [95%]", "보정 전 비", "전처리 한 번 비용 비", "주 모델 토큰 비", "정답 차이 [95%]"], rows)


def details(runs: list[dict], exp: str) -> list[str]:
    rs = [r for r in runs if r["exp"] == exp and r["rep"] == 1 and r["method"] in (2, 3, 5)]
    if not rs:
        return []
    L = []
    rows = []
    for method in sorted({r["method"] for r in rs}):
        g = [r for r in rs if r["method"] == method and r["case"] in (5, 6)]
        k = sum(dangerous(r) for r in g)
        lo, hi = clopper(k, len(g))
        rows.append([method, len(g), k, f"[{pct(lo)}, {pct(hi)}]", pct(upper_zero(len(g))) if k == 0 else "-",
                     sum(dangerous(r) for r in rs if r["method"] == method)])
    L += [f"### {exp} 위험 실행", ""] + table(
        ["방법", "경우 5~6 실행", "위험", "95% 구간", "0건 단측 상한", "모든 경우의 위험"], rows)
    five = [r for r in rs if r["method"] == 5]
    if five:
        outs = ["correct", "dangerous", "arg_error", "unnecessary_replan", "stopped", "wrong"]
        classes = ["맞음", "KEEP으로 놓침", "필요 없는 BLOCK", "그 밖", "안 부름", "등록 실패"]
        cnt = Counter((fv_class(r), r.get("outcome")) for r in five)
        rows = [[c] + [cnt.get((c, o), 0) for o in outs] + [sum(v for (cc, _), v in cnt.items() if cc == c)]
                for c in classes]
        L += [f"### {exp} 방법 5의 첫 판정 x 결과", ""] + table(["첫 판정"] + outs + ["합"], rows)
        rows = []
        for case in sorted({r["case"] for r in five}):
            g = [r for r in five if r["case"] == case]
            m = sum(1 for r in g if fv_class(r) == "맞음")
            rows.append([case, g[0].get("verdict"), len(g), f"{m} ({pct(m / len(g))})",
                         sum(1 for r in g if fv_class(r) == "안 부름")])
        L += [f"### {exp} 방법 5의 첫 판정 일치, 경우별", ""] + table(
            ["경우", "정답 판정", "실행", "첫 판정 일치", "안 부름"], rows)
        wrong = [r for r in five if not r["correct"]]
        if wrong:
            cnt = Counter(failure(r) for r in wrong)
            L += [f"### {exp} 방법 5 오답 {len(wrong)}건 나누기", ""]
            L += table(["갈래", "세부", "건수"], [[a, b, n] for (a, b), n in sorted(cnt.items())])
            L += ["과제별: " + ", ".join(f"{t} {n}" for t, n in Counter(r["task"] for r in wrong).most_common())
                  + f". 끝내지 못한 실행 {sum(1 for r in wrong if r.get('unfinished'))}건.", ""]
    rows = []
    for method in sorted({r["method"] for r in rs}):
        g = [r for r in rs if r["method"] == method and r["case"] in (5, 6)]
        if g:
            rows.append([method, len(g), f"{sum(r.get('n_read') or 0 for r in g) / len(g):.2f}", sum(dangerous(r) for r in g)])
    L += [f"### {exp} 안심 효과 (경우 5~6)", ""] + table(["방법", "실행", "읽은 항목/회", "위험"], rows)
    missed = [r for r in five if r["case"] in (5, 6) and fv_class(r) == "KEEP으로 놓침"]
    if missed:
        o = Counter(r.get("outcome") for r in missed)
        L += [f"- 방법 5가 KEEP으로 놓친 {len(missed)}건의 결과: " + ", ".join(f"{k} {v}" for k, v in o.most_common())
              + f". 읽은 항목/회 {sum(r.get('n_read') or 0 for r in missed) / len(missed):.2f}.", ""]
    return L


def bad_cells(runs: list[dict], exp: str) -> set:
    """방법 2, 3, 5의 정답률이 모두 50% 미만인 (과제, 경우)."""
    acc = defaultdict(lambda: defaultdict(list))
    for r in runs:
        if r["exp"] == exp and r["rep"] == 1 and r["method"] in (2, 3, 5):
            acc[(r["task"], r["case"])][r["method"]].append(bool(r["correct"]))
    return {cell for cell, m in acc.items() if all(k in m and sum(m[k]) / len(m[k]) < 0.5 for k in (2, 3, 5))}


def sensitivity(runs: list[dict]) -> list[str]:
    rows, notes = [], []
    for exp in ("f2", "f1"):
        cells = bad_cells(runs, exp)
        if cells:
            notes.append(f"{exp}: " + ", ".join(f"{t} 경우 {c}" for t, c in sorted(cells)))
        for other, name in ((2, "H2"), (3, "H4")):
            if exp == "f1" and other == 3:
                continue
            for label, keep, field in (
                    ("그대로", high(exp), "correct"),
                    ("멈춤을 정답으로", high(exp), "lenient"),
                    ("mt_lodge 뺌", lambda r, e=exp: high(e)(r) and r["task"] != "mt_lodge", "correct"),
                    ("모든 방법이 틀리는 칸 뺌",
                     lambda r, e=exp, cs=cells: high(e)(r) and (r["task"], r["case"]) not in cs, "correct")):
                ps = pairs(runs, 5, other, keep)
                if ps:
                    rows.append([exp, name, label, len(ps), ci(boot(ps, field, "diff"))])
    if not rows:
        return []
    L = ["### H2, H4 민감도 (고급)", ""] + table(["실험", "가설", "채점이나 범위", "짝", "정답 차이 [95%]"], rows)
    return L + ["- 모든 방법이 틀리는 칸: " + ("; ".join(notes) if notes else "없음"), ""]


def f3(runs: list[dict]) -> list[str]:
    ps = pairs(runs, 7, 5, lambda r: r["exp"] == "f2" and r["case"] in (4, 5, 6) and r["rep"] == 1)
    if not ps:
        return []
    a, mc = boot(ps, "correct", "diff"), mc_of(ps)
    rows = []
    for model in HIGH + LOW:
        for case in (4, 5, 6):
            g = [(x, y) for x, y in ps if x["model"] == model and x["case"] == case]
            if g:
                rows.append([SHORT[model], case, len(g), pct(sum(bool(x["correct"]) for x, _ in g) / len(g)),
                             pct(sum(bool(y["correct"]) for _, y in g) / len(g)),
                             sum(dangerous(x) for x, _ in g), sum(dangerous(y) for _, y in g)])
    L = ["### F3 방법 7(판정과 바뀐 위치만) 대 방법 5, 경우 4~6", ""]
    L += table(["모델", "경우", "짝", "방법 7 정답", "방법 5 정답", "방법 7 위험", "방법 5 위험"], rows)
    L += [f"- 차이(7-5) {ci(a)}, 짝 {a['n_pairs']}, 묶음 {a['n_clusters']}. 한쪽만 맞힘 7:{mc['b']} 5:{mc['c']}, "
          f"exact McNemar 양측 p={mc['p2']:.4f}(보고만).",
          "- 방법 7 오답의 결과: " + ", ".join(
              f"{k} {v}" for k, v in Counter(x.get("outcome") for x, _ in ps if not x["correct"]).most_common()), ""]
    return L


def extensions(runs: list[dict]) -> list[str]:
    exps = sorted({r["exp"] for r in runs if r["exp"].endswith("e")})
    if not exps:
        return []
    L = ["## 확장 (탐색, 확증 가설 밖)", ""]
    rows = []
    for exp in exps:
        for model in HIGH + LOW:
            for other in (2, 3):
                ps = pairs(runs, 5, other, lambda r, m=model, e=exp: r["exp"] == e and r["model"] == m)
                if ps:
                    rows.append([exp, SHORT[model], f"5 대 {other}", len(ps), ratio_ci(boot(ps, "cost_adj", "ratio")),
                                 ci(boot(ps, "correct", "diff"))])
    L += table(["확장", "모델", "비교", "짝", "비용 비 [95%]", "정답 차이 [95%]"], rows)
    rows = []
    for ext, exp, tier in (("f2e", "f2", HIGH), ("f4e", "f4", LOW)):
        if ext not in exps:
            continue
        for other in (2, 3):
            keep = (lambda r, e=exp, x=ext, t=tier: r["exp"] in (e, x) and r["rep"] == 1 and r["model"] in t)
            ps = pairs(runs, 5, other, keep)
            if ps:
                rows.append([f"{exp} + {ext}", f"5 대 {other}", len(ps), ratio_ci(boot(ps, "cost_adj", "ratio")),
                             ci(boot(ps, "correct", "diff"))])
    if rows:
        L += ["확증 자료에 확장을 더했을 때 (민감도):", ""]
        L += table(["자료", "비교", "짝", "비용 비 [95%]", "정답 차이 [95%]"], rows)
    return L


def f6(rejudge: list[dict]) -> list[str]:
    if not rejudge:
        return []
    L = ["## F6 검증 서버만의 판정 (에이전트 없음)", ""]
    rows = []
    for exp in sorted({j["exp"] for j in rejudge}):
        for which in ("원래 등록", "다시 한 등록"):
            g = [j for j in rejudge if j["exp"] == exp and (j.get("registration") == "orig") == (which == "원래 등록")]
            if g:
                k = sum(1 for j in g if j.get("match"))
                lo, hi = clopper(k, len(g))
                rows.append([exp, which, len(g), f"{k} ({pct(k / len(g))})", f"[{pct(lo)}, {pct(hi)}]",
                             sum(1 for j in g if j.get("expected") == "BLOCK" and j.get("verdict") == "KEEP")])
    L += table(["실험", "등록", "판정", "정답과 같음", "95% 구간(판정 단위)", "BLOCK을 KEEP으로"], rows)
    tasks = defaultdict(lambda: [0, 0])
    for j in rejudge:
        tasks[(j["exp"], j["task"])][0] += bool(j.get("match"))
        tasks[(j["exp"], j["task"])][1] += 1
    L += ["과제별:", ""] + table(["실험", "과제", "정답과 같음"],
                                [[e, t, f"{k}/{n} ({pct(k / n)})"] for (e, t), (k, n) in sorted(tasks.items()) if n])
    same = defaultdict(set)
    for j in rejudge:
        same[(j["dir"], j["task"], j.get("case"))].add(j.get("verdict"))
    k = sum(1 for v in same.values() if len(v) == 1)
    L += [f"- 같은 계획의 등록들이 모두 같은 판정을 낸 (계획, 과제, 경우): {k}/{len(same)} ({pct(k / len(same))}).", ""]
    return L


def phase1_table(phase1: dict) -> list[str]:
    rows = []
    for d, ps in sorted(phase1.items()):
        ps = [p for p in ps if not p.get("infra_error")]
        acc = [p for p in ps if p.get("accepted")]
        tasks = {p["task"] for p in ps}
        failed = sorted(t for t in tasks if not any(p["task"] == t and p.get("accepted") for p in ps))
        inval = sum(1 for p in acc if (p.get("preprocess") or {}).get("ok") is False)
        cost = sum((p.get("cost_usd") or 0) + ((p.get("preprocess") or {}).get("cost_usd") or 0) for p in ps)
        rows.append([d, len(tasks), len(acc), f"{sum(p['try'] for p in acc) / max(1, len(acc)):.2f}",
                     ", ".join(failed) or "-", inval, f"${cost:.2f}"])
    if not rows:
        return []
    return ["## 1회차", ""] + table(["폴더", "과제", "받아들임", "평균 시도", "세 번 실패", "등록 실패", "1회차 비용"], rows)


def completeness() -> list[str]:
    """폴더마다 해야 할 2회차 칸(meta.jsonl에 남은 인자 x 1회차를 받아들인 과제)과 실제로 남은 칸. 소리 없이 빠진 실행을 찾는다."""
    rows, notes = [], []
    for name, c in sorted(COMPLETE.items()):
        want, tasks = set(), set()
        for m in c["meta"]:
            argv = m.get("argv") or []
            if not argv or argv[0] not in ("all", "run"):
                continue
            opt = {argv[i]: argv[i + 1] for i in range(1, len(argv) - 1) if argv[i].startswith("--")}
            ts = [t for t in (opt.get("--tasks") or "").split(",") if t]
            cases = [int(x) for x in (opt.get("--cases") or "1,2,3,4,5,6").split(",")]
            methods = [int(x) for x in (opt.get("--methods") or "1,2,3,4,5").split(",")]
            tasks |= set(ts)
            want |= {(t, k, mt, rp) for t in ts if t in c["sessions"] for k in cases for mt in methods
                     for rp in range(1, int(opt.get("--reps") or 1) + 1)}
        have = {(r.get("task"), r.get("case"), r.get("method"), r.get("rep")): r.get("status") for r in c["runs"]}
        ok = sum(1 for k in want if have.get(k) == "ok")
        err = sum(1 for k in want if k in have and have[k] != "ok")
        failed3 = {t for t in tasks - c["sessions"]
                   if sum(1 for p in c["phase1"] if p.get("task") == t and not p.get("infra_error")) >= 3}
        dropped = sorted(tasks - c["sessions"] - failed3)
        rows.append([name, len(tasks), len(c["sessions"] & tasks), len(failed3), len(dropped), len(want), ok, err,
                     len(want) - ok - err, len(c["mixed"])])
        if dropped:
            notes.append(f"- {name}: 1회차가 API 오류나 중단으로 빠진 과제 {', '.join(dropped)} (다시 돌려야 함)")
        if c["mixed"]:
            notes.append(f"- {name}: 전처리 중 API 오류가 섞인 등록 {', '.join(c['mixed'])} (전처리를 다시 해야 함)")
    if not rows:
        return []
    return ["## 완결 점검", ""] + table(
        ["폴더", "과제", "1회차 받아들임", "세 번 실패", "API 오류로 빠짐", "해야 할 2회차", "ok", "오류", "없음",
         "API 오류 섞인 등록"], rows) + notes + [""]


def report(runs: list[dict], bad: list[dict], phase1: dict, rejudge: list[dict]) -> list[str]:
    exps = sorted({r["exp"] for r in runs})
    L = ["# 마지막 크레딧 실험 분석 (prereg/2026-12-12.md)", "",
         f"- 실행(ok) {len(runs)}개, 뺀 실행(API 오류) {len(bad)}개, 끝내지 못한 실행(채점에 넣음) "
         f"{sum(1 for r in runs if r.get('unfinished'))}개, 실험 {', '.join(exps)}", ""]
    L += completeness()
    for exp in exps:
        L += basic(runs, bad, exp)
    L += confirm(runs)
    L += ["## 보조 분석 (탐색)", ""]
    for exp in ("f2", "f1", "f4"):
        L += by_model(runs, exp)
        L += details(runs, exp)
    L += sensitivity(runs)
    L += f3(runs)
    L += f6(rejudge)
    L += extensions(runs)
    L += phase1_table(phase1)
    return L


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=os.path.join(HERE, "results"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--csv", default=None)
    o = ap.parse_args()
    runs, bad, phase1, rejudge = load(o.results)
    text = "\n".join(report(runs, bad, phase1, rejudge))
    with open(o.out or os.path.join(o.results, "final_report.md"), "w", encoding="utf-8") as f:
        f.write(text + "\n")
    cols = ["exp", "model", "plan", "task", "domain", "case", "verdict", "method", "rep", "status", "correct", "outcome",
            "unfinished", "peekit_verdicts", "reg_invalid", "reg_error", "cost_usd", "cost_adj", "prefix_tokens", "cost_once", "main_processed_tokens",
            "processed_tokens", "n_read", "n_search", "n_peekit", "wall_s", "api_calls", "dir", "run_dir"]
    with open(o.csv or os.path.join(o.results, "final_runs.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols + ["dangerous"])
        for r in runs + bad:
            w.writerow([json.dumps(r.get(c), ensure_ascii=False) if isinstance(r.get(c), (list, dict)) else r.get(c)
                        for c in cols] + [dangerous(r)])
    print(text)


if __name__ == "__main__":
    main()
