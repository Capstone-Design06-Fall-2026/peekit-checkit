# Feature Specification: Claude Code 플러그인 (훅 어댑터와 피킷 UI)

**Feature Branch**: `004-claude-code-plugin`

**Created**: 2026-12-06

**Status**: Baseline (0.7.0 구현 기준)

**Input**: 현재 구현 기준 spec. 대상 코드는 `.claude-plugin/`, `hooks/`(`hooks.json`, 진입점 `register.tsx`와 UI 모듈 `state.ts`, `actions.ts`, `link.ts`, `menu.ts`, `session.ts`, `surfaces.tsx`, `screens.tsx`, `remote.tsx`, `widgets.tsx`, `savings.tsx`, `bubble-svg.ts`, `format.ts`, `theme.ts`, 그리고 `contract.ts`, `copy.ts`, `skins.ts`, `sprite.ts`, `mock.ts`), `types/index.d.ts`, `peekit_checkit/runtime/host.py`, `peekit_checkit/core/fake_core.py`

## 개요

Claude Code 플러그인은 MCP 서버(002)를 Claude Code에 붙이는 어댑터이자 표현 계층이다(constitution I, II). 두 부분으로
나뉜다.

1. **훅 어댑터**: Claude Code의 훅 이벤트를 MCP 서버의 숨은 도구 `peekit_hook`으로 넘긴다. 서버 쪽 처리는
   `runtime/host.py`다. 일반 Read, Edit, Write, TaskCreate/TaskUpdate가 연동 지점이라 에이전트가 따로 배울 것이 적다.
2. **피킷 UI**: 입력창 위 띠, 말풍선 메뉴, 판정 카드, 옆 패널로 MCP 서버의 상태를 그린다. 판정은 하지 않는다.

- 설치: `claude plugin install peekit --marketplace Capstone-Design06-Fall-2026/peekit-checkit`. 레포 전체가 플러그인이다.
- MCP 서버 실행: `uv run --project ${CLAUDE_PLUGIN_ROOT} --no-dev peekit-checkit`. `PATH`에 uv가 있어야 한다.
- 클론한 레포로 띄우기: `claude --plugin-dir <레포 경로>`.

플러그인 모듈의 적재와 다시 불러오기, 연결과 재시도, 세션 모델 중계, 바탕화면 박동처럼 수명이 얽힌 부분은
[상태 머신](state-machine.md)이 기준이다. 이 문서는 사용자가 보는 동작을, 상태 머신은 그 동작을 지키는 상태와 전이를 적는다.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - 수정 직전에 훅이 PeekIt 판정으로 막는다 (Priority: P1)

Claude가 파일 수정 도구(`Edit`, `Write`, `NotebookEdit`)를 부르면 PreToolUse 훅이 서버의 `begin_write`(002)를 부른다. KEEP이 아니면 수정을 거부하고
이유와 다음 할 일을 알려 준다. 셸 명령(`Bash`, `PowerShell`)이나 외부 MCP 도구를 부르면 서버의 계약 실행 직전 검사(002 US7)를 부르고, BLOCK이면
실행을 거부한다.

**Why this priority**: Claude Code에서 낡은 판단으로 파일을 고치는 것을 실제로 막는 지점이다.

**Independent Test**: `tests/test_workspace.py::WorkspaceTests::test_hooks_from_installed_manifest_reach_the_plugin_server`, `tests/test_external_runtime.py::ExternalRuntimeTests::test_changed_external_source_blocks_the_file_edit`, `tests/test_contracts.py::RuntimeContractTests`

**Acceptance Scenarios**:

