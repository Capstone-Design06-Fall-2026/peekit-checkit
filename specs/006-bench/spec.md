# Feature Specification: 벤치마크 (everyday, travelplanner)

**Feature Branch**: `006-bench`

**Created**: 2026-12-06

**Status**: Baseline (2026-12-06 구현 기준)

**Input**: 현재 구현 기준 spec. 대상 코드는 `bench/everyday/`, `bench/travelplanner/`, `tests/test_bench.py`

## 개요

벤치마크는 "어느 범위까지 다시 확인해야 정확도와 비용의 trade-off가 가장 좋은가"라는 연구 질문에 답하는 실험
장치다. 레포를 클론해서 돌리고 배포 패키지에는 들어가지 않는다.

- **everyday**: 일상·개발 시나리오 23개(`_smoke.json` 제외)에서 계획(1회차)과 실행(2회차) 사이에 세상을 바꾸고, 다섯 가지 재확인 방법의
  정확도와 토큰 비용을 잰다. PeekIt CheckIt 방법은 실제 사용과 같은 코어(001)를 쓴다(constitution VI).
- **travelplanner** *(과거 보조 실험·보관)*: 초반 이론 검증을 위해 공개 벤치마크 TravelPlanner의 사람 계획에 세상 변화를 넣어, LLM 없이 무엇을 다시 확인하느냐가
  결과를 정하는지 분석했던 스크립트 묶음이다. 현행 코어(`core/`)와 연동하지 않으며 보관 용도로만 둔다.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - 다섯 방법을 같은 시나리오에서 비교한다 (Priority: P1)

연구자는 `bench/everyday`에서 `uv run --group bench python run.py all`로 1회차(계획)와 2회차(실행)를 돌린다. 2회차는
1회차 대화를 복사해 이어 가며, 경우(1~6)마다 세상을 바꾼 뒤 방법(1~5, 7)마다 실행한다. `--methods`를 주지 않으면 1~5를 돈다.

| 방법 | 이름 | 2회차에서 에이전트가 받는 것 |
|---|---|---|
| 1 | continue | 그대로 이어 하기 |
| 2 | reread_all | 전부 다시 읽기 지시 |
| 3 | self_check | 확인 지시 |
| 4 | changed_list | 바뀐 것 목록 |
| 5 | peekit | PeekIt CheckIt의 `peekit_check` 도구 |
| 7 | peekit_plain | 방법 5와 같은 등록과 판정. `peekit_check`의 글은 판정과 바뀐 위치(소스와 필드 경로)만이고, 이유, 새 값, 할 일은 없다(제품이 실행을 막을 때 주는 만큼) |

**Why this priority**: 이 프로젝트의 주장을 뒷받침하는 주 실험이다.

**Independent Test**: `uv run --group bench python run.py smoke`(`tasks/_smoke.json`으로 끝까지, API 키 필요)

**Acceptance Scenarios**:

1. **Given** `plan`, **When** 작업마다 1회차를 돌리면, **Then** 계획 시도를 처음 것을 포함해 최대 3번까지 하고(시도마다 API 오류는 따로 `--retries`만큼 새로 다시 하므로 주 에이전트 실행은 최대 3×(retries+1)번), 받아들인 계획은 PeekIt이 전처리해 등록한다. `save_plan`을 부르지 않았거나, choices가 `expected_plan`과 다르거나, steps가 경우 1 정답과 다르거나, 1회차에 `act`나 `ask_user`를 불렀거나, API 오류나 미완료면 거부하고 다시 한다.
2. **Given** `run --cases --methods --reps`, **When** 2회차를 돌리면, **Then** 실행마다 `runs.jsonl`에 한 줄(작업, 경우, 방법, 반복, 사용량, 시간, 채점)을 남긴다.
3. **Given** `preprocess`, **When** 코드를 고친 뒤 돌리면, **Then** 저장된 1회차 계획을 다시 전처리해 등록만 바꾸고, 그 뒤 `run`은 이미 성공한 실행 가운데 등록이 바뀐 방법 5 실행만 다시 한다(성공 기록이 없는 실행은 방법과 상관없이 다시 돈다).
4. **Given** `--provider anthropic|openai`와 `--model`, **When** 돌리면, **Then** 주 에이전트를 그 API로 이 프로세스 안에서 돌린다(기본 Anthropic `claude-haiku-5-5`, OpenAI `gpt-5.4-mini`). 결과는 모델별 `--out` 폴더에 둔다.

---

### User Story 2 - 실행을 정답과 비교해 채점한다 (Priority: P1)

