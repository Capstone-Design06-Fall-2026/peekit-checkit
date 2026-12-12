# Feature Specification: 판정 엔진 (전처리 → 등록 → Peek/Check)

**Feature Branch**: `001-judgment-engine`

**Created**: 2026-12-06

**Status**: Baseline (2026-12-06 구현 기준)

**Input**: 현재 구현 및 의도 정렬 기준 spec(2026-12-09 점검 반영). 대상 코드는 `peekit_checkit/core/`(`preprocess.py`, `spec.py`, `engine.py`, `llm.py`, `contracts.py`, `evidence.py`, `linediff.py`). 내부 LLM 제공자 구현(`peekit_checkit/providers/`)은 007이 다룬다

## 개요

AI 에이전트는 계획을 세운 뒤 나중에 실행한다. 그 사이에 계획이 기댄 정보가 바뀌면 낡은 판단으로 실행하게 된다.
전부 다시 읽고 다시 계획하면 안전하지만 비싸다. 판정 엔진은 계획이 기대는 조건을 미리 적어 두고, 실행 직전에
바뀐 소스만 다시 읽어 KEEP, REFRESH, REPLAN, BLOCK 가운데 하나를 낸다.

엔진은 외부 라이브러리 없이 동작하는 순수 코어이며 MCP, 훅, 저장소를 모른다(constitution I). 실제 사용(002)과 벤치마크(006)가 같은 입력으로 같은 엔진을 부른다.

엔진의 역할은 최적의 의사결정을 대신 내리는 것이 아니라 **낡은 판단으로 잘못 실행하는 것을 막는 것**이다. 따라서 기존 선택이 여전히 조건을 만족하면 더 나은 새 후보가 생겨도 KEEP을 내고, 조건이 깨졌는데 바꿀 후보가 없으면 BLOCK으로 막는다.

문서 형식 처리는 JSON과 비-JSON의 이분법이 아니라 계층 구조다. 모든 텍스트 소스에 대한 기본 fallback으로 **줄 범위 diff**(`linediff.py`)가 동작하고, 그 앞단에서 JSON 등 구조화 형식 파서가 먼저 처리되며 앞으로 다른 구조화 형식도 같은 위치에 확장할 수 있다.

### 용어

- **소스**: 계획의 근거가 되는 읽을 수 있는 대상. URI로 가리킨다(작업 폴더 파일, `https://`, `github://`, `webdav://`).
  버전과 내용을 가진다.
- **의존관계(규칙)**: 행동이 옳기 위해 실행 시점에도 성립해야 하는 조건 하나. 어느 소스의 어느 값을 보는지, 깨지면
  어떤 판정을 내는지를 가진다.
- **의존관계의 세 출처와 판정**

  | 출처 | 엔진의 규칙 | 깨졌을 때 |
  |---|---|---|
  | 도구 계약: 되돌릴 수 없는 행동이 안전하려면 성립해야 하는 것 | `contracts` (absent, equals, unchanged) | BLOCK |
  | 판단 전제: 계획할 때 거친 판단 경로 | `choices`, `budget` | 조건을 지키는 다른 후보가 있으면 REPLAN, 없으면 BLOCK |
  | 〃 | `watches`, text 인자의 글자 수 제한(`max_len`) | 후보를 찾지 않고 REPLAN (근거 소스가 사라지면 BLOCK) |
  | 〃 | `conditions` (후보 목록이 없는 단일 소스의 조건) | 바꿀 후보가 없으므로 BLOCK |
  | 인자 바인딩: 행동 인자가 소스 값을 그대로 옮겨 온 것 | `bindings` (value, total) | REFRESH (새 인자를 함께 냄, LLM을 다시 부르지 않음) |

- **Peek**: 소스의 버전만 확인하는 것. **Check**: 버전이 바뀐 소스만 다시 읽어 규칙을 다시 계산하는 것.
- 판정 이름과 출처 구분은 선행 연구 Lyu et al.(arXiv:2609.08015)의 용어를 따랐다(진행 보고서 v3 기준).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - 바뀐 것이 없으면 그대로 실행한다 (Priority: P1)

계획이 기대는 소스의 버전이 모두 그대로이면, 엔진은 아무것도 다시 읽지 않고 KEEP을 낸다.

**Why this priority**: 대부분의 실행은 바뀐 것이 없다. 이때 비용이 거의 들지 않아야 이 방식이 전부 다시 읽기보다 낫다.