1. **Given** 사용하기가 켜지고 대기 계획의 수정 직전 검사(002 US2)가 KEEP이 아님, **When** Edit의 PreToolUse, **Then** `permissionDecision: deny`와 판정마다 정해 둔 이유(`host.DENY`: REFRESH는 계획은 그대로이고 값이 바뀜, REPLAN은 계획 일부가 깨짐, BLOCK은 그대로는 실행할 수 없으니 다시 시도하기 전에 `peekit_status`를 봄)를 돌려준다. 이유에는 파일 이름이나 값을 넣지 않는다. 근거 소스가 바뀌었어도 다시 평가해 KEEP이면 통과시킨다.
2. **Given** 훅 처리 중 예외(`OutsideWorkspace` 제외), 엔진 수정 거부(`WriteDeniedError`), 또는 상태 DB 스키마 버전 불일치(`SchemaVersionError`), **When** PreToolUse, **Then** 수정을 거부한다. `WriteDeniedError`(읽은 뒤 파일 변경, 동시 수정 충돌, 요청 ID 누락)와 `SchemaVersionError`(세션 재시작 안내)는 "PeekIt BLOCK. <엔진 사유>"로 구체적 이유를 전달하고, 그 외 일반 예외는 원문을 노출하지 않고 "PeekIt 확인 필요"로 거부한다. 다른 이벤트에서는 같은 안내를 맥락으로만 알린다.
3. **Given** 사용하기가 켜지고 셸 명령(`Bash`, `PowerShell`)이나 외부 MCP 도구(PeekIt 도구가 아닌 `mcp__*`)의 PreToolUse, **When** 서버의 계약 실행 직전 검사(002 US7)가 BLOCK이면, **Then** `permissionDecision: deny`와 계약 거부 이유(`host.CONTRACT_DENY`, 실행하지 말고 `peekit_status`를 봄)를 돌려준다. 대기 중인 계약이 없거나 모두 성립하면 빈 출력이다.
4. **Given** 작업 폴더 밖 파일(절대 경로), **When** Edit, **Then** 관여하지 않는다(Claude Code의 원래 권한을 따른다). 작업 폴더 안의 심볼릭 링크가 밖을 가리키거나 경로가 `..`로 밖으로 나가면 2번처럼 거부한다(003 US1).
5. **Given** 사용하기가 꺼짐, **When** 어떤 이벤트든, **Then** 빈 출력이다(9번의 사용자 스위치는 예외).
6. **Given** 파일 수정(`Edit`, `Write`, `NotebookEdit`)이 끝남, **When** PostToolUse/PostToolUseFailure, **Then** 서버의 `finish_write`(002 US2)에 성공 여부와 쓴 내용을 넘기고 예약을 정리한다. 쓴 내용은 `Write`의 `content`나 `Edit`의 원본에 바꾼 글을 적용한 결과다. `NotebookEdit`과 사용자가 고친 수정은 내용을 넘기지 않는다. 연결된 작업이 없는 계획은 성공하면 닫힌다(002 FR-011). 권한 거절처럼 둘 다 오지 않으면 남은 예약은 같은 세션의 다음 수정이 넘겨받는다(002 FR-005).
7. **Given** 셸 명령이나 외부 MCP 도구가 실행 직전 검사를 통과한 뒤 끝남, **When** PostToolUse, **Then** 서버의 `finish_action`에 성공을 넘겨 그 호출의 대상으로 고른 계약을 대기에서 해제한다(002 US7). `interrupted: true`인 셸 결과와 PostToolUseFailure는 실패로 넘겨 해제하지 않는다.
8. **Given** 검증 서버가 답하지 못함(띄우지 못함, 종료, 연결 실패, 시간 초과), **When** PreToolUse, **Then** 파일 수정(`Edit`, `Write`, `NotebookEdit`)은 Claude Code가 막고(`onFailure: block`), 셸 명령과 외부 MCP 도구는 막지 않는다. 그동안 도구 계약은 검사하지 않는다.
9. **Given** 켜지거나 꺼진 세션, **When** 모델이 PeekIt의 `peekit_set_mode`, `peekit_action`, `peekit_hook`을 부르는 PreToolUse, **Then** 사용하기와 관계없이 거부하고 사용자에게 맡기라는 안내를 준다. 피킷 UI의 `$.mcp.call`도 같은 훅을 거치므로 호출 ID로 가린다. 모델의 호출 ID(`toolu_01`, `toolu_bdrk_01`, `toolu_vrtx_01`로 시작)만 거부하고, 피킷 UI의 호출(`toolu_plugin_`으로 시작)과 그 밖의 ID는 통과시킨다.

