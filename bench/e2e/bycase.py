"""제품 실측의 켬 대 끔을 판정 묶음별로 다시 센다(탐색, 사전 등록 밖).

    python bench/e2e/bycase.py <결과 폴더>...

정답 판정이 KEEP, BLOCK인 경우 1, 2, 3, 6과 REFRESH, REPLAN인 경우 4, 5로 나눠 run_e2e.py의 짝 비교(계획 단위
bootstrap, exact McNemar, 비용 비와 캐시 보정 비)를 그대로 돌린다. 12/12 본 실행에서 비용 차이가 이 두 묶음에서 반대로
나와 따로 본다.
"""
import os
import sys

import run_e2e

GROUPS = (("판정이 KEEP, BLOCK인 경우 1, 2, 3, 6", (1, 2, 3, 6)), ("판정이 REFRESH, REPLAN인 경우 4, 5", (4, 5)))


def main(outs: list[str]):
    for out in outs:
        runs = [r for r in run_e2e.load_rows(os.path.join(out, "runs.jsonl")) if r.get("status") == "ok"]
        for name, cases in GROUPS:
            run_e2e.paired([r for r in runs if r["case"] in cases],
                           title=f"{os.path.basename(os.path.normpath(out))}: {name}")


if __name__ == "__main__":
    main(sys.argv[1:])
