"""Markdown tables for results/llmfree.md, computed from results/llmfree.csv (standard library only).

    python3 research/travelplanner/llmfree_tables.py research/travelplanner/results/llmfree.csv

Prints the change x strategy tables (counts; Random Scope is the mean over its seeds), the type x strategy tables of
the three v5 metrics (rates over the cases whose answer puts them in each metric's denominator) and the cost table.
The seed ranges, the omission curve, the scale table and the checks come from llmfree.py's own output
(results/llmfree_log.txt).
"""
import csv
import sys
from collections import defaultdict

path = sys.argv[1]
rows = list(csv.DictReader(open(path, encoding="utf-8")))
STRATS = ["No Validation", "Read-set Version", "Random Scope", "PeekIt CheckIt (Check 없음)",
          "PeekIt CheckIt (규칙 수리)", "Full Scan"]
HEAD = ["No Validation", "Read-set Version", "Random Scope", "Check 없음", "규칙 수리", "Full Scan"]
SC = ["S0_none", "S1_noise", "S2_price_within_budget", "S3_price_over_budget", "S4_min_nights_up",
      "S5_restaurant_closed", "S6_flight_cancelled", "S7_rule_attribute_changed", "S8_composite", "S9_double_booking",
      "N1_flight_renumbered", "N2_cheaper_stay_added", "N3_booking_unit_changed", "N4_rate_limited", "N5_stay_reported"]
LABEL = {"S0_none": "S0 없음", "S1_noise": "S1 무관한 행 10개", "S2_price_within_budget": "S2 예산 안 가격 인상",
         "S3_price_over_budget": "S3 예산 초과 가격 인상", "S4_min_nights_up": "S4 최소 숙박 증가",
         "S5_restaurant_closed": "S5 식당 폐업", "S6_flight_cancelled": "S6 항공편 결항",
         "S7_rule_attribute_changed": "S7 숙소 규칙/방 종류/요리 종류", "S8_composite": "S8 복합",
         "S9_double_booking": "S9 중복 예약", "N1_flight_renumbered": "N1 편명 변경 (v5)",
         "N2_cheaper_stay_added": "N2 더 싼 숙소 추가 (v5)", "N3_booking_unit_changed": "N3 예약 금액 단위 (v5)",
         "N4_rate_limited": "N4 사용 한도 429 (v5)", "N5_stay_reported": "N5 허위 매물 신고 (v5)"}
TYPES = ["데이터 바뀜", "데이터 사라짐", "데이터 옮겨짐", "데이터 생김", "규칙 바뀜", "규칙 생김", "상태 바뀜",
         "사용법 바뀜", "권한 바뀜", "신뢰 바뀜", "대조"]
V5T = {"데이터 옮겨짐", "데이터 생김", "사용법 바뀜", "권한 바뀜", "신뢰 바뀜"}

by = defaultdict(list)
for r in rows:
    by[(r["scenario"], r["strategy"])].append(r)
tby = defaultdict(list)
for r in rows:
    tby[(r["type"], r["strategy"])].append(r)


def num(x):
    return float(x) if x not in ("", None) else None


def total(rs, col):
    vals = [num(r[col]) for r in rs if num(r[col]) is not None]
    return sum(vals), len(vals)


def fmt_count(s, n, rand):
    if rand:
        return f"{s:.1f}"
    return f"{s:.0f}"


def scen_table(col, title, pct=False):
    print(f"\n{title}")
    print("| 변경 | 건수 | " + " | ".join(HEAD) + " |")
    print("|---|---|" + "---|" * len(HEAD))
    for group, scs in [(None, SC[:10]), ("S0~S9 합계", SC[:10]), (None, SC[10:]), ("N1~N5 합계", SC[10:]), ("전체", SC)]:
        lines = [(LABEL[sc], [sc]) for sc in scs] if group is None else [(group, scs)]
        for lab, ss in lines:
            n = sum(len(by[(sc, STRATS[0])]) for sc in ss)
            if not n:
                continue
            cells = []
            for s in STRATS:
                tot, den = 0, 0
                for sc in ss:
                    a, b = total(by[(sc, s)], col)
                    tot, den = tot + a, den + b
                c = fmt_count(tot, den, s == "Random Scope")
                if pct and den:
                    c += f" ({100 * tot / den:.1f}%)"
                cells.append(c)
            print(f"| {lab} | {n} | " + " | ".join(cells) + " |")