---

### User Story 2 - 훅이 읽기, 요청, 작업을 서버에 전한다 (Priority: P1)

MCP 서버는 사용자의 말과 세션의 읽기를 볼 수 없다. 훅이 그것을 넘긴다.

**Why this priority**: 세션 읽기 확인(002 US3)과 전처리의 사용자 요청이 이 정보에 기댄다.

**Independent Test**: `tests/test_workspace.py::WorkspaceTests::test_unobserved_partial_changed_or_retargeted_files`, `test_plain_tasks_and_host_edits_without_field_metadata`

**Acceptance Scenarios**:

1. **Given** UserPromptSubmit, **When** 프롬프트가 오면, **Then** 세션 요청 기록에 더하고, 처음이면 사용 안내(GUIDE)를, 대기 수정(계획, 재등록 필요 대상, 근거 미연결 작업, 도구 계약)이 있으면 판정별 개수와 상태 조회 안내만 맥락으로 넣는다. 대기 수정이 없으면 다른 세션의 읽기 기록이 있더라도 "이전 읽기" 안내를 포함하지 않고 대기 수정이 없음을 알린다. 지난번과 같으면 아무것도 넣지 않는다.
2. **Given** Read의 PostToolUse, **When** 파일 전체를 잘림 없이 읽었으면, **Then** 그 내용의 버전을 세션 읽기로 기록한다. 부분 읽기는 버전 없이 기록한다.
3. **Given** `peekit_read_source`의 PostToolUse, **When** 결과가 오면, **Then** 돌려준 uri와 버전을 세션 읽기로 기록한다.
4. **Given** `peekit_save_plan`의 PreToolUse, **When** 호출하면, **Then** 입력의 `request`를 주 세션의 사용자 요청으로 채우고(`updatedInput`, 주 세션 요청이 없으면 입력값 유지) `session`을 이 세션으로 채운다. 서브에이전트는 주 세션의 요청을 쓴다. `peekit_save_contract`에는 `session`만 채우고 `request`는 넣지 않는다.
5. **Given** TaskCreate/TaskUpdate의 PostToolUse, **When** 작업이 생기거나 completed/deleted가 되면, **Then** 서버의 작업 기록을 갱신한다(002 US4).
6. **Given** 훅이 넣는 맥락, **When** 만들면, **Then** 파일 값이나 외부 소스 값은 넣지 않고 엔진이 정한 판정 코드와 개수만 넣는다.

---

### User Story 3 - 피킷 띠와 메뉴로 상태를 본다 (Priority: P2)

입력창 위 띠에 피킷 그림과 말풍선 메뉴가 있다. 사용 중이 아니면 메뉴가 띠의 기본 화면이라 버튼이 바로 보이고, 피킷 그림은
누르는 버튼이 아니다. 메뉴는 연결 전에는 연결하기, 사용하기, 모델 설정, 꾸미기, 도움말, 바탕화면에 띄우기(떠 있지 않을 때)이고,
연결 뒤에는 사용하기/사용 중지, 바탕화면에 띄우기(떠 있지 않을 때), 토큰/API 비용, 모델 설정, 꾸미기, 도움말이다. 닫기는 따로 연 메뉴(사용 중
화면의 메뉴 버튼, 좁은 띠의 메뉴 버튼, `/peekit`)의 맨 끝에만 붙는다. 사용 중에는 고른 입력창
디자인(skin)을 입히고, 서버가 준 액션(작업 근거 확인, 이 행동 지우기)을 띠의 버튼으로 보이며, 판정이 나오면 표정과 색이 바뀐다.
장면 미리 보기(연습)는 꾸미기 패널, 연결 실패 화면, `/peekit 연습`에 있다. 미리 보기 데이터로 그리는 동안에는 메뉴 끝(닫기 앞)에
연습 끝내기가 붙는다(US5). 꾸미기 패널에는 바탕화면 피킷 자동 띄우기 켜기/끄기도 있다(005 US6).

