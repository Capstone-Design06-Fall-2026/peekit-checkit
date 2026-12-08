# Feature Specification: MCP 서버와 작업 상태

**Feature Branch**: `002-mcp-server`

**Created**: 2026-12-06

**Status**: Baseline (2026-12-06 구현 기준)

**Input**: 현재 구현 기준 spec. 대상 코드는 `peekit_checkit/runtime/`(`server.py`, `workspace.py`, `drafts.py`, `state.py`)

## 개요

MCP 서버는 PeekIt CheckIt의 본체다. 에이전트와 외부 서비스 사이에 있는 검증-필터링 계층으로, 에이전트가 파일을
고치기 전에 계획을 받아 판정 엔진(001)에 등록하고, 실행 직전에 그 계획이 기대는 소스를 다시 확인한다.

- 실행: `uvx --from git+https://github.com/Capstone-Design06-Fall-2026/peekit-checkit peekit-checkit` (stdio).
  진입점은 `peekit_checkit.runtime.server:main`이다.
- 작업 폴더: 환경변수 `PEEKIT_WORKSPACE`, 없으면 `CLAUDE_PROJECT_DIR`, 없으면 현재 폴더.
- 흐름: 계획 등록(`peekit_save_plan`) → 의존관계 레지스트리(작업 상태) → 행동 직전 Peek/Check/판정 → 검증 기록.
- 되돌릴 수 없는 행동(Bash 명령, 외부 MCP 도구 호출)에는 도구 계약을 저장(`peekit_save_contract`)하고, 실행 직전에
  그 계약을 검사한다(US7, constitution V).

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
3. **Given** KEEP, **When** `begin_write()`, **Then** 대상에 120초짜리 수정 예약(claim)을 잡는다. 다른 세션이 같은 파일을 예약 중이면 `WriteDeniedError`("다른 세션이 이 파일을 수정 중입니다.", `ValueError` 하위 클래스)다(011).
4. **Given** 계획 없는 일반 수정, **When** 이 세션이 읽은 뒤 파일이 바뀌었으면, **Then** `WriteDeniedError`("수정하기 전에 현재 파일을 다시 읽어 주세요: <대상>", `ValueError` 하위 클래스)다(011). 수정 요청 ID가 비어 있어도 `WriteDeniedError`다.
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

1. **Given** 대기 계획들, **When** `peekit_status(include_pending=true, offset)`, **Then** 8개씩 대상, 제목, revision, 판정, 바뀐 위치를 데이터로 돌려준다. 대기 항목이 없을 때 반환하는 `previous_reads`는 보관 기한이 지난 세션과 현재 세션의 읽기를 제외한다(011).
2. **Given** 대기 계획, **When** `peekit_action("check")`, **Then** 가장 센 판정을 이 세션의 표시 판정으로 두고 상태에 보인다(009).
3. **Given** 일반 작업(TaskCreate)과 연결된 계획, **When** 작업이 completed이고 그 revision의 기록된 쓰기 버전과 지금 파일이 같으면, **Then** 계획을 닫는다. 작업 상태만으로는 닫지 않는다.
4. **Given** 근거가 아직 연결되지 않은 작업, **When** 이어 받으면, **Then** "근거가 아직 연결되지 않았습니다" BLOCK으로 보인다.
5. **Given** 예전 형식(스키마 5 이전)의 대기 계획, **When** 열면, **Then** "peekit_save_plan으로 다시 등록해 주세요" BLOCK이다.

---

### User Story 5 - 사용하기를 켜고 끈다 (Priority: P2)

Claude Code 세션마다 사용자가 명시적으로 켜야 동작한다(009). 꺼져 있으면 `peekit_status()`(대기 목록 없이)와 `peekit_set_mode`만 동작하고, 나머지 도구는 오류를 내며 훅은 아무것도 하지 않는다. 새 세션은 꺼진 채 시작하고, `/clear` 뒤나 세션 도중 서버가 다시 떠도 그대로다(세션 ID마다 남긴 표시로 이어 감, FR-008). 같은 작업 폴더의 다른 세션에는 영향이 없다.

**Why this priority**: 받은 프로젝트를 여는 것만으로 PeekIt이 개입하면 안 된다.