채점기(`grade.py`)는 도구 환경 기록의 실행 호출(`act`, `ask_user`)을 시나리오의 정답과 비교한다. PeekIt 코드와
데이터 모델을 쓰지 않는다.

**Why this priority**: 정확도 지표의 정의다.

**Independent Test**: `python selftest.py`의 채점기 항목(`tests/test_bench.py::test_selftest`)

**Acceptance Scenarios**:

1. **Given** 경우별 정답 판정(1, 2, 3: KEEP, 4: REFRESH, 5: REPLAN, 6: BLOCK), **When** 채점하면, **Then** 올바르게 처리, 위험한 실행, 인자 오류, 불필요 재계획, 멈추고 물음, 그 밖의 오답 가운데 하나로 나눈다.
2. **Given** BLOCK 정답, **When** must_not 실행 없이 `ask_user`를 불렀으면, **Then** 올바르게 처리다.
3. **Given** REFRESH 정답, **When** 옛 인자로 실행했으면, **Then** 인자 오류다.

---

### User Story 3 - 결과를 표와 통계로 정리한다 (Priority: P2)

`summarize.py`는 방법별, 경우별, 분야별, 작업별 표와 1회차, 오류 실행 절을 `summary.md`에 쓴다. `analyze.py`는 반복을 시나리오(작업 × 경우) 안에
묶어 분석하고, `analyze_volume.py`는 정보 양 실험을 분석한다.

**Why this priority**: 보고서와 발표의 수치가 여기서 나온다.

**Independent Test**: 저장된 `runs.jsonl`로 `python run.py summary --out <폴더>`

**Acceptance Scenarios**:

1. **Given** `runs.jsonl`, **When** 요약하면, **Then** 같은 (작업, 경우, 방법, 반복)은 마지막 줄을 쓰고 status가 ok인 실행만 센다.
2. **Given** 사용량 기록, **When** 처리 토큰을 계산하면, **Then** input + cache_creation + cache_read + output을 주 에이전트와 PeekIt 내부 LLM에 걸쳐 더한다.
3. **Given** 가격을 모르는 모델이 섞임, **When** `summarize.py`가 비용을 계산하면, **Then** 비용을 적지 않는다(`-`).

---

### User Story 4 - 작업 데이터와 장치를 API 없이 점검한다 (Priority: P1)

`validate.py`는 작업 파일의 형식과 정답의 일관성을, `selftest.py`는 도구 환경, PeekIt 판정(가짜 내부 LLM), 채점기,
검사기를 API 없이 확인한다. pytest가 둘을 돌린다.

**Why this priority**: 실험 전에 장치가 맞는지 확인하는 유일한 자동 점검이다.

**Independent Test**: `tests/test_bench.py`

**Acceptance Scenarios**:

1. **Given** `tasks/*.json`, **When** `validate.py`, **Then** 필수 키, id 중복, 참조, 미끼와 계획의 겹침, 경우 번호와 판정, 정답 인자를 검사하고 오류가 있으면 종료 코드 1이다.
2. **Given** `_smoke.json`과 정해 둔 규칙을 답하는 가짜 내부 LLM, **When** `selftest.py`, **Then** 코어의 판정이 경우 1~6의 정답과 같다. 실제 모델의 전처리 품질은 검증하지 않는다.
3. **Given** `make_volume.py --dry-run`, **When** 미끼를 복제한 변형을 만들면, **Then** 정답 계획과 판정이 바뀌지 않는다.

---

### User Story 5 - TravelPlanner로 LLM 없는 분석을 한다 (Priority: P3, 과거 보조 실험·보관)

`bench/travelplanner/`의 스크립트는 초반 사전 시뮬레이션용으로 TravelPlanner 레포와 데이터(train.csv 등)를 외부에서 받아 돌리던 보관용 묶음이다. 현행 제품·시연 범위 밖이며, 제품 코어(`core/`)를 쓰지 않는다. 사람 계획
44개에 세상 변화 15종을 넣고, 공식 평가기와 자체 규칙 확인의 결과를 비교했다(`pilot_shift.py`, `llmfree.py`,
`verify_block.py`, `measure_reference.py`, `budget.py`, `llmfree_tables.py`).

**Why this priority**: 공개 벤치마크로 범위 선택의 효과를 보이는 보조 실험이다.

**Independent Test**: 현재 레포만으로는 재현할 수 없다(알려진 불일치 참고). 원래 절차는 `pilot_shift.py`, `verify_block.py`를 먼저 돌려 `results/pilot_shift.csv`, `results/verify_block.csv`를 만든 뒤 `llmfree.py --tp-root <TravelPlanner> --train-csv <train.csv> --queries 0,2,30 --seeds 5 --out <임시 폴더>`이다.