**Independent Test**: `tests/test_engine.py::test_peek_reads_only_what_changed`, `test_cases_match_answers`

**Acceptance Scenarios**:

1. **Given** 등록된 계획과 버전이 모두 같은 소스, **When** `check()`를 부르면, **Then** 다시 읽은 소스(`reread`)는 비어 있고, `$today` 조건이 날짜로 깨진 경우(US3 시나리오 5)가 아니면 판정은 KEEP이다.
2. **Given** 계획이 쓰는 소스에서 계획과 상관없는 필드만 바뀜, **When** `check()`, **Then** 그 소스만 다시 읽고, 규칙이 보는 값이 그대로이면 KEEP이다.
3. **Given** 규칙이 가리키지 않는 소스가 바뀜, **When** `check()`, **Then** 그 소스는 등록 버전 목록에 없으므로 Peek하지도 읽지도 않는다.

---

### User Story 2 - 옮겨 쓴 값만 바뀌면 인자만 새로 실행한다 (Priority: P1)

행동 인자가 소스 값을 그대로 옮겨 온 것이고 그 값만 바뀌었으면, 엔진은 REFRESH와 함께 새 인자를 낸다.

**Why this priority**: 다시 계획하지 않고 값만 바꿔 실행하는 것이 이 방식이 아끼는 핵심 경우다.

**Independent Test**: `tests/test_engine.py::test_refresh_gives_new_arguments`

**Acceptance Scenarios**:

1. **Given** `bindings`에 value 인자(배수 `times` 포함)가 있음, **When** 그 필드가 바뀌면, **Then** REFRESH이고 `new_args`에 바뀐 인자가 반영된 단계가 들어 있다.
2. **Given** `budget`과 total 인자, **When** 항목 값이 바뀌어 총액이 바뀌었지만 한도 안이면, **Then** REFRESH이고 total 인자가 새 총액이다.
3. **Given** 판정이 BLOCK, **When** 결과를 만들면, **Then** `new_args`는 비어 있다.

---

### User Story 3 - 판단 전제가 깨지면 그 부분만 다시 정한다 (Priority: P1)

계획이 고른 항목이 조건을 어기게 되었거나, 감시하던 입력이 바뀌었거나, 예산을 넘거나, 써 둔 글이 낮아진 글자 수
제한을 넘으면, 엔진은 REPLAN과 함께 다시 정할 부분을 낸다. 고른 항목과 예산은 후보를 찾아 함께 내고, 후보가 없으면 BLOCK이다. 감시한 입력과 글자 수 제한은 후보 없이 REPLAN이다(FR-004).

**Why this priority**: 계획 전체가 아니라 깨진 분기만 고치게 하는 것이 정확도와 비용을 함께 지킨다.

**Independent Test**: `tests/test_engine.py::test_replan_lists_candidates_in_rank_order`, `test_clock_conditions_are_checked_without_a_change`

**Acceptance Scenarios**:

1. **Given** choice의 고른 항목이 조건을 어기게 됨, **When** 컬렉션에 조건, 예산, 그 슬롯의 계약을 모두 지키는 다른 후보가 있으면, **Then** REPLAN이고 후보는 `rank`(min/max) 순으로 최대 5개까지 글로 보이며, 그 발견(finding)의 `candidates`에 모두 담긴다. 예산 초과로 난 REPLAN 발견에는 `candidates`가 없다.
2. **Given** 같은 상황에서 후보가 없음, **When** `check()`, **Then** BLOCK이다.
3. **Given** choice가 아닌 단일 소스의 `conditions`가 깨짐, **When** `check()`, **Then** 바꿀 후보가 없으므로 BLOCK이다.
4. **Given** `watches`의 값이 바뀜, **When** `check()`, **Then** REPLAN이다.
5. **Given** 조건 값이 `"$today"`, **When** 소스가 바뀌지 않았어도 날짜가 지나 조건이 깨지면, **Then** 그 규칙의 판정을 낸다.
6. **Given** text 인자와 `max_len`, **When** 제한이 낮아져 계획의 글이 넘으면, **Then** REPLAN이다.

---

### User Story 4 - 도구 계약이 깨지면 실행하지 않는다 (Priority: P1)

되돌릴 수 없는 행동에 걸린 계약(중복 예약 없음, 공지가 정상, 브랜치 head가 그대로 등)이 깨지면 BLOCK이다.

**Why this priority**: 되돌릴 수 없는 행동의 안전 조건이다.