**Independent Test**: `tests/test_workspace.py::WorkspaceTests::test_project_copy_starts_off_and_old_records_stay_in_place`, `test_opt_out_does_not_need_a_readable_database`, `test_mode_and_shown_verdict_belong_to_one_session`

**Acceptance Scenarios**:

1. **Given** 새 세션(처음 여는 작업 폴더나 그 복사본도), **When** `peekit_status()`를 부르면, **Then** `mode: "off"` 상태를 돌려준다. `peekit_status(include_pending=true)`나 다른 8개 도구를 부르면 "사용하기를 먼저 켜 주세요" 오류다.
2. **Given** `peekit_set_mode(true)`, **When** 켜면, **Then** 이 세션만 켜진다. DB의 수정 예약, 안내 기록은 지우지 않고, 다음 메시지 때 안내 글을 다시 준다. 예전 버전이 남긴 작업 폴더의 동의 파일(`enabled`)은 켜짐으로 보지 않는다.
4. **Given** 두 세션이 같은 작업 폴더를 씀, **When** 한쪽이 켜고 끄거나 판정을 보이면, **Then** 다른 쪽의 사용하기와 표시 판정은 그대로다.
3. **Given** 상태 DB를 읽을 수 없음, **When** `peekit_set_mode(false)`, **Then** 그래도 끌 수 있다.
5. **Given** 켜진 세션, **When** 같은 세션 ID로 서버가 다시 뜨면(세션 도중 다시 연결, `/clear` 뒤, 하루 안의 `claude --resume`), **Then** 켜진 상태로 시작한다. 끈 세션이면 꺼진 상태로 시작한다.
6. **Given** 꺼진 세션 A, **When** 같은 서버가 켜진 세션 B의 ID를 받아 켜지면, **Then** A에는 표시를 남기지 않는다.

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

### User Story 7 - 되돌릴 수 없는 행동에 도구 계약을 저장하고 실행 직전에 확인한다 (Priority: P2)

에이전트가 `git push`, `gh pr create` 같은 Bash 명령이나 외부 MCP 도구를 실행하기 전에, 그 행동이 안전하려면 실행
시점에도 성립해야 하는 조건(도구 계약, 001)을 `peekit_save_contract`로 저장한다. 서버는 저장할 때 각 계약의 기준선을
기록하고, 실행 직전에 그 행동에 해당하는 계약만 검사해 위반하면 BLOCK한다. 수정 대상(target)이 아니므로 작업 폴더
파일만 받는다는 제약(FR-003)과 상관없이 행동 이름을 대상으로 받는다.

**Why this priority**: 되돌릴 수 없는 행동은 낡은 판단으로 실행하는 비용이 가장 크다(constitution III, V).

**Independent Test**: `tests/test_contracts.py::RuntimeContractTests`

**Acceptance Scenarios**:

1. **Given** 행동 대상(예: `git push`)과 계약 목록(`equals`, `unchanged`, `absent`), **When** `peekit_save_contract`, **Then** 각 계약의 소스를 읽어 기준선을 저장하고 `target`, `revision`, `captured`(계약 수), `held`(저장 시점에 모두 성립했는지)를 돌려준다.
2. **Given** 같은 대상에 대기 중인 계약, **When** 다른 revision으로 저장하면, **Then** "계약 버전이 달라졌습니다" 오류다. 내용이 같으면 revision을 올리지 않는다.
3. **Given** 대기 중인 계약이 있고 Bash나 외부 MCP 도구의 호출, **When** 실행 직전 검사(`check_contracts`), **Then** 내부 LLM이 그 호출이 해당하는 계약 대상을 고르고, 고른 대상의 계약만 검사한다. 하나라도 위반하면 그 대상의 BLOCK 판정을 돌려준다.
4. **Given** 대기 중인 계약이 없음, **When** 실행 직전 검사, **Then** 내부 LLM을 부르지 않고 통과한다.
5. **Given** 내부 LLM 호출이 실패(`LLMError`)하거나 답의 형식이 틀림, **When** 실행 직전 검사, **Then** 대기 중인 계약을 모두 검사한다. 모두 성립하면 통과하고 하나라도 위반하면 BLOCK이다(constitution III).
6. **Given** `task_id`와 함께 저장한 계약, **When** 그 작업이 completed나 deleted가 되면, **Then** 계약은 대기에서 빠진다.
7. **Given** 대기 중인 계약, **When** `peekit_status(include_pending=true)`나 다음 세션의 이어 받기(US4), **Then** 파일 계획과 함께 계약 검사 결과(`kind: "contract"`)가 나온다.

