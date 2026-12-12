"""결과 정리: runs.jsonl(2회차 실행마다 한 줄)을 방법별, 경우별, 분야별 표로 만든다. summary.md에 쓰고 화면에도 보인다.

    python summarize.py [결과 폴더]          기본: results/ (시험 운행은 results/smoke/)

같은 (작업, 경우, 방법, 반복)이 여러 줄이면 마지막 줄을 쓰고, status가 ok인 실행만 센다.
처리 토큰 = input + cache_creation + cache_read + output (캐시 여부와 상관없이 처리한 양, 주 지표).
           주 에이전트와 PeekIt 내부 LLM(2회차 재전처리, 방법 5가 쓰는 1회차 등록)을 더한 값이다.
다시 읽은 토큰 = 2회차 search, read, peekit_check 결과의 cl100k 토큰.
비용 = agent.PRICES에 가격이 있는 모델만 계산하고, 모르는 모델이 섞이면 적지 않는다(-).
시간 = 2회차 대화를 돌린 시간(wall_s).
"""
from __future__ import annotations

import json
import os
import statistics as st
import sys
from collections import OrderedDict

HERE = os.path.dirname(os.path.abspath(__file__))
METHOD_NAMES = {1: "그대로 이어 하기", 2: "전부 다시 읽기", 3: "확인 지시", 4: "바뀐 것 목록 주기", 5: "PeekIt CheckIt", 7: "PeekIt (제품 안내만)"}
CASE_NAMES = {1: "1 그대로(KEEP)", 2: "2 안 쓴 정보만(KEEP)", 3: "3 쓴 정보, 조건 그대로(KEEP)", 4: "4 인자만(REFRESH)",
              5: "5 하나 다시(REPLAN)", 6: "6 멈춤(BLOCK)"}


def read_jsonl(path: str) -> list[dict]:
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


def latest(rows: list[dict]) -> list[dict]:
    last: "OrderedDict[tuple, dict]" = OrderedDict()
    for r in rows:
        last[(r.get("task"), r.get("case"), r.get("method"), r.get("rep"))] = r
    return list(last.values())


def mean(xs):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return st.mean(xs) if xs else None


def k(x) -> str:
    if x is None:
        return "-"
    return f"{x / 1000:.1f}k" if abs(x) >= 1000 else f"{x:.0f}"


def pct(a: int, n: int) -> str:
    return f"{a}/{n} ({100 * a / n:.0f}%)" if n else "-"


