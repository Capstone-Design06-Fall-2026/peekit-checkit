# Feature Specification: MCP 서버와 작업 상태

**Feature Branch**: `002-mcp-server`

**Created**: 2026-12-06

**Status**: Baseline (2026-12-06 구현 기준)

**Input**: 현재 구현 기준 spec. 대상 코드는 `peekit_checkit/runtime/`(`server.py`, `workspace.py`, `drafts.py`, `state.py`)

## 개요

MCP 서버는 PeekIt CheckIt의 본체다. 보고서는 이 서버를 에이전트와 외부 서비스 사이의 검증-필터링 계층으로 정의한다.
지금 구현은 에이전트가 파일을 고치기 전에 계획을 받아 판정 엔진(001)에 등록하고, 실행 직전에 그 계획이 기대는
소스를 다시 확인한다(보고서 이후 바뀐 점 참고).

- 실행: `uvx --from git+https://github.com/Capstone-Design06-Fall-2026/peekit-checkit peekit-checkit` (stdio).
  진입점은 `peekit_checkit.runtime.server:main`이다.
- 작업 폴더: 환경변수 `PEEKIT_WORKSPACE`, 없으면 `CLAUDE_PROJECT_DIR`, 없으면 현재 폴더.
- 흐름: 계획 등록(`peekit_save_plan`) → 의존관계 레지스트리(작업 상태) → 행동 직전 Peek/Check/판정 → 검증 기록.

Claude Code 훅으로 이 서버를 부르는 어댑터(`runtime/host.py`, `peekit_hook`)는 004에, 외부 소스는 003에 적는다.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - 파일을 고치기 전에 계획을 저장한다 (Priority: P1)

에이전트는 작업 폴더의 파일을 고치기 전에 수정 대상, 짧은 제목, 읽은 소스, 쓸 값, 사용자의 요청을
`peekit_save_plan`으로 보낸다. 서버는 소스를 읽어 전처리(001)하고, 그 결과를 대상 파일의 대기 계획으로 저장한 뒤
revision을 돌려준다.

**Why this priority**: 계획이 등록되어야 그 뒤의 모든 검사가 가능하다.

**Independent Test**: `tests/test_workspace.py::WorkspaceTests::test_keeps_unrelated_field_and_refreshes_only_bound_field`, `test_preprocessing_failure_is_stored_and_blocks`

**Acceptance Scenarios**:

1. **Given** 사용하기가 켜짐, **When** target, action, sources, values, request로 저장하면, **Then** `{target, revision, registered, errors, warnings}`를 돌려주고 revision이 1 오른다.
2. **Given** 전처리가 실패함, **When** 저장하면, **Then** 계획은 저장되고 `registered: false`이며, 다시 저장하거나 계획이 닫힐 때까지(FR-011, 연결된 작업 삭제 포함) 그 대상의 수정은 BLOCK이다.
3. **Given** 대기 계획이 있음, **When** 다른 revision으로 저장하면, **Then** "작업 버전이 달라졌습니다" 오류다. 단 제목, 기준선, 등록이 모두 같은 저장(Edge Cases)이면 revision 검사 없이 기존 revision을 돌려준다.
4. **Given** request가 비었거나 sources가 비었거나 target이 sources에 들어 있음, **When** 저장하면, **Then** 오류다.
5. **Given** target이 외부 주소(`https://` 등), **When** 저장하면, **Then** 거부한다(constitution V).

---

### User Story 2 - 수정 직전에 계획을 다시 확인한다 (Priority: P1)

수정 직전에 서버는 대상 파일이 계획 때와 같은지 보고, 계획의 의존관계를 엔진으로 검사한다. KEEP이 아니면 수정을
막고 판정을 기록한다.

**Why this priority**: 낡은 판단으로 실행하는 것을 막는 순간이다.

**Independent Test**: `tests/test_workspace.py::WorkspaceTests::test_retry_concurrent_edit_and_last_moment_changes`, `test_unobserved_partial_changed_or_retargeted_files`

**Acceptance Scenarios**:

1. **Given** 대기 계획, **When** `Workspace.begin_write()`에서 대상 파일이 계획 때와 다르면, **Then** BLOCK("수정할 파일이 바뀌었습니다")을 돌려준다.
2. **Given** 대기 계획, **When** 엔진 판정이 KEEP이 아니면, **Then** 그 판정과 바뀐 곳(`changes`)을 돌려주고 수정을 예약하지 않는다.
3. **Given** KEEP, **When** `begin_write()`, **Then** 대상에 120초짜리 수정 예약(claim)을 잡는다. 다른 세션이 같은 파일을 예약 중이면 오류다.
4. **Given** 계획 없는 일반 수정, **When** 이 세션이 읽은 뒤 파일이 바뀌었으면, **Then** "다시 읽어 주세요" 오류다.
5. **Given** 수정 성공, **When** `finish_write(complete=True)`(기본값, SDK 호출자가 행동 완료를 확인해 주는 경로), **Then** 그 revision의 계획을 바로 닫는다.
6. **Given** 수정 성공, **When** `finish_write(complete=False)`(Claude Code 훅 경로), **Then** 계획이 걸린 예약이고 쓴 내용으로 지금 파일 버전을 확인할 수 있을 때만 그 버전을 기준선과 쓰기 기록(`writes`)에 남긴다. 계획은 작업 완료 신호(US4)를 기다린다. 확인할 수 없으면 쓰기 기록이 생기지 않아 작업 완료로도 계획이 닫히지 않는다.
7. **Given** 수정 성공, **When** 어느 경로든, **Then** 이 세션의 대상 읽기 기록을 지운다. 성공이든 실패든 예약은 지운다.

---

### User Story 3 - 세션이 실제로 읽은 버전만 근거로 받는다 (Priority: P1)

호스트 세션에서는 계획의 근거마다 그 세션이 읽은 버전과 지금 버전이 같아야 한다. 수정 대상은 이미 있는
파일이면 그 세션이 읽은 버전이어야 한다. 새 파일이거나, 같은 revision의 대기 계획에 기록된 기준선과 지금 버전이 같으면 다시 읽지 않아도 된다.

**Why this priority**: 에이전트가 보지 않은 내용을 근거로 등록하면 판정이 의미를 잃는다.

**Independent Test**: `tests/test_external_runtime.py::ExternalRuntimeTests::test_external_source_must_be_read_through_peekit_first`, `tests/test_workspace.py::WorkspaceTests::test_unobserved_partial_changed_or_retargeted_files`

**Acceptance Scenarios**:

1. **Given** 세션이 파일 전체를 읽음(부분 읽기 아님), **When** 그 파일을 근거로 저장하면, **Then** 받아들인다.
2. **Given** 세션이 읽지 않았거나 읽은 뒤 바뀐 근거, **When** 저장하면, **Then** "이 세션에서 근거 파일을 다시 읽어 주세요" 오류다. 같은 revision의 대기 계획이 이미 그 버전을 쓰고 있으면 예외다.

---

### User Story 4 - 다음 세션에서 이어 받는다 (Priority: P2)

계획과 상태는 작업 폴더 밖의 사용자 상태 폴더에 남는다. 새 세션의 첫 프롬프트나 `peekit_status(include_pending)`,
`peekit_action("check")`로 대기 중인 수정과 그 판정을 다시 본다.

**Why this priority**: 계획과 실행 사이에 세션이 바뀌는 것이 이 문제의 전형적인 상황이다.

**Independent Test**: `tests/test_workspace.py::WorkspaceTests::test_project_copy_starts_off_and_old_records_stay_in_place`, `test_plain_tasks_and_host_edits_without_field_metadata`, `test_native_completion_needs_matching_write_and_task`

**Acceptance Scenarios**:

1. **Given** 대기 계획들, **When** `peekit_status(include_pending=true, offset)`, **Then** 8개씩 대상, 제목, revision, 판정, 바뀐 위치를 데이터로 돌려준다.
2. **Given** 대기 계획, **When** `peekit_action("check")`, **Then** 가장 센 판정을 `last_check`에 기록하고 상태에 보인다.
3. **Given** 일반 작업(TaskCreate)과 연결된 계획, **When** 작업이 completed이고 그 revision의 기록된 쓰기 버전과 지금 파일이 같으면, **Then** 계획을 닫는다. 작업 상태만으로는 닫지 않는다.
4. **Given** 근거가 아직 연결되지 않은 작업, **When** 이어 받으면, **Then** "근거가 아직 연결되지 않았습니다" BLOCK으로 보인다.
5. **Given** 예전 형식(스키마 5 이전)의 대기 계획, **When** 열면, **Then** "peekit_save_plan으로 다시 등록해 주세요" BLOCK이다.

---

### User Story 5 - 사용하기를 켜고 끈다 (Priority: P2)

작업 폴더마다 사용자가 명시적으로 켜야 동작한다. 꺼져 있으면 `peekit_status()`(대기 목록 없이)와 `peekit_set_mode`만 동작하고, 나머지 도구는 오류를 내며 훅은 아무것도 하지 않는다.

**Why this priority**: 받은 프로젝트를 여는 것만으로 PeekIt이 개입하면 안 된다.

**Independent Test**: `tests/test_workspace.py::WorkspaceTests::test_project_copy_starts_off_and_old_records_stay_in_place`, `test_opt_out_does_not_need_a_readable_database`

**Acceptance Scenarios**:

1. **Given** 처음 여는 작업 폴더나 그 복사본, **When** `peekit_status()`를 부르면, **Then** `mode: "off"` 상태를 돌려준다. `peekit_status(include_pending=true)`나 다른 7개 도구를 부르면 "사용하기를 먼저 켜 주세요" 오류다.
2. **Given** `peekit_set_mode(true)`, **When** 켜면, **Then** 이전 예약과 표시용 판정을 지우고 동의 파일을 만든다.
3. **Given** 상태 DB를 읽을 수 없음, **When** `peekit_set_mode(false)`, **Then** 그래도 끌 수 있다.

---

### User Story 6 - 지원서 초안을 근거와 함께 저장한다 (Priority: P3)

인턴 지원서 초안(공고 JSON의 q1, q2... 문항)을 작성 자료(이력서, 경험 파일)와 함께 저장한다. 저장할 때마다
전처리하고, 다시 열 때 엔진으로 검사한다. 지원서를 제출하지는 않는다. 초안은 파일 계획과 다른 DB(`drafts.sqlite3`)에
두고, 근거는 작업 폴더 파일만 받는다(외부 소스 없음).

**Why this priority**: 파일 수정 외의 도메인 어댑터 예시이자 데모 시나리오다.

**Independent Test**: `tests/test_drafts.py`

**Acceptance Scenarios**:

1. **Given** 공고와 자료, **When** `peekit_open_draft`, **Then** 양식, 답, 자료 글, `evidence`, revision을 돌려준다. `question_ids`나 `read_materials`를 주면 그 부분만 돌려준다.
2. **Given** open/check의 evidence와 revision, 사용자의 요청, **When** `peekit_save_draft`, **Then** 답의 글자 수 제한과 빈 답을 확인하고 전처리해 revision+1로 저장한다.
3. **Given** 읽은 뒤 자료가 바뀜, 다른 세션이 먼저 저장, 바뀐 근거로 재확인하지 않은 답, 빈 요청, **When** 저장하면, **Then** 오류다.
4. **Given** 직전 초안의 판정이 BLOCK, **When** 저장하면, **Then** "저장 보류" 오류다. 단 직전 초안이 전처리 실패나 예전 형식이라 등록이 무효(`invalid`)면 이 검사를 건너뛰고 다시 저장할 수 있다(복구 경로).
5. **Given** 저장된 초안, **When** `peekit_check`, **Then** 판정, 이유, 바뀐 자료와 공고 필드, 답하지 않은 문항, 제한을 넘은 답을 돌려준다.

---

### Edge Cases

