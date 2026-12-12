# Feature Specification: MCP 서버와 작업 상태

**Feature Branch**: `002-mcp-server`

**Created**: 2026-12-06

**Status**: Baseline (0.7.0 구현 기준)

**Input**: 현재 구현 및 의도 정렬 기준 spec(2026-12-09 점검 반영). 대상 코드는 `peekit_checkit/runtime/`(`server.py`, `workspace.py`, `state.py`)

## 개요

MCP 서버는 순수 판정 코어(001)를 외부 에이전트와 작업 상태 저장소에 연결하는 어댑터 레이어다(constitution I). 에이전트가 파일을 고치기 전에 계획을 받아 판정 엔진(001)에 등록하고, 실행 직전에 그 계획이 기대는 소스를 다시 확인한다.

- 실행: `uvx --from git+https://github.com/Capstone-Design06-Fall-2026/peekit-checkit peekit-checkit` (stdio).
  진입점은 `peekit_checkit.runtime.server:main`이다.
- 작업 폴더: 환경변수 `PEEKIT_WORKSPACE`, 없으면 `CLAUDE_PROJECT_DIR`, 없으면 현재 폴더.
- 흐름: 계획 등록(`peekit_save_plan`) → 의존관계 레지스트리(작업 상태) → 행동 직전 Peek/Check/판정 → 검증 기록.
- 되돌릴 수 없는 행동(셸 명령, 외부 MCP 도구 호출)에는 도구 계약을 저장(`peekit_save_contract`)하고, 실행 직전에
  그 계약을 검사한다(US7, constitution V).

Claude Code 훅으로 이 서버를 부르는 어댑터(`runtime/host.py`, `peekit_hook`)는 004에, 외부 소스는 003에 적는다.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - 파일을 고치기 전에 계획을 저장한다 (Priority: P1)

에이전트는 작업 폴더의 파일을 고치기 전에 수정 대상, 짧은 제목, 읽은 소스, 쓸 값, 사용자의 요청을
`peekit_save_plan`으로 보낸다. 서버는 소스를 읽어 전처리(001)하고, 그 결과를 대상 파일의 대기 계획으로 저장한 뒤
revision을 돌려준다.

**Why this priority**: 계획이 등록되어야 그 뒤의 모든 검사가 가능하다.

**Independent Test**: `tests/test_workspace.py::WorkspaceTests::test_keeps_unrelated_field_and_refreshes_only_bound_field`, `test_preprocessing_failure_is_stored_and_blocks`, `test_saving_again_in_a_later_session_keeps_the_request_the_rules_came_from`

**Acceptance Scenarios**:

1. **Given** 사용하기가 켜짐, **When** target, action, sources, values, request로 저장하면, **Then** `{target, revision, registered, errors, warnings}`를 돌려주고 revision이 1 오른다.
2. **Given** 전처리가 실패함(내부 LLM의 답이 형식에 안 맞거나 호출이 실패한 경우 포함), **When** 저장하면, **Then** 계획은 저장되고 `registered: false`이며, 다시 저장하거나 계획이 닫힐 때까지(FR-011, 연결된 작업 삭제 포함) 그 대상의 수정은 BLOCK이다. 이 BLOCK은 세상이 바뀐 것이 아니라 피킷이 규칙을 만들지 못한 것이라, 바뀐 것의 종류는 `gap`이고 할 일은 사용자에게 묻기가 아니라 다시 저장이다.
3. **Given** 대기 계획이 있음, **When** 다른 revision으로 저장하면, **Then** "작업 버전이 달라졌습니다" 오류다. 단 제목, 기준선, 등록이 모두 같은 저장(Edge Cases)이면 revision 검사 없이 기존 revision을 돌려준다.
4. **Given** request가 비었거나 target이 sources에 들어 있음, **When** 저장하면, **Then** 오류다. sources가 빈 저장은 FR-002를 따른다.
5. **Given** target이 외부 주소(`https://` 등), **When** 저장하면, **Then** 거부한다(constitution V).
6. **Given** 대기 계획이 있음, **When** 다른 세션이 그 revision으로 다시 저장하면(다음 날 "저장해 둔 계획대로 실행해 줘" 뒤의 REFRESH 등), **Then** 그 계획을 저장할 때의 요청을 앞에, 이번 세션의 요청을 뒤에 이어 전처리한다. 같은 세션의 요청에 이미 들어 있으면 되풀이하지 않는다.