**Why this priority**: 데모에서 판정을 한눈에 보여 주는 장치다. 판정 자체에는 영향이 없다.

**Independent Test**: `tests/peekit.test.tsx` (Claude Code 플러그인 테스트 러너)

**Acceptance Scenarios**:

1. **Given** 세션 시작, **When** 이전에 연결한 적이 있으면(`onboarded`), **Then** 서버에 다시 연결하고 1.5초마다 `peekit_status`를 읽는다.
2. **Given** 서버 상태, **When** 그리면, **Then** UI 계약 1번(`contract`)의 모양만 믿고 모르는 값은 버린다(`parseStatus`).
3. **Given** Claude가 PeekIt 도구를 부름, **When** 끝나면, **Then** 상태를 다시 읽고, 상태에 판정이 있으면 그 도구 줄 아래에 판정 카드를 붙인다.
4. **Given** 띠를 그릴 수 없는 화면(VS Code 창 등), **When** 세션 시작 2.5초 뒤나 `/peekit` 명령, **Then** 같은 화면을 패널로 띄운다.
5. **Given** 서버와 연결이 끊김, **When** 그리면, **Then** 연결 실패를 표시한다. 연습 데이터는 사용자가 미리 보기를 열 때만 쓰고, 연 뒤에는 사람이 연습을 끝낼 때까지 다시 연결 시도가 연습 화면을 바꾸지 않는다(US5).
6. **Given** 사용 중이 아님, **When** 띠를 그리면, **Then** 메뉴를 바로 그리고 닫기는 붙이지 않는다. 연결 중이나 연결 끊김은 메뉴 제목으로 보인다.
7. **Given** 사용 중, **When** 메뉴 버튼을 누르고 닫기를 누르면, **Then** 메뉴가 열렸다가 사용 중 띠로 돌아온다.
8. **Given** 한 번 연결한 적이 있음(`onboarded`), **When** 연결이나 상태 읽기가 실패하면(업데이트 직후 서버가 늦게 뜸, 서버 재시작), **Then** 미리 보기(연습) 중이 아니면 처음 1분은 2초, 그 뒤로는 15초 간격으로 다시 연결해, 사람이 연결을 누르지 않아도 이어진다. UI 계약 번호가 다르거나 `modeScope`가 `session`이 아니면(0.4.0 서버) 연결됨을 보이지 않고 다시 시도하지 않으며, 사람이 연결을 누르면 재시도를 멈추고 그 연결을 진행한다. 먼저 시작한 연결의 늦은 답은 버린다(상태 머신 4절).
9. **Given** 세션이 끝남(`/clear`와 같은 프로세스의 `/resume` 제외), **When** 끝나면, **Then** 상태 읽기, 깜빡임, 재시도, 세션 모델 중계, 바탕화면 박동·틱 타이머를 멈추고 200ms 안에 박동 끝 표시를 쓰며 자기 바탕화면 창·그림 파일을 지워, 그 세션의 바탕화면 피킷도 함께 끝난다. 끝나기 전에 시작한 연결이나 중계가 늦게 끝나도 타이머를 새로 걸거나 일감을 받지 않는다. 플러그인을 다시 불러오면 이전 모듈의 남은 일도 같은 방식으로 멈춘다(상태 머신 1.1, 6절, 005 US3).
10. **Given** 도구 줄 판정 카드, **When** 쌓이면, **Then** 세션 안에서 최근 100개만 남긴다.
11. **Given** 꾸미기 패널, **When** 자동 띄우기를 끄거나 켜면, **Then** 바탕화면 피킷 창의 "자동으로 띄우지 않기"와 같은 꺼짐 설정(`pet_off.json`)을 바꾸고, 화면 상태의 `deskOff`도 1초 안에 따라 바뀐다. 끌 때 지금 떠 있는 피킷은 닫지 않는다(005 US6).