**비용(constitution IV)**: 대기 중인 계약이 있는 동안에는 Bash 호출과 외부 MCP 호출마다 내부 LLM을 한 번 부른다.
명령 문자열을 규칙으로 해석하면 플래그, 래퍼, 셸 연결(`&&`, `|`)마다 규칙이 늘고 놓치는 경우가 생긴다. 계약이
없으면 부르지 않으므로 평소 호출에는 비용이 없다.

---

### Edge Cases

- 같은 내용으로 다시 저장: 초안은 입력 해시가 같으면 전처리 없이 같은 revision을 돌려준다. 파일 계획은 전처리를 다시 돌린 뒤 등록 전체가 같을 때만 revision을 올리지 않는데, 실제 LLM의 등록에는 호출 사용량(소요 시간 포함)이 들어가 사실상 매번 revision이 오른다.
- 다른 수정이 진행 중(유효한 claim): 계획 저장도 거부한다.
- 상태 폴더가 작업 폴더 안에 있거나 심볼릭 링크임: 거부한다. 상태 DB에 trigger나 view가 있으면 거부한다.
- 상태 DB가 더 새 스키마: `SchemaVersionError`(`ValueError` 하위 클래스)로 "작업 기록이 더 새 버전의 피킷에서 저장됐습니다. 이 Claude Code 세션을 재시작해 주세요." 오류를 낸다(010).
- 도구 안에서 난 `ValueError`, `OSError`, `sqlite3.OperationalError`, `LLMError`는 MCP `ToolError`로 돌려준다.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: 서버는 stdio MCP 서버 `peekit`으로 떠야 하고, 모델에게 보이는 도구는 `peekit_save_plan`, `peekit_read_source`, `peekit_status`, `peekit_set_mode`, `peekit_action`, `peekit_list_drafts`, `peekit_open_draft`, `peekit_check`, `peekit_save_draft`, `peekit_save_contract`다.
- **FR-002**: `peekit_save_plan`은 근거를 읽어 전처리하고, 실패해도 계획을 저장해 그 대상의 수정을 BLOCK해야 한다.
- **FR-003**: 수정 대상은 작업 폴더 안의 파일만 받고, 외부 주소는 거부해야 한다.
- **FR-004**: 수정 직전 검사는 대상 파일의 기준선과 엔진 판정을 함께 보고, 가장 센 판정을 내야 한다.
- **FR-005**: 수정 예약은 대상마다 하나다. 120초가 지난 예약은 다른 `begin_write()`가 지우고 새로 잡을 수 있고, 계획 저장은 그 예약을 무시한다(지우지는 않음). 같은 세션과 호출 ID의 재시도는 허용한다. `finish_write()`는 만료 시각을 보지 않으므로, 회수되지 않은 예약이면 120초가 지나도 완료를 받아들인다.
- **FR-006**: 호스트 세션이 있으면 근거는 그 세션이 완전히 읽은 버전이어야 한다. 같은 revision의 대기 계획에 기록된 근거 버전과 지금 버전이 같으면 예외다. 대상은 이미 있는 파일이고 같은 revision의 대기 계획 기준선과 다를 때만 그 세션이 읽은 버전이어야 한다.
- **FR-007**: 상태는 사용자 상태 폴더(`%LOCALAPPDATA%\peekit\<작업 폴더 해시>` 또는 `$XDG_STATE_HOME/peekit/<해시>`, 기본 `~/.local/state/peekit/<해시>`)에 두고, 작업 폴더의 파일을 상태로 읽지 않아야 한다.
- **FR-008**: Claude Code 세션마다 명시적으로 켜야 동작한다. 켜진 동안 서버는 받은 세션 ID와 켤 때의 세션 ID에 사용자 상태 폴더의 `sessions/<세션 ID>` 표시를 남기고(꺼진 동안 지나간 ID에는 남기지 않음), 같은 세션 ID로 다시 뜬 서버는 하루 안의 표시를 보고 켜진 상태로 시작한다. 끄면 그 서버가 남긴 표시를 모두 지운다. 끄기는 DB 없이도 되어야 한다(009 state-machine.md 2).
- **FR-009**: 작업 상태 DB는 스키마 버전(현재 6)을 갖고, 낮은 버전은 올리되 예전 대기 계획은 다시 등록할 때까지 BLOCK해야 한다. 새 테이블이나 기본값이 있는 열 추가 같은 하위 호환 변경은 스키마 버전을 올리지 않고, 이전 버전과 호환되지 않는 구조 변경일 때만 올린다. 현재 서버보다 높은 스키마를 만나면 `SchemaVersionError`로 세션 재시작을 안내한다(010).
- **FR-010**: `include_pending` 없이 부른 상태(`peekit_status`)는 UI 계약 1번의 모양(`contract`, `mode`, `verdict`, `history`, `actions` 등, 004)을 따라야 하고, 사용하기가 세션 단위임을 `modeScope: "session"`으로 알린다(009). 부를 때마다 지금 세션 ID의 통로 파일이 없으면 다시 쓴다.
- **FR-011**: 계획은 `finish_write(complete=True)`, 쓰기 버전이 확인된 작업 완료, 작업 삭제 가운데 하나로만 닫는다.
- **FR-012**: 사용자의 요청은 세션마다 최근 8개를 모아 전처리에 넘긴다.
- **FR-017**: 세션별 읽기 기록(`reads`)과 사용자 요청 기록(`settings`의 `request:<세션>`)은 서브에이전트를 포함해 마지막 활동 시각(`session_activity`)을 기록하고, 24시간(`SESSION_TTL`) 동안 활동이 없으면 자동으로 정리해야 한다(서버 시작 시와 세션 기록 시 1시간 간격). 정리는 대기 계획, 도구 계약, 근거 미연결 작업, 재등록 필요 대상, 초안을 삭제하지 않으며, 상태 DB가 없는 작업 폴더에 빈 DB를 새로 생성하지 않아야 한다. 기존 스키마 6 DB의 `prompt:*` 잔재는 즉시 삭제하고 미추적 기존 세션 기록에는 정리 시점 기준의 보관 기한을 부여한다(011).
- **FR-013**: `peekit_save_contract`는 행동 대상마다 계약 목록과 기준선을 저장하고, 대기 중인 계약은 대상마다 하나다.
- **FR-014**: Bash나 외부 MCP 도구의 실행 직전 검사는 그 호출에 해당하는 대기 계약만 검사하고, 해당 여부를 정하지 못하면 모든 대기 계약을 검사해야 한다. 위반이 있으면 BLOCK이다.
- **FR-015**: 화면에 보일 판정(`peekit_status`의 `verdict`)은 이 세션의 훅 거부, 메시지 때의 재판정, `peekit_action("check")`에서 나온 것만이다. 그 대상의 수정이 성공하거나, 메시지 때 대기 항목이 없거나, `check`에 대기 항목도 열린 초안도 없거나, 훅의 세션 ID가 바뀌면(`/clear`, `/resume`) 지운다. 지울 때는 초안 판정도 함께 지운다. 저장하지 않으므로 세션을 넘어 남지 않는다(009).
- **FR-016**: 서버 정보의 버전은 설치된 패키지 버전이어야 한다(009).