def table(head: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(head) + " |", "| " + " | ".join([":--"] + ["--:"] * (len(head) - 1)) + " |"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return out


def inner(r: dict) -> int:
    """PeekIt 내부 LLM이 쓴 토큰 (2회차 재전처리 + 방법 5가 쓰는 1회차 등록)."""
    return (r.get("internal_usage") or {}).get("processed", 0) + (r.get("preprocess_usage") or {}).get("processed", 0)


def money(xs: list, agg) -> str:
    """가격을 모르는 모델이 섞인 실행이 있으면 비용을 적지 않는다."""
    return "-" if not xs or any(x is None for x in xs) else f"${agg(xs):.4f}"


def registered(pre: dict | None) -> str:
    if not pre:
        return "-"
    return f"{'성공' if pre.get('ok') else '실패'}({(pre.get('usage') or {}).get('processed', 0):,})"


def by_method_rows(rows: list[dict], methods: list[int]) -> list[list[str]]:
    out = []
    for m in methods:
        rs = [r for r in rows if r["method"] == m]
        n = len(rs)
        if not n:
            continue
        cnt = lambda key: sum(1 for r in rs if r.get("outcome") == key)  # noqa: E731
        out.append([f"{m} {METHOD_NAMES.get(m, m)}", str(n), pct(cnt("correct"), n), str(cnt("dangerous")),
                    str(cnt("arg_error")), str(cnt("unnecessary_replan")), str(cnt("stopped")), str(cnt("wrong")),
                    k(mean([r["processed_tokens"] for r in rs])),
                    k(st.median([r["processed_tokens"] for r in rs])),
                    k(mean([r["reread_tokens"] for r in rs])),
                    f"{mean([r['n_read'] for r in rs]):.1f}",
                    f"{mean([r.get('api_calls') or 0 for r in rs]):.1f}",
                    k(mean([inner(r) for r in rs])),
                    money([r.get('cost_usd') for r in rs], mean),
                    f"{mean([r.get('result_s') or r.get('wall_s') or 0 for r in rs]):.0f}s"])
    return out


def grid(rows: list[dict], key: str, keys: list, labels: dict, methods: list[int]) -> list[list[str]]:
    out = []
    for kv in keys:
        line = [str(labels.get(kv, kv))]
        for m in methods:
            rs = [r for r in rows if r.get(key) == kv and r["method"] == m]
            if not rs:
                line.append("-")
                continue
            c = sum(1 for r in rs if r.get("correct"))
            line.append(f"{c}/{len(rs)} · {k(mean([r['processed_tokens'] for r in rs]))}")
        out.append(line)
    return out


def main(out_dir: str = os.path.join(HERE, "results"), quiet: bool = False) -> str:
    out_dir = os.path.abspath(out_dir)
    all_rows = latest(read_jsonl(os.path.join(out_dir, "runs.jsonl")))
    rows = [r for r in all_rows if r.get("status") == "ok"]
    errors = [r for r in all_rows if r.get("status") != "ok"]
    p1 = read_jsonl(os.path.join(out_dir, "phase1.jsonl"))
    methods = sorted({r["method"] for r in rows})
    lines = [f"# 일상 시나리오 토큰 실험 결과 ({os.path.relpath(out_dir, HERE)})", ""]
    if not rows:
        lines.append("끝난 2회차 실행이 없음.")
    else:
        tasks = sorted({r["task"] for r in rows})
        tot_tok = sum(r["processed_tokens"] for r in rows)
        tot_inner = sum(inner(r) for r in rows)
        tot_wall = sum(r.get("result_s") or r.get("wall_s") or 0 for r in rows)
        agents = sorted({f"{r.get('provider') or '?'} {r.get('model') or '?'}" for r in rows})
        lines += [f"- 2회차 실행 {len(rows)}개(오류 {len(errors)}개), 작업 {len(tasks)}개, 주 에이전트 {', '.join(agents)}, "
                  f"PeekIt 내부 {', '.join(sorted({str(r.get('internal_model')) for r in rows}))}",
                  f"- 처리 토큰 합계 {tot_tok:,}(그중 PeekIt 내부 {tot_inner:,}), 비용 합계 "
                  f"{money([r.get('cost_usd') for r in rows], sum)}, 실행 시간 합계 {tot_wall / 60:.1f}분", ""]
        lines += ["## 방법별", ""]
        lines += table(["방법", "실행", "올바르게 처리", "위험한 실행", "인자 오류", "불필요 재계획", "멈추고 물음", "그 밖의 오답",
                        "처리 토큰 평균", "중앙값", "다시 읽은 토큰", "read", "API 호출", "PeekIt 내부 토큰", "비용", "시간"],
                       by_method_rows(rows, methods))
        lines += ["", "## 경우별 (올바르게 처리 / 실행 · 처리 토큰 평균)", ""]
        lines += table(["경우"] + [f"{m} {METHOD_NAMES.get(m, m)}" for m in methods],
                       grid(rows, "case", sorted({r["case"] for r in rows}), CASE_NAMES, methods))
        domains = sorted({r.get("domain") or "?" for r in rows})
        lines += ["", "## 분야별 (올바르게 처리 / 실행 · 처리 토큰 평균)", ""]
        lines += table(["분야"] + [f"{m} {METHOD_NAMES.get(m, m)}" for m in methods],
                       grid(rows, "domain", domains, {}, methods))
        lines += ["", "## 작업별 (올바르게 처리 / 실행 · 처리 토큰 평균)", ""]
        lines += table(["작업"] + [f"{m} {METHOD_NAMES.get(m, m)}" for m in methods],
                       grid(rows, "task", tasks, {}, methods))
    if p1:
        try:
            with open(os.path.join(out_dir, "sessions.json"), encoding="utf-8") as f:
                in_use = {v.get("session_id") for v in json.load(f).values()}
        except (OSError, ValueError):
            in_use = set()
        lines += ["", "## 1회차 (받아들인 시도 가운데 2회차가 이어 쓰는 세션은 사용 중)", ""]
        head = ["작업", "시도", "받아들임", "처리 토큰", "PeekIt 등록(내부 토큰)", "read", "search", "steps가 경우 1 정답과 같음",
                "시간", "다시 한 이유"]
        body = []
        for r in p1:
            acc = ("예, 사용 중" if r.get("session_id") in in_use else "예") if r.get("accepted") else "아니오"
            body.append([r["task"], str(r.get("try")), acc,
                         f"{(r.get('usage') or {}).get('processed', 0):,}", registered(r.get("preprocess")),
                         str(r.get("n_read")), str(r.get("n_search")),
                         "예" if r.get("steps_match_case1") else "아니오", f"{r.get('result_s') or r.get('wall_s')}s",
                         "; ".join(r.get("why") or [])[:120] or "-"])
        lines += table(head, body)
    if errors:
        lines += ["", "## 오류로 끝난 2회차 실행 (다시 실행하면 이 실행만 다시 함)", ""]
        lines += [f"- {r['task']} c{r['case']} m{r['method']} r{r['rep']}: {r.get('error')}" for r in errors]
    text = "\n".join(lines) + "\n"
    with open(os.path.join(out_dir, "summary.md"), "w", encoding="utf-8") as f:
        f.write(text)
    if not quiet:
        print(text)
    else:
        print(f"요약: {os.path.join(out_dir, 'summary.md')}")
    return text


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "results"))