---

### User Story 4 - `/peekit` 명령 (Priority: P2)

`/peekit [메뉴|패널|연결|켜기|끄기|사용|꾸미기|도움말|연습|바탕화면|처음부터]`(영어 `menu|pane|connect|on|off|skin|help|practice|desktop|reset`)으로 같은
기능을 부른다. `켜기`/`on`은 사용하기를 켜고, `끄기`/`off`는 사용하기를 끄며, `사용`은 반전 토글이다.

**Why this priority**: 띠가 없는 화면과 키보드 사용자를 위한 경로다.

**Independent Test**: `tests/peekit.test.tsx`

**Acceptance Scenarios**:

1. **Given** `/peekit 처음부터`, **When** 실행, **Then** 사용하기를 끄고 연결을 끊고 연결 안내를 다시 보인다. 고른 디자인과 색은 남긴다.
2. **Given** 모르는 인자, **When** 실행, **Then** 사용법을 보인다.

---

### User Story 5 - 판정 장면을 연습한다 (Priority: P3)

가짜 검증 서버(`core/fake_core.py`)나 오프라인 연습 데이터(`hooks/mock.ts`)로 KEEP, REFRESH, REPLAN, BLOCK 장면을
바꿔 본다. 진짜 판정은 하지 않는다. 연습 데이터의 절약 숫자는 실제로 아낀 양이 아니라서 연습 표시를 붙인다.

**Why this priority**: UI를 서버 없이 시험하고 시연을 준비하는 용도다.

**Independent Test**: `tests/test_ui_core.py::test_fake_core_keeps_the_contract`, `tests/peekit.test.tsx`의 `연습`으로 시작하는 테스트, `tests/test_desktop_pet.py::AnnounceAndRequestTest::test_practice_savings_are_marked`

**Acceptance Scenarios**:

1. **Given** 가짜 서버, **When** `peekit_practice(scene)`, **Then** 그 장면의 상태를 UI 계약 1번 모양으로 돌려준다.
2. **Given** 한 번 연결한 적이 있고 검증 서버가 죽어 있음, **When** 미리 보기를 열고 장면을 고른 뒤 1분이 지나면, **Then** 다시 연결을 시도하지 않고 고른 장면이 그대로 남는다. `/clear` 뒤에도 같다(상태 머신 4절 `PRACTICE`).
3. **Given** 미리 보기 중, **When** 메뉴의 연습 끝내기나 연결을 누르면, **Then** 연습 데이터를 버리고 실제 서버에 처음부터 연결한다. 실패하면 연결 실패를 보이고, 한 번 연결한 적이 있으면 다시 시도도 다시 돈다.
4. **Given** 상태의 `practice`가 참(가짜 서버나 미리 보기), **When** 그리면, **Then** 절약 숫자(띠, 옆 패널, 절약 현황, 바탕화면 피킷)와 입력창 아래 힌트 끝에 "(연습)"을, 상태 줄 앞에 "연습"을 붙인다. 실제 서버의 상태(`practice: false`)에는 붙이지 않는다(FR-012).

---

### Edge Cases