---

### User Story 2 - 수정 직전에 계획을 다시 확인한다 (Priority: P1)

수정 직전에 서버는 대상 파일이 계획 때와 같은지 보고, 계획의 의존관계를 엔진으로 검사한다. KEEP이 아니면 수정을
막고 판정을 기록한다.

**Why this priority**: 낡은 판단으로 실행하는 것을 막는 순간이다.

**Independent Test**: `tests/test_workspace.py::WorkspaceTests::test_retry_concurrent_edit_and_last_moment_changes`, `test_unobserved_partial_changed_or_retargeted_files`, `test_same_session_takes_over_a_claim_left_by_a_denied_edit`

**Acceptance Scenarios**:

1. **Given** 대기 계획, **When** `Workspace.begin_write()`에서 대상 파일이 계획 때와 다르면, **Then** BLOCK("수정할 파일이 바뀌었습니다")을 돌려준다.
2. **Given** 대기 계획, **When** 엔진 판정이 KEEP이 아니면, **Then** 그 판정과 바뀐 곳(`changes`)을 돌려주고 수정을 예약하지 않는다.
3. **Given** KEEP, **When** `begin_write()`, **Then** 대상에 120초짜리 수정 예약(claim)을 잡는다. 다른 세션이 같은 파일을 예약 중이면 `WriteDeniedError`("다른 세션이 이 파일을 수정 중입니다.", `ValueError` 하위 클래스)다. 같은 세션이 남긴 예약은 넘겨받는다(FR-005).
4. **Given** 계획 없는 일반 수정, **When** 이 세션이 읽은 뒤 파일이 바뀌었으면, **Then** `WriteDeniedError`("수정하기 전에 현재 파일을 다시 읽어 주세요: <대상>", `ValueError` 하위 클래스)다. 수정 요청 ID가 비어 있어도 `WriteDeniedError`다.
4-1. **Given** 계획 없는 일반 수정, **When** 이 세션이 대상 말고 다른 근거를 끝까지 읽었고 이 세션이 그 파일로 아직 묻지 않았으면, **Then** 한 번 기록하고 `PlanFirst`(`WriteDeniedError` 하위 클래스, "계획을 먼저 저장해 주세요: <대상>")다. 같은 세션의 같은 파일은 다시 묻지 않아 계획 없이 고칠 수 있다. 이 세션이 그 파일의 계획을 저장한 적이 있으면 묻지 않는다. 기록은 세션 읽기처럼 하루 뒤 지운다(FR-017).
5. **Given** 예약한 수정이 성공함, **When** `finish_write()`, **Then** 호출자가 완료를 알리면(`complete=True`) 계획을 닫는다. 호스트 훅(004)처럼 완료를 알리지 않으면, 쓴 내용이 지금 파일과 같을 때 그 버전을 쓰기 기록과 계획 기준선으로 남긴다. 그 뒤 연결된 작업(`task_id`)이 없는 계획은 바로 닫고, 연결된 작업이 있는 계획은 작업이 completed가 될 때 닫는다(US4). 한 작업이 같은 파일을 여러 번 나눠 고칠 수 있게 하기 위해서다(FR-011).
6. **Given** 수정 성공이나 실패, **When** 어느 경로든, **Then** 수정 성공 시 이 세션의 대상 읽기 기록을 지우고, 성공이든 실패든 예약은 지운다.
7. **Given** 같은 세션의 수정이 PreToolUse 뒤 권한 거절로 끝나 예약이 남음(PostToolUse도 PostToolUseFailure도 오지 않음, 2.1.340 실측), **When** 그 세션이 같은 파일을 다시 수정하거나 계획을 저장하거나 작업을 닫으면, **Then** 남은 예약을 넘겨받거나 무시하고 진행한다. 다른 세션에는 그 예약이 120초가 지날 때까지 충돌이다.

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
`peekit_action("check")`로 대기 중인 수정과 그 판정을 다시 본다. 필요 없어진 항목은 사용자가 패널의 "이 행동 지우기"로 지운다(FR-018).