**Independent Test**: `tests/test_engine.py::test_block_names_the_contract`, `tests/test_engine.py::test_absent_contract_path_on_empty_list_blocks_once_a_record_appears`, `tests/test_contracts.py`

**Acceptance Scenarios**:

1. **Given** absent 계약, **When** 컬렉션에 match 조건과 맞는 기록이 생기면, **Then** BLOCK이고 이유에 계약의 message가 들어간다.
2. **Given** equals 계약, **When** 값이 기대와 달라지면, **Then** BLOCK이다.
3. **Given** unchanged 계약, **When** 계획 때의 값과 달라지면, **Then** BLOCK이다.
4. **Given** 계약 소스의 버전이 그대로이고 계획 때 지켜졌음, **When** `check()`, **Then** 다시 읽지 않는다.
5. **Given** JSON이 아닌 소스(HTML, 텍스트)에 pointer 없는 unchanged 계약, **When** 본문이 계획 때와 달라지면, **Then** BLOCK이고, 그대로면 KEEP이다.
6. **Given** JSON이 아닌 소스에 equals, absent 계약이나 pointer가 있는 unchanged 계약, **When** `capture()`, **Then** 원시 해석 오류가 아니라 JSON 근거가 필요하다는 이유와 대안(pointer 없는 unchanged)을 담은 오류(`NonJSONSource`)로 거부한다. 계획 뒤 소스가 JSON이 아니게 되면 `check()`는 같은 이유로 BLOCK이다.
7. **Given** absent 계약, **When** 목록에 기록이 있는데 match의 경로(도구 계약은 키)가 어느 기록에도 없으면, **Then** 같은 일이 이미 있는지 확인할 수 없으므로 지켜지지 않은 것으로 본다. 계획 시점이면 등록 오류라 고침 단계로 넘기고, 계획 뒤면 BLOCK이다. 빈 목록은 확인할 기록이 없어 지켜진 것으로 본다.

---

### User Story 5 - 내부 LLM이 계획의 규칙을 만든다 (Priority: P1)

사람이 규칙을 쓰지 않는다. 사용자의 요청, 계획, 에이전트가 읽은 소스, 도구 인터페이스를 내부 LLM(사용자가 고른 제공자와
모델, 기본값 없음)에 주면 구조화 출력으로 규칙을 받는다. 엔진이 소스에 맞춰 보고, 틀리면 문제를 알려 한 번 더 받는다. 끝내
실패하면 그 계획은 등록되지만 검사에서 항상 BLOCK이다. 에이전트가 근거로 지정한 소스에 규칙이 하나도 없으면, 그 소스를 통째로
감시해 바뀌면 다시 정하게 한다. 내부 LLM이 규칙을 빠뜨려도 근거의 변화가 그냥 지나가지 않게 하려는 것이다.

**Why this priority**: 규칙이 없으면 판정할 수 없다. 실패했을 때 통과시키지 않는 것이 fail-safe다.

**Independent Test**: `tests/test_engine.py::test_preprocess_repairs_once_then_blocks`, `test_prompt_shows_request_plan_and_sources`, `test_declared_source_without_rules_is_watched_whole`, `test_malformed_answer_or_provider_bug_never_raises`, `test_provider_or_normalizer_exceptions_block_instead_of_raising`, `test_change_to_an_unruled_declared_source_is_never_keep`, `tests/test_workspace.py::WorkspaceTests::test_empty_or_malformed_rules_still_block_changed_basis`

**Acceptance Scenarios**:

1. **Given** 첫 답이 소스와 맞지 않음, **When** `preprocess()`, **Then** 문제 목록을 붙여 다시 묻고(기본 2회), 맞는 답이면 등록한다.
2. **Given** 두 번 다 실패하거나 LLM 호출이 실패함(키 없음 포함), **When** `preprocess()`, **Then** 예외 없이 `invalid` 등록을 돌려주고, 그 등록의 `check()`는 "전처리 실패" BLOCK이다. 등록 중 소스를 읽다 난 예외(예: 답이 가리킨 후보 목록 `collection` 파일이 없거나 해석할 수 없음)도 등록 오류로 보고 다시 묻는다.
3. **Given** 경고만 있는 답, **When** 경고를 붙여 다시 묻고 그 답도 오류가 없으면, **Then** 경고 수와 상관없이 오류 없는 마지막 답을 경고와 함께 등록한다.
4. **Given** 서로를 무력화하는 규칙(choice 조건을 계약으로 반복, 바인딩한 필드를 watch, == 조건, 계약으로 고정, choice의 후보 목록을 watch), **When** 등록하면, **Then** 오류로 거부해 다시 받는다.
5. **Given** 에이전트가 계획의 근거로 지정한 소스(`PlanInput.declared`) 가운데 어떤 규칙도 읽지 않는 소스(빈 규칙 답 포함), **When** `preprocess()`, **Then** 그 소스를 짚어 한 번 더 묻고, 그래도 규칙이 없으면 그 소스 전체 watch(`path: ""`)를 더해 등록하고 경고로 알린다. 그 소스가 바뀌면 REPLAN, 사라지면 BLOCK이다. 근거가 없는 계획의 빈 규칙은 그대로 정상 등록이다.
6. **Given** 스키마와 모양이 다른 답(목록 자리에 글, 객체 자리에 목록, 모르는 enum 값)이나 제공자가 낸 어떤 예외, **When** `preprocess()`, **Then** 예외를 내지 않고 실패한 시도로 센다. 끝내 실패하면 `invalid` 등록이다.

---

### Edge Cases

- 소스를 읽을 수 없음(Peek 예외): 그 소스는 바뀐 것으로 보고 BLOCK.
- 소스가 사라짐(`missing`): 그 소스에 기댄 조건, watch, 계약, 바인딩은 BLOCK. 고른 항목의 소스가 사라지면 후보를 찾는다.
- 버전이 없는 소스(`versionless`): 매번 바뀐 것으로 보고 다시 읽는다.
- 검사 중 예외(Peek, 다시 읽기, 규칙 계산에서 난 모든 `Exception`): BLOCK. 도구 계약의 검사(`contracts.check`)도 같다.
- 등록 시점에 이미 조건이 깨졌거나, 계획에 없는 단계나 인자를 가리키거나, 한 인자에 바인딩이 둘 이상: 등록 오류.
- 소스 내용의 기본 fallback은 텍스트 줄 범위 diff(`linediff.py`)이며, 그 앞단에서 JSON 등 구조화 형식 파서가 먼저 처리된다. UTF-8이 아니면 내용의 digest로 다룬다.
- 도구 계약의 pointer, equals, absent는 JSON 소스에만 쓴다. pointer 없는 unchanged는 JSON 소스면 해석한 값을, 아니면 본문 바이트 전체를 digest로 비교한다. 그래서 열 때마다 바뀌는 HTML(시각, 토큰 등)에 건 unchanged 계약은 늘 BLOCK이다.
- LLM에 보이는 소스는 목록 20개, 글 20000자에서 자른다.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: 엔진은 판정 네 가지를 KEEP < REFRESH < REPLAN < BLOCK의 세기로 다루고, 결과는 발견(findings) 가운데 가장 센 판정이어야 한다.
- **FR-002**: `register()`는 규칙이 읽는 모든 소스의 버전과 규칙이 본 값(기준선)을 묶어 등록해야 한다. 에이전트가 읽은 스냅숏을 우선 쓰고, 나머지는 등록 시점에 읽는다.
- **FR-003**: `check()`는 등록된 모든 소스를 Peek하고, 규칙을 평가하려고 다시 읽는 것은 버전이 바뀐 소스뿐이어야 한다(같은 호출 안에서 소스마다 한 번). 단 REPLAN 후보를 찾을 때는 그 choice의 `collection`과 슬롯에 걸린 `absent` 계약의 `collection`을 버전과 상관없이 읽는다.
- **FR-004**: 도구 계약 위반은 BLOCK, 인자 바인딩의 값 변화는 REFRESH, 판단 전제 가운데 `choices`와 `budget`의 위반은 후보가 있으면 REPLAN, 없으면 BLOCK이고, `watches`와 `max_len`의 위반은 후보 없이 REPLAN(근거 소스가 사라지면 BLOCK), 단일 소스 `conditions`의 위반은 후보 없이 BLOCK이어야 한다.
- **FR-005**: REFRESH 결과는 바뀐 인자를 반영한 단계 목록(`new_args`)을 함께 내야 한다.
- **FR-006**: 후보를 찾는 REPLAN(`choices`, `budget`) 결과는 다시 정할 슬롯과 조건, 예산, 계약을 모두 지키는 후보를 rank 순으로 내야 한다.
- **FR-007**: 소스를 읽을 수 없거나, 전처리가 실패했거나, 검사 중 예외가 나면 BLOCK이어야 한다.
- **FR-008**: 전처리 스키마는 모든 필드가 필수이고 union이 없어야 한다(구조화 출력 제약). "없음"은 빈 문자열, 값은 JSON 글, 예산 한도 0은 예산 없음이다.
- **FR-009**: 참조는 `@슬롯/포인터`(고른 항목을 따라감)나 `소스URI#/포인터`, 자리는 `소스URI` 또는 `소스URI#/포인터` 글이어야 한다. 포인터는 JSON Pointer다.
- **FR-010**: 전처리는 실패한 답에 문제 목록을 붙여 최대 `attempts`(기본 2)번 묻고, 끝내 실패하면 예외 대신 BLOCK되는 등록을 돌려줘야 한다. 답의 모양은 스키마의 타입과 enum으로 먼저 검사하고, 내부 LLM 호출, 정규화, 등록에서 난 모든 `Exception`을 실패한 시도로 센다.
- **FR-011**: 엔진(`engine.py`)은 표준 라이브러리만 쓴다. 코어는 내부 LLM을 `structured(system, prompt, schema)` 인터페이스(`llm.py`의 `StructuredLLM`)와 `LLMError`로만 다루고, 어떤 제공자가 답하는지 모른다. 제공자 구현과 키는 코어 밖에 있다(007).
- **FR-012**: 결과는 판정, 발견 목록(판정, 글, 소스, 포인터), Peek한 수, `reread`(버전이 바뀌었거나 사라졌거나 확인할 수 없던 등록 소스), BLOCK/REPLAN/REFRESH별 목록, 새 인자를 담아야 하고 `describe()`로 사람이 읽을 글을 만들 수 있어야 한다.
- **FR-014**: 전처리 입력의 소스가 에이전트가 지정한 계획의 근거이면(`declared`, 런타임의 `peekit_save_plan`), 어떤 규칙도 읽지 않는 근거(choice 후보 목록 포함 어떤 자리에도 안 나오는 소스)마다 전체 watch를 더해 등록해야 한다. 더하기 전에 그 근거를 짚어 한 번 더 묻는다. 벤치처럼 읽은 소스를 모두 넘기는 입력(`declared=false`)에는 더하지 않는다.
- **FR-015**: 조건의 비교 연산(`==`, `!=`, `>=`, `<=`, `>`, `<`, `in`, `contains`, `len<=`)에서 `in`은 값이 목록에 있음, `contains`는 값이 목록이면 그 항목이 있음이고 글이면 그 말이 들어 있음이어야 한다. 숫자는 1e-9 안의 차이를 같은 값으로 본다.
- **FR-013**: 문서 형식 처리는 계층 구조여야 한다. 모든 텍스트 파일의 기본 fallback은 histogram 기반 줄 범위 diff(`linediff.py`)로 감시 대상 줄 밖의 변경을 무시하고, 그 앞단에서 JSON 등 구조화 형식 파서가 먼저 적용되어 다른 형식도 같은 방식으로 확장할 수 있어야 한다. 코어는 외부 전용 검토 API에 의존하지 않고, 판정은 등록한 규칙의 발견만으로 정한다.