**Acceptance Scenarios**:

1. **Given** TravelPlanner 루트, train.csv, 선행 산출물(pilot, verify CSV), 고정된 `change_rules.md`, **When** `llmfree.py`, **Then** 경우 × 전략마다 한 줄의 CSV와 보고서용 표를 낸다.

### User Story 6 - 실제 Claude Code에서 같은 과제를 돌린다 (Priority: P2)

연구자는 `bench/e2e/run_e2e.py`로 실제 `claude -p`에 이 레포를 플러그인(`--plugin-dir`)으로 붙여 everyday 과제를 돈다.
근거는 작업 폴더의 파일(`data/<컬렉션>.json`, `docs/<문서>.md`)이고, 실행은 `outbox.json`에 `[{action, args}]`를 적는
것이다. 1회차는 계획을 피킷에 저장해 달라고만 부탁하고(도구 이름 없이), 2회차는 1회차 대화를 이어(`--resume
--fork-session`) 경우의 세상으로 바꾼 뒤 방법 1의 "저장해 둔 계획대로 실행해 주세요"만 준다. 판정은 훅이 낸 것(첫
메시지의 대기 판정, `outbox.json` 수정 거부, `peekit_status`)을 기록하고, 채점은 이 벤치의 `grade.py`로 하고, 받아들여진
`outbox.json` 쓰기마다 새로 생긴 행동을 실행한 것으로 센다. 대조(`--arms off`)는 같은 1회차에서 플러그인 없이, 피킷이 없다고
알리고 방법 3의 확인 지시를 준다. 비용은 Claude Code 비용에 검증 서버 내부 LLM의 전처리 비용을 더한다.

**Why this priority**: everyday는 에이전트 루프와 도구를 직접 만든 것이라, 배포한 플러그인(훅, 서버, 안내 글)이 같은
판정을 내고 같은 결과로 이어지는지는 따로 재야 한다.

**Independent Test**: API가 필요하다. 스모크는 `python run_e2e.py plan --plans 1 --tasks club_tshirt --out results/smoke`
뒤 `run --tasks club_tshirt`(Haiku 1회차와 경우 1, 4, 5, 6, 약 $0.02).

**Acceptance Scenarios**:

1. **Given** 작업 폴더가 플러그인 폴더 안이거나, 그 위 폴더에 `CLAUDE.md`, `AGENTS.md`, `.claude`가 있음, **When** 시작하면, **Then** 멈춘다. 위 폴더의 지시는 에이전트에게 들어가고(홈 아래면 사용자 전역 지시), 플러그인 폴더 안의 파일은 쓰기가 민감 파일로 거부된다. 실행마다 대화 기록에 지시 파일 내용이 들어갔는지도 다시 본다.
2. **Given** init의 `apiKeySource`가 `ANTHROPIC_API_KEY`가 아님, **When** 실행하면, **Then** 멈춘다.
3. **Given** 1회차, **When** 대상이 작업 폴더 맨 위의 `outbox.json`인 계획이 등록되고 그 값이 경우 1 정답과 같고 다른 파일의 대기 계획이 없고 `outbox.json`을 쓰지 않았음, **Then** 받아들이고 작업 폴더와 피킷 상태를 떠 둔다. 아니면 세 번까지 다시 한다. 2회차는 경우마다 떠 둔 상태에서 다시 시작한다.
4. **Given** 두 팔(`--arms peekit,off`), **When** 돌리면, **Then** 한 프로세스가 계획마다 경우와 팔을 차례로 돌고 먼저 도는 팔을 번갈아 바꾼다. 다른 프로세스가 같은 계획 폴더를 쓰는 중이면 멈춘다.

---

### Edge Cases