- 같은 내용으로 다시 저장: 초안은 입력 해시가 같으면 전처리 없이 같은 revision을 돌려준다. 파일 계획은 전처리를 다시 돌린 뒤 등록 전체가 같을 때만 revision을 올리지 않는데, 실제 LLM의 등록에는 호출 사용량(소요 시간 포함)이 들어가 사실상 매번 revision이 오른다.
- 다른 수정이 진행 중(유효한 claim): 계획 저장도 거부한다.
- 상태 폴더가 작업 폴더 안에 있거나 심볼릭 링크임: 거부한다. 상태 DB에 trigger나 view가 있으면 거부한다.
- 상태 DB가 더 새 스키마: "더 새 버전의 피킷에서 저장됐습니다" 오류.
- 도구 안에서 난 `ValueError`, `OSError`, `sqlite3.OperationalError`, `LLMError`는 MCP `ToolError`로 돌려준다.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: 서버는 stdio MCP 서버 `peekit`으로 떠야 하고, 모델에게 보이는 도구는 `peekit_save_plan`, `peekit_read_source`, `peekit_status`, `peekit_set_mode`, `peekit_action`, `peekit_list_drafts`, `peekit_open_draft`, `peekit_check`, `peekit_save_draft`다.
- **FR-002**: `peekit_save_plan`은 근거를 읽어 전처리하고, 실패해도 계획을 저장해 그 대상의 수정을 BLOCK해야 한다.
- **FR-003**: 수정 대상은 작업 폴더 안의 파일만 받고, 외부 주소는 거부해야 한다.
- **FR-004**: 수정 직전 검사는 대상 파일의 기준선과 엔진 판정을 함께 보고, 가장 센 판정을 내야 한다.
- **FR-005**: 수정 예약은 대상마다 하나다. 120초가 지난 예약은 다른 `begin_write()`가 지우고 새로 잡을 수 있고, 계획 저장은 그 예약을 무시한다(지우지는 않음). 같은 세션과 호출 ID의 재시도는 허용한다. `finish_write()`는 만료 시각을 보지 않으므로, 회수되지 않은 예약이면 120초가 지나도 완료를 받아들인다.
- **FR-006**: 호스트 세션이 있으면 근거는 그 세션이 완전히 읽은 버전이어야 한다. 같은 revision의 대기 계획에 기록된 근거 버전과 지금 버전이 같으면 예외다. 대상은 이미 있는 파일이고 같은 revision의 대기 계획 기준선과 다를 때만 그 세션이 읽은 버전이어야 한다.
- **FR-007**: 상태는 사용자 상태 폴더(`%LOCALAPPDATA%\peekit\<작업 폴더 해시>` 또는 `$XDG_STATE_HOME/peekit/<해시>`, 기본 `~/.local/state/peekit/<해시>`)에 두고, 작업 폴더의 파일을 상태로 읽지 않아야 한다.
- **FR-008**: 작업 폴더마다 명시적으로 켜야(동의 파일) 동작하고, 끄기는 DB 없이도 되어야 한다.
- **FR-009**: 작업 상태 DB는 스키마 버전(현재 5)을 갖고, 낮은 버전은 올리되 예전 대기 계획은 다시 등록할 때까지 BLOCK해야 한다.
- **FR-010**: `include_pending` 없이 부른 상태(`peekit_status`)는 UI 계약 1번의 모양(`contract`, `mode`, `verdict`, `history`, `actions` 등, 004)을 따라야 한다.
- **FR-011**: 계획은 `finish_write(complete=True)`, 쓰기 버전이 확인된 작업 완료, 작업 삭제 가운데 하나로만 닫는다.
- **FR-012**: 사용자의 요청은 세션마다 최근 8개를 모아 전처리에 넘긴다.

### Key Entities