### Key Entities

- **PlanInput**: 사용자의 요청, 계획(`steps`: action과 args, `choices`: 슬롯 → 고른 항목 URI), 읽은 소스 스냅숏, 도구 인터페이스, 추가 맥락, 소스가 에이전트가 지정한 근거인지(`declared`).
- **Spec(전처리 결과)**: `choices`, `conditions`, `watches`, `bindings`, `budget`, `contracts`.
- **Registration**: 형식 번호, 계획, 정규화된 spec, 소스별 버전, 기준선(값, 바인딩, 총액, watch digest, 계약 상태, 고른 항목 id), 경고. 실패하면 `invalid` 이유 목록.
- **Check 결과**: 판정, 발견 목록, 다시 읽은 소스, 새 인자.
- **ToolContract** (`contracts.py`): equals, unchanged, absent 계약을 소스에 직접 거는 공개 API. 런타임에서는 에이전트가 `peekit_save_contract`(002 US7)로 저장한다.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Peek으로 모든 소스의 버전이 등록 버전과 같다고 확인된 검사(`versionless`, `missing`, Peek 실패는 바뀐 것으로 본다)는 어떤 소스의 `read()`도 다시 부르지 않는다(스냅숏을 새로 만들지 않음). 단 작업 폴더 파일의 `peek()`은 버전을 내려고 파일 내용을 해시하고, `$today` 조건이 깨져 후보를 찾으면 `collection`을 읽는다(FR-003).
- **SC-002**: `tests/test_engine.py`의 경우별 정답 시험(`test_cases_match_answers`)이 모두 통과한다.
- **SC-003**: 전처리가 실패한 계획은 어떤 경우에도 KEEP, REFRESH, REPLAN을 받지 않는다.
- **SC-004**: 엔진 모듈은 외부 패키지 없이 import된다.
- **SC-005**: `declared` 입력으로 등록된 계획은, 어떤 규칙도 읽지 않던 근거가 바뀌면 KEEP을 받지 않는다(무작위 규칙 시험 `test_change_to_an_unruled_declared_source_is_never_keep`).