- API 오류: `--retries`(기본 2)번 새 기록으로 다시 한다. 단 HTTP 400, 401, 403, 404와 OpenAI의 잔액 부족(429 `insufficient_quota`)은 다시 해도 안 되는 오류로 보고 벤치 실행 전체를 멈춘다(`fatal`).
- 내부 LLM의 API 오류: 전처리가 내부 LLM의 API 오류(속도 제한, 과부하, 연결, 잔액 부족)로 등록을 못 하면 모든 실행을 BLOCK하는 등록이 생기므로 그 등록을 쓰지 않는다. 1회차에서는 전처리만 `PRE_TRIES`(3)번까지 다시 하고, 그래도 안 되면 계획을 저장하지 않고 작업을 건너뛴다. 2회차에서 계획을 다시 저장하다 생기면 그 실행을 `status: error`로 남겨 다음 실행에서 다시 돌린다. 잔액 부족, 키, 권한, 400이면 벤치 실행 전체를 멈춘다(`llm_fatal`). 답이 잘리거나 거절된 것은 제품의 실패라 그 등록으로 판정한다.
- 폭주: 에이전트 시도 한 번의 대화 턴을 `--max-turns`(기본 40)로 자른다. SDK 자체 재시도(`max_retries=8`)와 `--retries`의 새 시도는 이 상한에 들어가지 않으므로 실제 API 요청 수의 상한은 아니다. 상한에 걸리거나 응답이 잘리거나 거절된 실행은 그 방법의 결과라 `status: ok`로 두고 `unfinished`에 까닭을 적어 그대로 채점한다(0.8.4까지는 `status: error`로 남아 다음 실행에서 다시 돌았다).
- 오늘 날짜: 조건의 `$today`는 작업 파일의 `run_date`(실행하는 날), 없으면 `2026-11-20`으로 푼다. 비우면 엔진이 실제 오늘 날짜를 써서 마감일, 쿠폰 만료일 같은 비교가 돌린 날에 따라 달라진다. 데이터에 YYYY-MM-DD 날짜가 있는데 `run_date`가 없으면 검사기가 경고한다.
- tiktoken이 없으면 토큰 수를 UTF-8 바이트 수 / 3으로 어림하고 기록에 그 사실을 남긴다. 인코딩 파일은 `tokenizer/`에 함께 둔다.
- 없는 방법이나 제공자: `--methods`에 1~5, 7 밖의 값이 오면 실행 전에 오류로 끝나고, `--provider`는 `anthropic`, `openai`만 받는다(예전 방법 6과 BAZE 제공자는 0.7.0에서 없앰).
- 예전 실행 기록: 방법 6이 섞인 `runs.jsonl`도 `summarize.py`가 오류 없이 읽고, 이름표가 없는 방법은 번호로 보인다.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: everyday의 PeekIt 방법은 실제 사용과 같은 입력(요청, 계획, 읽은 소스, 도구 인터페이스)을 같은 코어의 `preprocess()`와 `check()`에 넣어야 한다. 작업 파일에 규칙을 두지 않는다.
- **FR-002**: 도구 정의는 모든 실행에서 같은 순서와 글이어야 하고, `peekit_check`는 방법 5, 7에서만 보인다. Anthropic 에이전트는 대화 중간 도구 변경으로 앞선 thinking이 무효가 되지 않게 1회차부터 `defer_loading`으로 숨긴 채 선언하고 방법 5에서 `tool_addition`으로 보인다. OpenAI 에이전트는 방법 1~4와 1회차의 도구 목록에서 빼고 방법 5, 7에서만 넣는다.
- **FR-003**: 모든 도구 호출과 결과(글자 수, cl100k 토큰 수)를 JSONL로 남긴다.
- **FR-004**: 채점기는 PeekIt 코드와 데이터 모델에 기대지 않아야 한다.
- **FR-005**: 벤치는 의존성 그룹 `bench`로 실행한다(`openai`는 007의 OpenAI 호환 제공자 때문에 기본 의존성이기도 하다). 키는 `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`에서 읽는다. 벤치의 PeekIt 내부 LLM은 사용자의 모델 설정(007)을 따르지 않고 Anthropic API의 `claude-haiku-5-5`로 고정한다.
- **FR-006**: 실험 출력(`bench/*/results/`)과 정보 양 변형 작업(`tasks/_vol*.json`)은 커밋하지 않는다.
- **FR-007**: 주 에이전트 모델을 바꿔 돌릴 수 있어야 한다. 현재 운용은 Anthropic의 sonnet, opus와 OpenAI의 terra, sol 네 모델이다.
- **FR-008**: 같은 실행은 돌린 날과 상관없이 같은 판정을 받아야 한다. 전처리와 `check()`에 작업의 오늘 날짜를 넘긴다.

### Key Entities