**Why this priority**: 계획과 실행 사이에 세션이 바뀌는 것이 이 문제의 전형적인 상황이다.

**Independent Test**: `tests/test_workspace.py::WorkspaceTests::test_project_copy_starts_off_and_old_records_stay_in_place`, `test_plain_tasks_and_host_edits_without_field_metadata`, `test_native_completion_needs_matching_write_and_task`, `test_user_drops_only_the_saved_action_the_panel_shows`

**Acceptance Scenarios**:

1. **Given** 대기 계획들, **When** `peekit_status(include_pending=true, offset)`, **Then** 8개씩 대상, 제목, revision, 판정, 할 일(`todo`), 바뀐 것(판정, 위치, 이유, 새 값), REFRESH의 새 인자(`new_args`)를 데이터로 돌려준다. 할 일은 판정 코드와 항목 종류로만 고른다: REFRESH는 새 값으로 계획을 다시 저장, REPLAN은 바뀐 근거를 다시 읽고 깨진 부분만 다시 정함, BLOCK은 멈추고 사용자에게 물음. 다만 BLOCK의 까닭이 수정할 파일이 바뀐 것뿐이면 그 파일을 다시 읽고 계획을 다시 저장하고, 예전 형식이라 다시 등록할 계획이거나 전처리가 실패한 계획이면 다시 저장한다. 대기 항목이 없을 때 반환하는 `previous_reads`는 보관 기한이 지난 세션과 현재 세션의 읽기를 제외한다.
2. **Given** 대기 계획, **When** `peekit_action("check")`, **Then** 가장 센 판정을 이 세션의 표시 판정으로 두고 상태에 보인다(FR-015).
3. **Given** 일반 작업(TaskCreate)과 연결된 계획, **When** 작업이 completed이고 그 revision의 기록된 쓰기 버전과 지금 파일이 같으면, **Then** 계획을 닫는다. 작업 상태만으로는 닫지 않는다.
4. **Given** 근거가 아직 연결되지 않은 작업, **When** 이어 받으면, **Then** "근거가 아직 연결되지 않았습니다" BLOCK으로 보인다. 그 작업을 만든 세션의 마지막 활동 뒤 24시간(FR-017)이 지나면 세션 정리와 함께 지운다.
5. **Given** 예전 형식(스키마 5 이전)의 대기 계획, **When** 열면, **Then** "peekit_save_plan으로 다시 등록해 주세요" BLOCK이다.
6. **Given** 화면에 보인 대기 항목(파일 계획, 재등록 필요 대상, 도구 계약, 근거 미연결 작업), **When** 사용자가 패널의 "이 행동 지우기"를 누르면, **Then** 그 항목만 대기에서 빼고 표시 판정을 비운다. 누르는 사이 표시 판정이 바뀌었거나, 보인 뒤 revision이 바뀌었거나, 이미 끝난 항목이면 아무것도 지우지 않고 다시 확인하라고 알린다(FR-018).

---

### User Story 5 - 사용하기를 켜고 끈다 (Priority: P2)

Claude Code 세션마다 사용자가 명시적으로 켜야 동작한다([세션 사용하기 계약](contracts/session-mode.md)). 켜고 끄는 것은 사용자 조작(`/peekit`, 패널, 바탕화면 피킷)뿐이다. 피킷 UI와 모델은 같은 `peekit_set_mode`를 부르고, 훅이 호출 ID로 모델의 호출만 실행 전에 거부한다(004 US1 9번). 꺼져 있으면 `peekit_status()`(대기 목록 없이)와 `peekit_set_mode`만 동작하고, 나머지 도구는 오류를 내며 훅은 아무것도 하지 않는다. 새 세션은 꺼진 채 시작하고, `/clear` 뒤나 세션 도중 서버가 다시 떠도 그대로다(세션 ID마다 남긴 표시로 이어 감, FR-008). 같은 작업 폴더의 다른 세션에는 영향이 없다.

**Why this priority**: 받은 프로젝트를 여는 것만으로 PeekIt이 개입하면 안 된다.

**Independent Test**: `tests/test_workspace.py::WorkspaceTests::test_project_copy_starts_off_and_old_records_stay_in_place`, `test_opt_out_does_not_need_a_readable_database`, `test_mode_and_shown_verdict_belong_to_one_session`, `test_model_cannot_switch_peekit_or_call_the_hook_tool`