- **Workspace**: 작업 폴더 하나의 상태. 테이블 `plans`(대상별 대기 계획, revision, 기준선, 등록), `reads`(세션별 읽은 버전), `claims`(수정 예약), `tasks`(일반 작업과 계획 연결), `writes`(쓴 버전), `gaps`(다시 등록해야 하는 대상), `settings`(요청 기록, 마지막 검사).
- **Plan**: 대상 파일, revision, 제목, 대상 기준선 버전, 엔진 등록(001), 대기 여부.
- **DraftWorkspace**: 공고별 초안. revision, 공고와 자료의 스냅숏, 답, 등록.
- **ProjectState**: 작업 폴더 경로 해시로 정한 사용자 상태 폴더와 동의 파일.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 계획이 기대는 값이 바뀌어 엔진 판정이 KEEP이 아니게 된 수정은 예약 없이 거부된다. 바뀐 소스에서 계획과 상관없는 필드만 달라졌고 대상 파일이 기준선 그대로면(FR-004) KEEP으로 통과한다.
- **SC-002**: 사용하기가 켜진 동안, 전처리가 실패한 계획의 대상은 다시 저장하거나 계획이 닫히기(FR-011) 전까지 한 번도 수정되지 않는다.
- **SC-003**: 작업 폴더를 복사하거나 받아도 사용하기는 꺼진 상태로 시작한다.
- **SC-004**: `tests/test_workspace.py`, `tests/test_drafts.py`, `tests/test_external_runtime.py`가 모두 통과한다.

## Assumptions

- 내부 LLM 키는 `ANTHROPIC_API_KEY` 환경변수로 받는다.
- 세션 ID와 읽기 기록은 호스트 어댑터(현재 Claude Code 훅, 004)가 넘긴다.

## 보고서 이후 바뀐 점

보고서는 작성 시점의 기록이고, 구현은 그 뒤에도 바뀐다. 아래는 보고서 이후 바뀐 점이다. 코드를 보고서에 맞출 대상이 아니라, 다음 보고서에 반영할 내용이다.

- **검증 서버의 위치**: 3차 보고서(2026-11-14)의 구조는 에이전트의 모든 검색, 읽기, 실행이 검증 서버를 지나가고, 호출과 결과와 토큰을 기록한다. 지금 서버는 에이전트의 읽기와 실행을 중계하지 않는다. 에이전트는 자기 도구로 파일을 읽고 고치며, 서버는 계획 저장(`peekit_save_plan`), 외부 소스 읽기(`peekit_read_source`), 훅(004)으로 들어온 파일 수정 직전과 직후에만 관여한다. 에이전트의 호출 수와 전송량도 재지 않는다(내부 LLM 사용량만 돌려준다). 검사 대상인 실행도 외부 서비스의 행동이 아니라 작업 폴더 파일의 수정이다(constitution V).

## 알려진 불일치

- **에이전트 비종속(constitution II)의 빈틈**: 수정 직전 검사(`begin_write`/`finish_write`), 세션 읽기 기록, 사용자 요청 채우기는 지금 Claude Code 훅(004)으로만 불린다. Codex, Antigravity 같은 다른 에이전트는 `peekit_save_plan`, `peekit_status`, `peekit_action`을 쓸 수 있지만, 세션이 없어(`session` 빈 값) 읽기 확인을 건너뛰고, 수정 직전 자동 차단도 없다. 이런 에이전트가 수정 직전에 부를 수 있는 MCP 도구가 아직 없다.
- **작업 폴더 결정**: `CLAUDE_PROJECT_DIR`은 Claude Code 전용 환경변수다. 다른 에이전트는 `PEEKIT_WORKSPACE`나 현재 폴더에 기댄다.
- **전처리 예외로 계획이 저장되지 않음 (FR-002 위반)**: 001의 "전처리의 잡히지 않는 예외"가 나면 `save_plan`이 `checkpoint()` 전에 오류로 끝나 BLOCK 계획이 남지 않는다. 그 대상에 이미 대기 계획이 없으면 수정은 일반 수정 경로로 간다.
- **서버 안내 글**: 서버 `instructions`와 도구 설명이 "Draft tools are for internship applications"처럼 데모 도메인을 섞어 말한다.
- **판정 기록**: `peekit_status`의 `history`는 서버 프로세스 메모리에만 있고 초안 도구에서만 쌓인다. 파일 계획의 검사와 훅 차단은 `last_check` 하나로만 보인다.
- **fail-safe 2, 3번 미구현**: 001과 같다. 같은 대상의 연속 REPLAN이나 거부 횟수를 세지 않는다.