- MCP 도구 결과 형식: 훅은 문자열, content 블록 배열, `{"content": [...]}`를 모두 받는다.
- 상대 경로 인자: 이벤트의 `cwd` 기준으로 바꾼다.
- 서버 이름: 훅 처리(`host.py`)는 `mcp__plugin_peekit_peekit__`(플러그인)과 `mcp__peekit__`(직접 등록) 두 접두사를 PeekIt 도구로 본다. UI의 판정 카드는 더 넓은 `/^mcp__.*peekit.*__/`로 고른다.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: 훅은 `mcp_tool` 훅으로 서버 `plugin:peekit:peekit`의 `peekit_hook`을 불러야 한다(Claude Code 2.1.328 이상. FR-004의 `onFailure`가 이 버전부터 동작한다). 이벤트마다 인터프리터를 띄우지 않는다.
- **FR-002**: `peekit_hook`은 UI visibility가 `["app"]`이라 모델에게 보이지 않아야 한다. 모델이 `peekit_hook`, `peekit_set_mode`, `peekit_action`을 부르면 PreToolUse 훅이 거부한다(US1 9번).
- **FR-003**: 훅 대상은 UserPromptSubmit, PostToolUse(`Read|TaskCreate|TaskUpdate|Edit|Write|NotebookEdit|Bash|PowerShell|mcp__.*`), PreToolUse(`Edit|Write|NotebookEdit` 묶음과 `Bash|PowerShell|mcp__.*` 묶음), PostToolUseFailure(`Edit|Write|NotebookEdit|Bash|PowerShell|mcp__.*`)다. `NotebookEdit`은 `notebook_path`를 수정 대상 경로로 쓴다.
- **FR-004**: PreToolUse의 처리 실패는 수정이나 실행을 거부해야 한다(fail-safe). `host.answer()`와 `peekit_hook` 진입부는 `OutsideWorkspace` 외 모든 `Exception`을 거부로 변환한다. 검증 서버가 답하지 못할 때(띄우지 못함, 종료, 연결 실패, 시간 초과)는 파일 수정만 막는다. `hooks/hooks.json`의 PreToolUse는 두 묶음으로 나눠 `Edit|Write|NotebookEdit` 묶음에만 `"onFailure": "block"`을 두고 `Bash|PowerShell|mcp__.*` 묶음에는 두지 않는다. 셸과 다른 MCP 도구까지 막으면 피킷을 켜지 않은 세션도 일을 못 하고, Claude Code는 실패한 플러그인 서버에 15분 동안 새 세션도 연결하지 않기 때문이다. 그동안 도구 계약은 검사하지 않는다. 비차단 이벤트에는 `"onFailure"`를 두지 않는다.
- **FR-005**: 훅이 모델에게 전달하는 맥락과 거부 사유는 판정 코드, 개수, 안내 글, 그리고 엔진이 정한 거부 문구(`WriteDeniedError`의 고정 문구와 한 줄 대상 경로, `SchemaVersionError`의 재시작 안내)만 포함하고 파일 내용, 외부 소스 값, 일반 예외 원문은 포함하지 않아야 한다.
- **FR-006**: UI는 MCP 서버의 `peekit_status`, `peekit_set_mode`, `peekit_action`(연습은 `peekit_practice`)만 부르고, 판정 규칙을 갖지 않아야 한다.
- **FR-007**: 연결할 때 서버의 UI 계약 번호가 `CONTRACT`(1)와 다르거나 `modeScope`가 `"session"`이 아니면, 상태를 그리지 않고(연결됨을 보이지 않고) 연결 오류로 표시하며 다시 시도하지 않아야 한다. 연결된 뒤 상태 읽기에서 그런 상태가 오면 상태 읽기를 멈추고 같게 한다.
- **FR-008**: 플러그인 파일(`.claude-plugin/`, `hooks/`, `types/`, `desktop/`)은 배포 패키지(`peekit-checkit` wheel)에 들어가지 않아야 한다.
- **FR-009**: 플러그인은 같은 세션의 피킷 프로세스가 연 로컬 통로로 모델 설정 화면의 요청을 보내고, 내부 모델이 Claude Code 세션 모델일 때는 그 통로로 받은 요청을 세션의 모델(`$.model.complete`)로 실행해 답을 돌려준다. 통로 정보는 자기 세션 ID의 파일에서만 읽는다(007). 일감 요청은 하나씩 보내되 받은 일감은 동시에 4개까지 따로 처리하고, 답하는 동안에도 다음 일감을 받아 간다. 답은 그 일감을 받은 통로로 보내고, 이미 받은 일감은 다시 불러온 뒤에도 끝까지 답한다(상태 머신 5.3절).
- **FR-010**: 바탕화면 피킷 연동은 사람이 보는 화면(터미널, VS Code 창, 데스크톱 앱)이 붙은 세션만 하며, **그 세션과 1:1 수명**으로 피킷을 띄우고 종료한다(005). 화면이 없거나 휴대폰만 붙은 세션은 바탕화면 피킷을 띄우지 않고 브리지에 쓰지도 않는다. 같은 프로세스 안의 `/clear`, `/resume`, 플러그인 재로드에서는 피킷을 유지한다.
- **FR-011**: 절약 현황(터미널, 원격 화면)은 서버 상태(`savings`)가 준 값만 그려야 한다. 절약 토큰이 없거나 `null`이면 빈 상태 문구를 보이고, 상태 계약에 없는 "이번 주 한도" 게이지나 고정 비율 수치는 그리지 않는다. 연습 화면은 실제 서버에 연결된 동안 "실제 검증 서버에 연결되어 있어 연습을 열 수 없어요"로 거절한다.
- **FR-012**: 상태의 `practice`가 참이면 그 상태로 그린 절약 숫자와 힌트에 "(연습)"을, 상태 줄 앞에 "연습"을 붙여 실제 절약이나 실제 감시로 읽히지 않게 해야 한다. 미리 보기 데이터로 그리는 동안에는 재시도 타이머를 걸지 않고, 연습 끝내기나 연결로만 실제 서버에 돌아간다(상태 머신 4절).