**Acceptance Scenarios**:

1. **Given** 새 세션(처음 여는 작업 폴더나 그 복사본도), **When** `peekit_status()`를 부르면, **Then** `mode: "off"` 상태를 돌려준다. `peekit_status(include_pending=true)`나 다른 4개 도구(`peekit_read_source`, `peekit_save_plan`, `peekit_save_contract`, `peekit_action`)를 부르면 "사용하기를 먼저 켜 주세요" 오류다.
2. **Given** `peekit_set_mode(true)`, **When** 켜면, **Then** 이 세션만 켜진다. DB의 수정 예약, 안내 기록은 지우지 않고, 다음 메시지 때 안내 글을 다시 준다. 예전 버전이 남긴 작업 폴더의 동의 파일(`enabled`)은 켜짐으로 보지 않는다.
4. **Given** 두 세션이 같은 작업 폴더를 씀, **When** 한쪽이 켜고 끄거나 판정을 보이면, **Then** 다른 쪽의 사용하기와 표시 판정은 그대로다.
3. **Given** 상태 DB를 읽을 수 없음, **When** `peekit_set_mode(false)`, **Then** 그래도 끌 수 있다.
5. **Given** 켜진 세션, **When** 같은 세션 ID로 서버가 다시 뜨면(세션 도중 다시 연결, `/clear` 뒤, 하루 안의 `claude --resume`), **Then** 켜진 상태로 시작한다. 끈 세션이면 꺼진 상태로 시작한다.
6. **Given** 꺼진 세션 A, **When** 같은 서버가 켜진 세션 B의 ID를 받아 켜지면, **Then** A에는 표시를 남기지 않는다.
7. **Given** 켜지거나 꺼진 세션, **When** 모델이 `peekit_set_mode`, `peekit_action`, `peekit_hook`을 부르면, **Then** PreToolUse 훅이 실행 전에 거부하고 사용하기는 그대로다. 피킷 UI의 호출은 같은 훅을 거치지만 통과한다(004 US1 9번).

---

### User Story 6 - (비어 있음)

번호 6은 0.6.x까지 있던 시연용 인턴 지원서 초안 도구(`peekit_list_drafts`, `peekit_open_draft`, `peekit_check`, `peekit_save_draft`)의 자리였다. 서버는 이 도구를 내지 않고, 작업 폴더의 예전 초안 저장 파일(`drafts.sqlite3`)을 만들거나 읽거나 고치지 않으며, 이미 있으면 그대로 둔다. 다른 spec이 US7을 가리키므로 번호를 당기지 않는다.

---

### User Story 7 - 되돌릴 수 없는 행동에 도구 계약을 저장하고 실행 직전에 확인한다 (Priority: P2)

에이전트가 `git push`, `gh pr create` 같은 셸 명령(Bash, PowerShell)이나 외부 MCP 도구를 실행하기 전에, 그 행동이 안전하려면 실행
시점에도 성립해야 하는 조건(도구 계약, 001)을 `peekit_save_contract`로 저장한다. 서버는 저장할 때 각 계약의 기준선을
기록하고, 실행 직전에 그 행동에 해당하는 계약만 검사해 위반하면 BLOCK한다. 수정 대상(target)이 아니므로 작업 폴더
파일만 받는다는 제약(FR-003)과 상관없이 행동 이름을 대상으로 받는다.

**Why this priority**: 되돌릴 수 없는 행동은 낡은 판단으로 실행하는 비용이 가장 크다(constitution III, V).

**Independent Test**: `tests/test_contracts.py::RuntimeContractTests`

**Acceptance Scenarios**:

1. **Given** 행동 대상(예: `git push`)과 계약 목록(`equals`, `unchanged`, `absent`), **When** `peekit_save_contract`, **Then** 각 계약의 소스를 읽어 기준선을 저장하고 `target`, `revision`, `captured`(계약 수), `held`(저장 시점에 모두 성립했는지)를 돌려준다. JSON이 아닌 근거(HTML 등)는 pointer 없는 `unchanged`로만 걸 수 있고, 다른 조합은 그 이유와 대안을 담은 오류로 저장을 거부한다(001 US4).
2. **Given** 같은 대상에 대기 중인 계약, **When** 다른 revision으로 저장하면, **Then** "계약 버전이 달라졌습니다" 오류다. 내용이 같으면 revision을 올리지 않는다.
3. **Given** 대기 중인 계약이 있고 셸 명령이나 외부 MCP 도구의 호출, **When** 실행 직전 검사(`check_contracts`), **Then** 그 호출이 해당하는 계약 대상을 고르고, 고른 대상의 계약만 검사한다. 먼저 LLM 없이 가른다(`match_targets`): MCP 도구 이름으로 저장한 대상은 호출한 도구가 그것이면 고르고, 명령 대상("git push")은 플래그를 뺀 앞 두 단어가 호출에 모두 있을 때만 후보로 둔다. 단어가 없으면 그 호출은 그 대상일 수 없다. 명령 단어가 없는 대상(글로 쓴 이름)은 늘 후보다. 내부 LLM에는 후보만 묻고, 같은 호출 글의 답은 기억해 다시 묻지 않는다. 하나라도 위반하면 그 대상의 BLOCK 판정을 돌려준다.
4. **Given** 대기 중인 계약이 없음, **When** 실행 직전 검사, **Then** 내부 LLM을 부르지 않고 통과한다.
5. **Given** 내부 LLM 호출이 실패(`LLMError`)하거나 답의 형식이 틀림, **When** 실행 직전 검사, **Then** 후보인 대상의 계약을 모두 검사한다. 모두 성립하면 통과하고 하나라도 위반하면 BLOCK이다(constitution III). 명령 단어로 이미 아니라고 가른 대상은 검사하지 않는다.
6. **Given** 대기 중인 계약, **When** 실행 직전 검사에서 그 대상으로 고른 호출이 통과해 성공으로 끝나거나(`finish_action`) 연결된 작업(`task_id`)이 completed/deleted가 되면, **Then** 그 계약을 대기에서 해제한다. 검사 뒤 같은 대상의 계약을 새 revision으로 저장했으면 새 계약은 남긴다. 내부 LLM이 대상을 고르지 못한 호출, 실패한 호출, 검사 기록이 없는 호출(검사와 끝남 사이에 서버가 다시 뜬 경우 등)로는 해제하지 않는다.
7. **Given** 대기 중인 계약, **When** `peekit_status(include_pending=true)`나 다음 세션의 이어 받기(US4), **Then** 파일 계획과 함께 계약 검사 결과(`kind: "contract"`)가 나온다.

**비용(constitution IV)**: 대기 중인 계약이 있어도 내부 LLM은 후보가 있는 호출에만, 같은 호출 글마다 한 번 부른다. 대기 계약이 `git push`뿐이면 `ls`, `git status`에는 부르지 않는다.
명령 문자열을 규칙으로 해석하면 플래그, 래퍼, 셸 연결(`&&`, `|`)마다 규칙이 늘고 놓치는 경우가 생긴다. 계약이
없으면 부르지 않으므로 평소 호출에는 비용이 없다.

---

### Edge Cases

