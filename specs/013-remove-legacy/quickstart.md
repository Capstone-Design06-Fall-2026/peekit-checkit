# Quickstart: 시연 레거시와 외부 검토 API 제거 확인

## 준비

```sh
uv sync
```

외부 API 키는 필요 없다.

## 1. 자동 시험 (SC-003, SC-004)

```sh
uv run pytest
```

기대: 모두 통과. 엔진의 경우별 정답 시험(`tests/test_engine.py::test_cases_match_answers`)과 벤치 자체 점검(`tests/test_bench.py`)이 들어 있다.

## 2. 도구 목록과 안내문 (US1, SC-001)

`tests/test_workspace.py`의 도구 목록 시험이 서버를 manifest대로 띄워 모델에게 보이는 도구가 [contracts/mcp-tools.md](contracts/mcp-tools.md)의 6개인지 확인한다. 직접 볼 때는 Claude Code에서 플러그인을 다시 불러온 뒤 `/mcp`에서 `peekit` 도구를 본다.

## 3. 남은 참조 검색 (SC-002)

```sh
git grep -n -i -E "internship|지원서|peekit_(list|open|save)_draft|DraftWorkspace|BAZE|baze|luna-decisions" -- peekit_checkit hooks desktop types docs bench/everyday/*.py
```

기대: 결과 없음. 벤치 시나리오 데이터(`bench/everyday/tasks/*.json`의 인턴 지원 시나리오)와 시험 데이터 속 작업 제목은 제품 코드가 아니므로 검색 범위에서 뺀다. `tests/test_workspace.py`는 예전 도구 이름이 더 주입되지 않는지 확인하려고 그 이름을 일부러 쓴다.

## 4. 벤치 선택지 (US2)

```sh
cd bench/everyday
uv run python run.py run --methods 6 --tasks _smoke     # 기대: 방법 1~5만 된다는 오류로 바로 끝남
uv run python run.py run --provider baze --tasks _smoke # 기대: argparse가 선택지 오류로 끝남
```

## 5. 가짜 게이지 (US3, SC-005)

```sh
git grep -n -E "used: 40|saved: 22|BAR_USED_PCT|BAR_SAVED_PCT|k: 'limit'" -- hooks desktop
```

기대: 결과 없음. 화면으로 볼 때는 플러그인 연습 화면(가짜 서버, 절약 토큰을 줌)에서 절약 현황을 열어 금액과 토큰만 보이고 게이지가 없는지 본다.