### Key Entities

- **CoreStatus (UI 계약 1번)**: `contract`, `modeScope`(`"session"`, 002 US5), `name`, `mode`(off, watching, checking), `verdict`(code, title, line, details, at), `counts`, `savings`, `actions`, `history`, `practice`, `message`.
- **Settings**: 고른 skin, 피킷 색(tint), 메뉴 모양(`layout`: bubble, list), 연결 여부(`onboarded`), 형식 번호(`v`). Claude Code 플러그인 저장소에 둔다.
- **UiState**: 따로 연 메뉴(`menu`), 열린 패널(`panel`), 숨김(`hidden`), 바탕화면 피킷 자동 띄우기 꺼짐(`deskOff`, 005의 `pet_off.json`을 옮긴 값) 등 화면 상태. 세션 동안만 둔다.
- **Hook 입력**: `hook_event_name`, `session_id`, `agent_id`, `cwd`, `prompt`, `tool_name`, `tool_input`, `tool_response`, `tool_use_id`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 설치한 매니페스트 그대로 띄운 서버에 훅 이벤트가 도달한다(`test_hooks_from_installed_manifest_reach_the_plugin_server`).
- **SC-002**: 훅 처리 오류가 난 Edit/Write/NotebookEdit/Bash/PowerShell/외부 MCP 호출은 한 번도 통과하지 않는다. 검증 서버가 답하지 못할 때 Edit/Write/NotebookEdit은 통과하지 않고 Bash/PowerShell/외부 MCP 호출은 막히지 않는다(`test_hooks_manifest_blocks_only_file_edits_on_failure`).
- **SC-003**: `tests/peekit.test.tsx`(`claude plugin test .`)와 `tests/test_ui_core.py`가 통과한다. 윈도우가 아닌 호스트(리눅스, WSL)에서도 같다.

## Assumptions