- 같은 내용으로 다시 저장: 파일 계획은 전처리를 다시 돌린 뒤 등록 전체가 같을 때만 revision을 올리지 않는데, 실제 LLM의 등록에는 호출 사용량(소요 시간 포함)이 들어가 사실상 매번 revision이 오른다.
- 다른 수정이 진행 중(유효한 claim): 계획 저장도 거부한다.
- 쓴 내용을 확인할 수 없는 성공(호스트가 내용을 주지 않았거나 사용자가 고친 수정): 쓰기 기록과 기준선을 남기지 않는다. 연결된 작업이 있는 계획은 그 작업이 completed가 되어도 닫히지 않고, 다음 수정 직전 검사에서 대상 파일이 바뀐 것으로 보여 BLOCK이다. 계획을 다시 저장하거나 작업을 지우면 풀린다.
- 상태 폴더가 작업 폴더 안에 있거나 심볼릭 링크임: 거부한다. 상태 DB에 trigger나 view가 있으면 거부한다.
- 상태 DB가 더 새 스키마: `SchemaVersionError`(`ValueError` 하위 클래스)로 "작업 기록이 더 새 버전의 피킷에서 저장됐습니다. 이 Claude Code 세션을 재시작해 주세요." 오류를 낸다.
- 도구 안에서 난 `ValueError`, `OSError`, `sqlite3.OperationalError`, `LLMError`는 MCP `ToolError`로 돌려준다.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: 서버는 stdio MCP 서버 `peekit`으로 떠야 하고, 모델에게 보이는 범용 도구는 `peekit_save_plan`, `peekit_read_source`, `peekit_status`, `peekit_set_mode`, `peekit_action`, `peekit_save_contract`이고(`peekit_set_mode`와 `peekit_action`은 피킷 UI가 부르는 사용자 조작이라 모델의 호출은 훅이 거부한다, US4·US5), 서버 안내문(`instructions`)은 계획 저장과 계약 저장만 안내한다. 훅 전용 도구 `peekit_hook`은 모델에게 보이지 않는다(004).
- **FR-002**: `peekit_save_plan`은 근거를 읽어 전처리하고, 실패해도 계획을 저장해 그 대상의 수정을 BLOCK해야 한다. `sources`는 에이전트가 지정한 근거라서, 규칙이 하나도 없는 근거는 통째로 감시한다(001 FR-014). 그 경고는 `warnings`로 돌려준다. `sources`가 비면 규칙을 만들 것이 없어 내부 LLM 없이 빈 규칙으로 등록하고, 대상 파일이 바뀌는 것만 막는다.
- **FR-003**: 수정 대상은 작업 폴더 안의 파일만 받고, 외부 주소는 거부해야 한다.
- **FR-004**: 수정 직전 검사는 대상 파일의 기준선과 엔진 판정을 함께 보고, 가장 센 판정을 내야 한다.
- **FR-005**: 수정 예약은 대상마다 하나다. 같은 세션(서브에이전트는 `<세션>/<에이전트>`로 따로 셈)의 새 `begin_write()`는 그 세션이 남긴 예약을 넘겨받는다. 한 세션 안에서 수정 도구는 한 번에 하나씩 돌므로(2.1.340 실측), 남은 예약은 권한 거절처럼 PostToolUse 없이 끝난 호출의 것이다. 다른 세션의 예약은 120초가 지나야 다른 `begin_write()`가 지우고 새로 잡을 수 있다. 다른 세션의 120초 안 예약이 있으면 계획 저장은 거부하고("다른 수정이 진행 중입니다.") 작업 닫기는 계획을 닫지 않는다. 같은 세션의 예약과 120초가 지난 예약은 둘 다 무시한다(지우지는 않음). `finish_write()`는 만료 시각을 보지 않으므로, 회수되지 않은 예약이면 120초가 지나도 완료를 받아들인다.
- **FR-006**: 호스트 세션이 있으면 근거는 그 세션이 완전히 읽은 버전이어야 한다. 같은 revision의 대기 계획에 기록된 근거 버전과 지금 버전이 같으면 예외다. 대상은 이미 있는 파일이고 같은 revision의 대기 계획 기준선과 다를 때만 그 세션이 읽은 버전이어야 한다.
- **FR-007**: 상태는 사용자 상태 폴더(`%LOCALAPPDATA%\peekit\<작업 폴더 해시>` 또는 `$XDG_STATE_HOME/peekit/<해시>`, 기본 `~/.local/state/peekit/<해시>`)에 두고, 작업 폴더의 파일을 상태로 읽지 않아야 한다.
- **FR-008**: Claude Code 세션마다 명시적으로 켜야 동작한다. 켜진 동안 서버는 받은 세션 ID와 켤 때의 세션 ID에 사용자 상태 폴더의 `sessions/<세션 ID>` 표시를 남기고(꺼진 동안 지나간 ID에는 남기지 않음), 같은 세션 ID로 다시 뜬 서버는 하루 안의 표시를 보고 켜진 상태로 시작한다. 끄면 그 서버가 남긴 표시를 모두 지운다. 끄기는 DB 없이도 되어야 한다. 세부 규칙은 [세션 사용하기 계약](contracts/session-mode.md)과 [상태 머신](../004-claude-code-plugin/state-machine.md) 2절에 있다.
- **FR-009**: 작업 상태 DB는 스키마 버전(현재 6)을 갖고, 낮은 버전은 올리되 예전 대기 계획은 다시 등록할 때까지 BLOCK해야 한다. 새 테이블이나 기본값이 있는 열 추가 같은 하위 호환 변경은 스키마 버전을 올리지 않고, 이전 버전과 호환되지 않는 구조 변경일 때만 올린다. 현재 서버보다 높은 스키마를 만나면 `SchemaVersionError`로 세션 재시작을 안내한다.
- **FR-010**: `include_pending` 없이 부른 상태(`peekit_status`)는 UI 계약 1번의 모양(`contract`, `mode`, `verdict`, `history`, `actions` 등, 004)을 따라야 하고, 사용하기가 세션 단위임을 `modeScope: "session"`으로 알린다. 부를 때마다 지금 세션 ID의 통로 파일이 없으면 다시 쓴다.
- **FR-011**: 계획은 그 수정이 끝나면 대기에서 해제해야 한다. 끝남으로 보는 경우는 호출자가 완료를 알린 수정, 연결된 작업이 없는 계획의 성공한 수정, 연결된 작업이 completed이고 그 revision의 쓰기 기록과 지금 파일이 같은 경우, 연결된 작업이 deleted인 경우다. 도구 계약은 실행 직전 검사에서 그 대상으로 고른 호출이 성공으로 끝나거나(검사 때의 revision 그대로일 때만), 연결된 작업이 completed/deleted가 되면 해제해야 한다. 끝남을 확인할 수 없으면 해제하지 않는다. 단, 사용자가 패널에서 지운 항목(US4 6번)은 바로 해제한다.
- **FR-012**: 사용자의 요청은 세션마다 최근 8개를 모아 전처리에 넘긴다. 대기 계획을 그 revision으로 다시 저장하면 그 계획을 저장할 때의 요청(등록의 `request`)을 앞에 이어 붙인다. 규칙의 근거가 된 조건은 처음 요청에만 있고, 다음 날 세션의 요청("실행해 줘")에는 없기 때문이다.
- **FR-017**: 세션별 읽기 기록(`reads`), 사용자 요청 기록(`settings`의 `request:<세션>`), 계획을 물은 파일(`ask:<세션>`), 작업(`tasks`, 근거 미연결 작업 포함)은 서브에이전트를 포함해 마지막 활동 시각(`session_activity`)을 기록하고, 24시간(`SESSION_TTL`) 동안 활동이 없으면 자동으로 정리해야 한다(서버 시작 시와 세션 기록 시 1시간 간격). 작업 번호는 세션마다 따로라서 끝난 세션의 작업은 다른 세션이 끝내거나 지울 수 없다. 정리는 대기 계획, 도구 계약, 재등록 필요 대상을 삭제하지 않는다. 작업이 지워진 계획은 연결된 작업이 없는 계획처럼 다음 성공한 수정에서 닫히고(FR-011), 작업에 연결된 도구 계약은 대기로 남는다. 정리는 상태 DB가 없는 작업 폴더에 빈 DB를 새로 생성하지 않아야 한다. 기존 스키마 6 DB의 `prompt:*` 잔재는 즉시 삭제하고 미추적 기존 세션 기록(작업 포함)에는 정리 시점 기준의 보관 기한을 부여한다.
- **FR-013**: `peekit_save_contract`는 행동 대상마다 계약 목록과 기준선을 저장하고, 대기 중인 계약은 대상마다 하나다.
- **FR-014**: 셸 명령이나 외부 MCP 도구의 실행 직전 검사는 그 호출에 해당하는 대기 계약만 검사하고, 해당 여부를 정하지 못하면 모든 대기 계약을 검사해야 한다. 위반이 있으면 BLOCK이다.
- **FR-015**: 화면에 보일 판정(`peekit_status`의 `verdict`)은 이 세션의 훅 거부, 메시지 때의 재판정, `peekit_action("check")`에서 나온 것만이다. 그 대상의 수정이 성공하거나, 메시지 때 대기 항목이 없거나, `check`에 대기 항목이 없거나, 사용자가 보인 항목을 지우거나(FR-018), 훅의 세션 ID가 바뀌면(`/clear`, `/resume`) 지운다. 저장하지 않으므로 세션을 넘어 남지 않는다.
- **FR-016**: 서버 정보의 버전은 설치된 패키지 버전이어야 한다.
- **FR-018**: 켠 세션의 상태 `actions`는 `check`(작업 근거 확인)를 주고, 표시 판정이 있으면 그 판정의 표시 번호를 담은 `drop:<번호>`(이 행동 지우기)를 더한다. `drop`은 그 번호의 판정이 아직 표시 중이고 그 대상과 revision이 지금 대기 항목과 같을 때만 그 항목을 대기에서 빼고, 아니면 아무것도 지우지 않는다. 파일 계획은 재등록 필요 표시와 함께 빼고, 근거 미연결 작업은 그 작업을 만든 세션의 것만 지운다. 모델은 이 동작을 부를 수 없다(FR-001).