## Assumptions

- 모든 텍스트 소스는 줄 범위 diff를 기본 fallback으로 두고, 구조화 형식(현재 JSON)은 앞단 파서로 JSON Pointer 값을 가리킨다.
- 내부 LLM은 제공자가 무엇이든 JSON 스키마로 강제한 출력으로 답한다. 기본 제공자는 없고, 고르기 전에는 호출이 실패한다(007).
- 날짜 조건의 "오늘"은 검사하는 기기의 날짜다.
- 엔진은 등록한 소스만 Peek한다. 등록하지 않은 소스의 변경은 보지 않는다. 고른 항목이 조건을 지키는 동안에는 순위를 다시 매기지 않으므로, 컬렉션에 더 나은 후보가 새로 생겨도 KEEP이다.

## 알려진 불일치

- **예산 초과의 후보 찾기**: 예산을 넘으면 소스가 바뀐 예산 항목의 슬롯에서만 후보를 찾는다. 고정 항목이 올라 넘었거나, 바뀌지 않은 다른 슬롯에만 예산 안의 후보가 있으면 후보가 있어도 BLOCK이다. 또 예산 항목의 필드가 사라지거나 숫자가 아니게 되면 총액을 계산하지 못해 예산 검사를 건너뛴다(다른 규칙이 그 필드를 보지 않으면 KEEP).
- **`reread`의 뜻**: `reread`는 실제로 읽은 목록이 아니라 바뀐 것으로 본 등록 소스 목록이다. Peek이 실패하거나 사라져 읽지 않은 소스도 들어가고, 후보를 찾느라 읽은 등록 외 컬렉션은 빠진다.
- **fail-safe 2, 3번**: constitution III의 "고친 직후 재검증에서 같은 분기가 또 REPLAN이면 BLOCK"과 "compare-and-execute가 두 번 거부되면 BLOCK"을 세는 코드는 없다. 매 검사가 독립이다. 2번은 등록 검증이 대신 맡는다. 다시 저장한 계획이 고른 항목이 조건을 어기거나 조건이 저장 시점에 이미 깨져 있으면 등록 오류라 BLOCK이다. 저장 뒤 근거가 또 바뀌어 나는 REPLAN은 새 변화로 보고 따로 막지 않는다. 3번은 막는 것이 없다.
- **compare-and-execute**: 정의에서는 KEEP일 때 검증한 버전을 함께 보내 실행한다. 지금 엔진은 판정만 내고, 실행 쪽 버전 대조는 런타임의 파일 기준선 확인(002)에만 있다.
- **계약 구현이 둘이다**: `contracts.py`의 `ToolContract`/`capture`/`check`는 런타임의 `peekit_save_contract`와 Bash, 외부 MCP 실행 직전 검사(002 US7)만 쓰고 벤치는 쓰지 않는다. 계획(`peekit_save_plan`)의 판정은 전처리가 만든 `spec.contracts`로 한다.
- **인자 값의 근거 추적**: 바인딩이 없는 인자의 값이 근거에서 온 것인지는 보지 않는다. 그 근거에 다른 규칙이 하나라도 있으면 통째 감시를 더하지 않으므로, 옮겨 쓴 값이 바뀌어도 KEEP일 수 있다. 값이 있는 자리를 규칙이 덮는지 보는 검사는 따로 다룬다.
- **없는 문서 참조**: `contracts.py` docstring이 가리키는 "world.py"는 레포에 없다(예전 손으로 쓴 규칙 코드). 벤치 docstring의 "SPEC.md"는 006에 적었다.