- 모델의 도구 호출 ID는 `toolu_01`(Bedrock은 `toolu_bdrk_01`, Vertex는 `toolu_vrtx_01`)로 시작하고, 피킷 UI의 `$.mcp.call`은 `toolu_plugin_`으로 시작한다(2.1.340 실측). 형식이 바뀌면 모델의 `peekit_set_mode` 호출도 통과한다. 반대로 사용자의 스위치가 막히는 일은 없다.
- 사용자는 Claude Code 2.1.328 이상과 uv를 쓴다. 그보다 낮은 버전은 `onFailure`를 몰라서 검증 서버가 답하지 못할 때 파일 수정도 막지 않는다.
- 훅의 `tool_response` 형식은 Claude Code가 정한다. MCP 도구의 PostToolUse 형식은 여러 모양을 받도록 방어한다.
- 실행 전에 막는 것은 Claude Code의 파일 수정 도구(`Edit`, `Write`, `NotebookEdit`)와, 계약을 저장한 셸 명령·외부 MCP 호출이다. 셸 명령이나 다른 MCP 도구로 쓰는 파일은 실행 전에 보지 않는다. 계획한 대상이 그렇게 바뀌면 다음 수정(002 US2 1번)이나 다음 메시지(002 US4) 때 BLOCK이 된다.
- 계획 저장은 모델이 정한다. 다른 근거를 읽은 세션의 계획 없는 첫 수정은 파일마다 한 번 거부해 계획 저장을 묻고(002 US2 4-1번, 거부 문구 `PLAN_FIRST`), 그다음은 계획 없이도 고칠 수 있다. 계획 없이 고치는 파일은 그 세션이 읽은 뒤 바뀌었는지만 본다(002 US2 4번).
- 모델은 피킷을 끄거나 패널 메뉴를 부를 수 없지만(US1 9번), 모델의 셸 명령이 사용자 상태 폴더(세션 표시, 작업 폴더 상태 DB)를 지우거나 고치는 것은 막지 않는다.

## 알려진 불일치

- **서버 장애 때 꺼진 세션**: 검증 서버가 답하지 못하면 피킷을 켜지 않은 세션의 파일 수정도 막힌다(US1 5번과 다름). `hooks.json`의 `onFailure`는 세션의 켬/끔을 모른다.
- **없는 문서 참조**: `hooks/contract.ts`, `register.tsx`, `types/index.d.ts`, `fake_core.py`가 "CONTRACT.md"를 약속 원문으로 가리키지만 레포에 없다. 이 spec의 CoreStatus가 지금의 약속이다.
- **연습 도구**: UI의 `TOOLS.practice`(`peekit_practice`)는 가짜 서버에만 있고 실제 서버(002)에는 없다. 실제 서버의 상태는 `practice: false`다.
- **모든 셸 명령과 MCP 호출에 훅이 실행됨**: PreToolUse와 PostToolUse 대상에 `Bash|PowerShell|mcp__.*`가 있어서, 사용하기가 꺼져 있거나 계약이 없어도 셸 명령과 MCP 호출마다 `peekit_hook`이 앞뒤로 한 번씩 불린다. 이때 내부 LLM은 부르지 않는다.
- **`NotebookEdit` 뒤의 계획**: 훅은 `NotebookEdit`이 쓴 내용을 받지 않아 쓰기 기록을 남기지 못한다. 그 노트북에 작업과 연결된 계획이 있으면 수정 뒤 다음 수정이나 작업 완료로 닫히지 않고 BLOCK으로 남는다(002 Edge Cases). 계획을 다시 저장하거나 작업을 지우면 풀린다.
- **훅 어댑터의 위치**: `runtime/host.py`는 Claude Code 전용인데 배포 패키지(`peekit_checkit/runtime/`) 안에 있다. 다른 에이전트용 어댑터를 더할 때 위치를 정해야 한다(constitution II).
- **CLI 테스트 실행**: `tests/peekit.test.tsx`는 `claude-code/testing` 러너(`claude plugin test .`)가 필요하고 `uv run pytest`나 CI에서는 돌지 않는다. 화면을 바꾸고 이 테스트를 맞추지 않아도 CI는 통과한다(0.7.4까지 리눅스 호스트에서 44개 중 12개 실패).