### Key Entities

- **Workspace**: 작업 폴더 하나의 상태. 테이블 `plans`(대상별 대기 계획, revision, 기준선, 등록), `reads`(세션별 읽은 버전), `claims`(수정 예약), `tasks`(일반 작업과 계획 연결), `writes`(쓴 버전), `contracts`(행동 대상별 도구 계약과 기준선, revision, 대기 여부), `gaps`(다시 등록해야 하는 대상), `settings`(요청 기록), `session_activity`(세션별 마지막 활동 시각). 세션 값: 사용하기 `on`(세션 표시 파일로 이어짐), 받은 세션 ID, 표시 판정 `shown`, 세션별 마지막 안내 글, 실행 직전 검사를 통과한 호출별로 고른 계약 대상과 revision(넷은 저장하지 않는다. 호출 기록은 최근 64개만 둔다).
- **Plan**: 대상 파일, revision, 제목, 대상 기준선 버전, 엔진 등록(001), 대기 여부.
- **Contract 기록**: 행동 대상(명령이나 도구 이름), revision, 제목, 계약 목록(001의 ToolContract), 저장 시점 기준선, 대기 여부.
- **ProjectState**: 작업 폴더 경로 해시로 정한 사용자 상태 폴더.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 계획이 기대는 값이 바뀌어 엔진 판정이 KEEP이 아니게 된 수정은 예약 없이 거부된다. 바뀐 소스에서 계획과 상관없는 필드만 달라졌고 대상 파일이 기준선 그대로면(FR-004) KEEP으로 통과한다.
- **SC-002**: 사용하기가 켜진 동안, 전처리가 실패한 계획의 대상은 다시 저장하거나 계획이 닫히기(FR-011) 전까지 한 번도 수정되지 않는다.
- **SC-003**: 새 세션은 작업 폴더를 복사하거나 받았어도, 다른 세션이 켜 두었어도 사용하기가 꺼진 상태로 시작한다.
- **SC-004**: `tests/test_workspace.py`, `tests/test_channel.py`, `tests/test_external_runtime.py`, `tests/test_contracts.py`가 모두 통과한다.