### Key Entities

- **Workspace**: 작업 폴더 하나의 상태. 테이블 `plans`(대상별 대기 계획, revision, 기준선, 등록), `reads`(세션별 읽은 버전), `claims`(수정 예약), `tasks`(일반 작업과 계획 연결), `writes`(쓴 버전), `contracts`(행동 대상별 도구 계약과 기준선, revision, 대기 여부), `gaps`(다시 등록해야 하는 대상), `settings`(요청 기록), `session_activity`(세션별 마지막 활동 시각, 011). 세션 값: 사용하기 `on`(세션 표시 파일로 이어짐), 받은 세션 ID, 표시 판정 `shown`, 세션별 마지막 안내 글(셋은 저장하지 않음).
- **Plan**: 대상 파일, revision, 제목, 대상 기준선 버전, 엔진 등록(001), 대기 여부.
- **Contract 기록**: 행동 대상(명령이나 도구 이름), revision, 제목, 계약 목록(001의 ToolContract), 저장 시점 기준선, 대기 여부.
- **DraftWorkspace**: 공고별 초안. revision, 공고와 자료의 스냅숏, 답, 등록.
- **ProjectState**: 작업 폴더 경로 해시로 정한 사용자 상태 폴더.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 계획이 기대는 값이 바뀌어 엔진 판정이 KEEP이 아니게 된 수정은 예약 없이 거부된다. 바뀐 소스에서 계획과 상관없는 필드만 달라졌고 대상 파일이 기준선 그대로면(FR-004) KEEP으로 통과한다.
- **SC-002**: 사용하기가 켜진 동안, 전처리가 실패한 계획의 대상은 다시 저장하거나 계획이 닫히기(FR-011) 전까지 한 번도 수정되지 않는다.
- **SC-003**: 새 세션은 작업 폴더를 복사하거나 받았어도, 다른 세션이 켜 두었어도 사용하기가 꺼진 상태로 시작한다.
- **SC-004**: `tests/test_workspace.py`, `tests/test_drafts.py`, `tests/test_external_runtime.py`, `tests/test_contracts.py`가 모두 통과한다.