def type_table(col, title):
    print(f"\n{title}")
    print("| 유형 | 사례 | " + " | ".join(HEAD) + " |")
    print("|---|---|" + "---|" * len(HEAD))
    for t in TYPES:
        den = total(tby[(t, STRATS[0])], col)[1]
        if not den:
            continue
        cells = []
        for s in STRATS:
            a, b = total(tby[(t, s)], col)
            cells.append(f"{100 * a / b:.1f}%")
        lab = f"{t} (v5 추가)" if t in V5T else t
        print(f"| {lab} | {den} | " + " | ".join(cells) + " |")
    den = total([r for t in TYPES for r in tby[(t, STRATS[0])]], col)[1]
    cells = []
    for s in STRATS:
        a, b = total([r for t in TYPES for r in tby[(t, s)]], col)
        cells.append(f"{100 * a / b:.1f}%")
    print(f"| 전체 | {den} | " + " | ".join(cells) + " |")


def type_counts():
    print("\n유형 칸 구성")
    for t in TYPES:
        rs = tby[(t, STRATS[0])]
        c = defaultdict(int)
        for r in rs:
            c[r["scenario"][:2]] += 1
        when = sorted({r["when_known"] for r in rs})
        print(f"  {t}: {dict(c)} {when}")


def cost_table():
    print("\n비용 (사례당 평균; 재계획 프롬프트는 재계획 1회당)")
    print("| 전략 | 다시 읽은 항목 | 다시 읽은 바이트 | 재계획 비율 | 재계획 1회 프롬프트(cl100k) |")
    print("|---|---|---|---|---|")
    for s, h in zip(STRATS, HEAD):
        rs = [r for r in rows if r["strategy"] == s]
        items = sum(float(r["items_reread"]) for r in rs) / len(rs)
        nbytes = sum(float(r["bytes_reread"]) for r in rs) / len(rs)
        rep = sum(float(r["replans"]) for r in rs) / len(rs)
        pr = [(float(r["replan_prompt_tokens"]), float(r["replans"])) for r in rs if r["replan_prompt_tokens"]]
        w = sum(b for a, b in pr)
        tokens = sum(a * b for a, b in pr) / w if w else 0
        print(f"| {h} | {items:.1f} | {nbytes:,.0f} | {100 * rep:.1f}% | {tokens:,.0f} |")


for col, title in (("correct", "올바르게 처리 (4.2, 이동 방식 결정 하나)"), ("wrong_execution", "잘못된 실행"),
                   ("unnecessary_stop", "불필요한 멈춤"), ("stale_amount", "낡은 금액 예약"),
                   ("correct_per_leg", "올바르게 처리 (구간마다)"), ("unnecessary_stop_per_leg", "불필요한 멈춤 (구간마다)"),
                   ("incomplete", "예약 미완료"), ("changed_plan", "예상 계획과 다른 계획 예약")):
    scen_table(col, title, pct=col in ("correct", "correct_per_leg"))
for col, title in (("risky_execution", "위험한 실행률 (정답 REPLAN/BLOCK, 그대로 실행)"),
                   ("argument_error", "인자 오류율 (정답 REFRESH, 옛 값)"),
                   ("unnecessary_replan", "불필요 재계획률 (정답 KEEP/REFRESH, 다시 세우거나 멈춤)"),
                   ("correct", "올바르게 처리 비율 (4.2)")):
    type_table(col, title)
type_counts()
cost_table()
print(f"\nrows {len(rows)}, strategies {sorted({r['strategy'] for r in rows})}")