## Assumptions

- 내부 LLM의 제공자, 모델, 키는 007이 정한다. 기본 제공자는 없어서, 사용자가 고르기 전에는 내부 모델 호출이 실패하고 계획은 BLOCK된다. 계획 전처리와 도구 계약 대상 판정이 같은 설정을 따른다.
- 세션 ID와 읽기 기록은 호스트 어댑터(현재 Claude Code 훅, 004)가 넘긴다.

## 알려진 불일치

- **지난 판정 목록이 늘 비어 있음 (FR-010)**: 상태의 `history`는 UI 계약의 칸이라 남아 있지만, 이것을 채우던 초안 도구가 0.7.0에서 사라져 늘 `[]`이다. 파일 계획과 계약의 판정으로 채우는 일은 아직 없다.
- **에이전트 비종속(constitution II)의 빈틈**: 수정 직전 검사(`begin_write`/`finish_write`), 계약 실행 직전 검사(`check_contracts`), 세션 읽기 기록, 사용자 요청 채우기는 지금 Claude Code 훅(004)으로만 불린다. Codex, Antigravity 같은 다른 에이전트가 수정·실행 직전에 부를 수 있는 MCP 도구가 아직 없고, `CLAUDE_PROJECT_DIR` 환경변수에 기댄다.
- **fail-safe 2, 3번**: 001과 같다. 같은 대상의 연속 REPLAN이나 거부 횟수를 세지 않는다.