## Assumptions

- 내부 LLM의 제공자, 모델, 키는 007이 정한다. 기본 제공자는 없어서, 사용자가 고르기 전에는 내부 모델 호출이 실패하고 계획은 BLOCK된다. 계획 전처리, 도구 계약 대상 판정, 초안 전처리가 모두 같은 설정을 따른다.
- 세션 ID와 읽기 기록은 호스트 어댑터(현재 Claude Code 훅, 004)가 넘긴다.

## 알려진 불일치

- **에이전트 비종속(constitution II)의 빈틈**: 수정 직전 검사(`begin_write`/`finish_write`), 세션 읽기 기록, 사용자 요청 채우기는 지금 Claude Code 훅(004)으로만 불린다. Codex, Antigravity 같은 다른 에이전트는 `peekit_save_plan`, `peekit_status`, `peekit_action`을 쓸 수 있지만, 세션이 없어(`session` 빈 값) 읽기 확인을 건너뛰고, 수정 직전 자동 차단도 없다. 이런 에이전트가 수정 직전에 부를 수 있는 MCP 도구가 아직 없다.
- **계약 실행 직전 검사도 훅에만 있음**: US7의 실행 직전 검사는 Claude Code 훅(004)으로만 불린다. 다른 에이전트는 계약을 저장하고 `peekit_status(include_pending=true)`로 결과를 볼 수는 있지만, 실행 직전 자동 차단은 없다(constitution II).
- **task 없이 저장한 계약**: `task_id` 없이 저장한 계약은 같은 대상으로 다시 저장해 바꿀 수는 있지만 대기에서 뺄 방법이 없어, 계속 실행 직전 검사 대상으로 남는다.
- **작업 폴더 결정**: `CLAUDE_PROJECT_DIR`은 Claude Code 전용 환경변수다. 다른 에이전트는 `PEEKIT_WORKSPACE`나 현재 폴더에 기댄다.
- **전처리 예외로 계획이 저장되지 않음 (FR-002 위반)**: 001의 "전처리의 잡히지 않는 예외"가 나면 `save_plan`이 `checkpoint()` 전에 오류로 끝나 BLOCK 계획이 남지 않는다. 그 대상에 이미 대기 계획이 없으면 수정은 일반 수정 경로로 간다.
- **서버 안내 글**: 서버 `instructions`와 도구 설명이 "Draft tools are for internship applications"처럼 데모 도메인을 섞어 말한다.
- **판정 기록**: `peekit_status`의 `history`는 서버 프로세스 메모리에만 있고 초안 도구에서만 쌓인다. 파일 계획의 검사와 훅 차단은 세션의 표시 판정 하나로만 보인다.
- **fail-safe 2, 3번 미구현**: 001과 같다. 같은 대상의 연속 REPLAN이나 거부 횟수를 세지 않는다.