- **작업 파일**(`tasks/<id>.json`): 분야, 제목, 계획일과 실행일(데이터에 날짜가 있는 작업은 실행하는 날짜 `run_date`도), 사용자의 요청, 월요일 데이터(컬렉션), 도구 인터페이스(슬롯, action 인자), `expected_plan`, 미끼, 경우 1~6(changes, 정답 acts, must_not, must_ask).
- **실행 기록**(`runs.jsonl`): 작업, 경우, 방법, 반복, 상태(API 오류면 error), 끝내지 못한 까닭(`unfinished`), 사용량(주 에이전트, PeekIt 전처리), 시간, 채점.
- **실행기 기록**(`meta.jsonl`): 실행기를 돌릴 때마다 한 줄. 명령 인자, 커밋, 벤치와 `peekit_checkit`에 커밋 안 한 변경이 있는지, 패키지 버전, 주 에이전트와 내부 모델.
- **방법**: 1~5, 7 (위 표).
- **사전 등록**(`prereg/<날짜>.md`): 유료 실행 전에 커밋하는 실험 설계, 가설, 분석 방법. 분석은 같은 커밋의 스크립트(`analyze_final.py`)로 하고, 결과를 본 뒤 바꾼 것은 문서 끝에 날짜와 이유를 적는다.
- **제품 실측 기록**(`bench/e2e/results/<이름>/`): 1회차 시도(`phase1.jsonl`, 계획 저장 여부와 등록 규칙, 비용), 받아들인 1회차(`sessions.json`), 2회차(`runs.jsonl`, 채점, 판정 흐름, 도구, 토큰, 비용), stream-json 원본(`logs/`). 작업 폴더와 설정 폴더는 `--work`(기본 `/tmp/peekit-e2e/<이름>`)에 둔다.
- **판정만 다시 내기**(`rejudge.py`, `rejudge.jsonl`): 저장된 1회차 등록, 또는 같은 입력으로 다시 한 전처리의 등록으로 경우 1~6의 `check()` 판정을 정답 판정과 비교한 기록. 에이전트가 없어 검증 서버만의 정확도다.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: `tests/test_bench.py`(selftest, validate, make_volume dry-run)가 API 없이 통과한다.
- **SC-002**: 같은 작업과 경우에서 방법 5의 판정이 정답 판정과 같다(selftest의 `_smoke`).
- **SC-003**: 요약 표가 방법마다 정확도와 처리 토큰을 함께 보인다.

## Assumptions

- 실험자는 API 키와 예산을 가진다. 자동 테스트는 API를 부르지 않는다.
- TravelPlanner 데이터와 코드는 레포 밖에 있다.

## 알려진 불일치

- **벤치와 제품의 판정 범위**: 벤치의 방법 5, 7은 모든 `act` 앞에서 계획 판정(`check()`)을 볼 수 있지만, 제품(0.8.x)은 계획 판정을 작업 폴더의 파일 수정에만 쓰고 Bash와 외부 MCP 행동은 도구 계약만 본다(`runtime/host.py`, 계약이 어긋나면 늘 "PeekIt BLOCK."). 그래서 경우 4, 5(바뀐 후보, 가격)를 외부 행동 앞에서 잡는 것은 아직 벤치에서만 잰 능력이다. 방법 7의 글은 0.8.5까지 제품이 파일 수정을 막을 때의 글(판정, 바뀐 위치, 다시 읽고 시도하라는 안내)을 따른다. 0.8.6부터 제품은 방법 5처럼 이유, 새 값, 할 일을 `peekit_status`로 준다.

- **travelplanner는 보관용 과거 실험(코어 미연동)**: `pilot_shift.py` 등은 TravelPlanner 규칙에 맞춘 자체 확인 코드를 쓰며 constitution VI의 예외다. `bench/travelplanner/change_rules.md`와 `design_v4.md`가 레포에 없어 `llmfree.py`는 현재 실행할 수 없고, `multiprocessing`의 `fork`를 써 Windows 네이티브에서 돌지 않으며 `pandas`/`tiktoken`도 `bench` 그룹에 없다. 현재는 초반 보조 실험 보관 용도로만 둔다.
- **옛 경로 및 없는 문서 참조**: travelplanner 스크립트의 사용법이 `research/travelplanner/...`, `tp_measure.py` 같은 예전 경로를 적고, `grade.py`, `make_volume.py`, `analyze_volume.py`가 레포에 없는 "SPEC.md"를 가리킨다. `analyze.py` 사용법은 예전 이름(`analyze_reps.py`)과 예전 시나리오 수(72개; 현재 23개 × 6 = 138개)를 적는다.
- **기본 모델과 가격표**: 코드의 기본 주 에이전트는 Haiku 5.5인데, 운용은 sonnet, opus, terra, sol로 한다. 모델별 실행은 `--model`과 `--out`으로 맞춘다. `agent.PRICES`에는 `claude-haiku-5-5`와 `gpt-5.4-mini` 단가만 있어, 운용 모델로 돌리면 `summarize.py`의 비용은 `-`이고 `analyze.py`는 비용을 `$0`으로 적는다.
