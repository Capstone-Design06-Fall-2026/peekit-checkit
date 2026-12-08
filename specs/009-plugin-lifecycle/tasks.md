---

description: "Task list for 009-plugin-lifecycle"
---

# Tasks: 플러그인 주변 구성 요소의 라이프사이클 정비

**Input**: Design documents from `specs/009-plugin-lifecycle/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: spec의 Independent Test마다 자동 시험을 적었으므로 시험 작업을 넣는다.

**Organization**: 사용자 이야기별로 묶는다.

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

- [X] T001 기준선 확인: `uv run pytest -q`가 통과하는지 보고, `tests/peekit.test.tsx`를 실행하는 방법(`claude plugin test .`)을 확인한다

---

## Phase 2: Foundational

- [X] T002 브리지 폴더 위치를 정하는 함수를 플러그인에 둔다. Windows는 `LOCALAPPDATA`, WSL은 PowerShell과 `wslpath -u`로 얻고, 실패하면 빈 값으로 연동을 멈춘다(research R1). 위치: `hooks/desk.ts`
- [X] T003 [P] 바탕화면 피킷의 브리지 폴더를 `%LOCALAPPDATA%\peekit\desktop`으로 바꾸고, `tkinter`를 불러오지 못해도 모듈이 읽히게 한다(시험용). 위치: `desktop/peekit_pet.pyw`
- [X] T004 플러그인의 브리지 파일 쓰기를 임시 파일 뒤 `$.fs.rename`으로 바꾸고, 바꾸기에 실패하면 다음 틱에 다시 쓰게 한다(FR-010, research R2). 위치: `hooks/desk.ts`

---

## Phase 3: User Story 1 - 업데이트해도 바탕화면 피킷이 이어진다 (P1)

**Goal**: 버전이 바뀌어도 같은 브리지를 쓰고, 옛 피킷은 끝내고, 새 버전으로 스스로 바뀐다.

**Independent Test**: `tests/test_desktop_pet.py`

- [X] T005 [P] [US1] 시험 작성: 브리지 위치, 옛 폴더에서 위치와 꺼짐 설정을 한 번 옮겨 오기(새 폴더에 있으면 옮기지 않음, `migrated.json`), 버전 비교로 교체 여부 판단(높을 때만). 위치: `tests/test_desktop_pet.py`
- [X] T006 [US1] 옛 브리지 폴더를 훑어 위치와 꺼짐 설정을 옮겨 오는 함수(data-model.md 브리지 폴더 `migrated.json`). 위치: `desktop/peekit_pet.pyw`
- [X] T007 [US1] 옛 피킷 끝내기: 옛 폴더의 10초 안 `pet.json`의 `pid`가 `python.exe` 또는 `pythonw.exe`일 때만 끝낸다(FR-004). 위치: `desktop/peekit_pet.pyw`
- [X] T008 [US1] 버전 교체: `pet.json`에 `v`를 쓰고, `state.json`의 `plugin.version`이 더 높으면 `plugin.script`를 `--replace <pid>`로 분리 실행한 뒤 끝난다. `--replace`이면 단일 실행 잠금을 최대 10초 기다린다(FR-005, FR-006, contracts/bridge.md). 위치: `desktop/peekit_pet.pyw`
- [X] T009 [US1] 플러그인이 `state.json`에 `plugin: {version, script}`를 쓴다. `script`는 Windows 경로이고, WSL은 `wslpath -w`를 한 번 계산해 둔다. 위치: `hooks/desk.ts`

---

## Phase 4: User Story 2 - 사용하기와 판정은 그 세션의 것이다 (P1)

**Goal**: 사용하기와 판정 표시가 MCP 서버 프로세스의 값이다.

**Independent Test**: `tests/test_workspace.py`, `tests/test_external_runtime.py`

- [X] T010 [P] [US2] 시험 작성 및 갱신:
  - 같은 폴더의 `Workspace` 둘 가운데 하나만 켜기
  - 끄고 켜도 다른 쪽의 수정 예약과 안내 기록 유지
  - 새 인스턴스는 꺼짐, 옛 `enabled` 파일 무시
  - 표시 판정이 다른 인스턴스에 안 보임, 수정 성공과 대기 없는 메시지 때 지워짐
  - 서버 시험은 `peekit_set_mode` 도구로 켠다
  - 위치: `tests/test_workspace.py`, `tests/test_external_runtime.py`, `tests/test_contracts.py`, `tests/test_drafts.py`
- [X] T011 [US2] `ProjectState`에서 작업 폴더 동의 파일 읽기와 쓰기를 없애고 위치 확인만 남긴다. 위치: `peekit_checkit/runtime/state.py`
- [X] T012 [US2] `Workspace`의 켜짐을 인스턴스 값으로 둔다(data-model.md 세션 상태 `Workspace.on`, 처음 `False`). `set_enabled`는 DB를 지우지 않는다. 위치: `peekit_checkit/runtime/workspace.py`
- [X] T013 [US2] 표시 판정을 인스턴스 값으로 둔다(data-model.md 세션 상태 `Workspace.shown`). `finish_write` 성공 때 그 대상이면 지우고, DB의 `last_check`는 쓰지 않는다. 위치: `peekit_checkit/runtime/workspace.py`
- [X] T014 [US2] 훅이 `shown`을 쓰고, 메시지 때 대기 항목이 없으면 지운다(FR-018). 위치: `peekit_checkit/runtime/host.py`
- [X] T015 [US2] 서버의 `status`, `peekit_action`, `peekit_set_mode`가 세션 값을 쓴다. `set_mode` 설명을 "this session"으로 바꾼다(contracts/session-mode.md). 위치: `peekit_checkit/runtime/server.py`

---

## Phase 5: User Story 3 - 사람이 보는 창만 바탕화면 피킷과 짝이 된다 (P1)

**Goal**: 화면 있는 세션만 짝과 부탁을 다루고, 끝나면 짝을 내려놓는다.

**Independent Test**: `tests/peekit.test.tsx`

- [X] T016 [P] [US3] 시험 작성: 화면 없는 세션은 브리지에 쓰지 않음, 화면이 떨어지면 `at: 0`으로 내려놓음, `session.end`(`clear` 아님) 때 내려놓음, `clear`는 그대로. 위치: `tests/peekit.test.tsx`
- [X] T017 [US3] 바탕화면 틱마다 `$.session.surfaces()`로 화면을 판단하고, 화면이 없으면 짝이었을 때만 내려놓고 멈춘다(FR-007, FR-008). 위치: `hooks/desk.ts`
- [X] T018 [US3] `session.end` 훅을 연결해, `clear`가 아니면 짝을 내려놓고 바탕화면, 중계, 깜빡임, 재시도 타이머를 멈춘다(FR-009). 위치: `hooks/register.tsx`, `hooks/session.ts`, `hooks/desk.ts`

---

## Phase 6: User Story 4 - 피킷 닫기와 자동 띄우기 해제를 따로 고른다 (P2)

**Independent Test**: `tests/test_desktop_pet.py`, 수동 시험

- [X] T019 [US4] 오른쪽 클릭 메뉴를 "말풍선 닫기", "이번만 닫기", "자동으로 띄우지 않기"로 나눈다. 이번만 닫기는 `pet_off.json`을 쓰지 않는다(FR-011). 시험은 `tests/test_desktop_pet.py`. 위치: `desktop/peekit_pet.pyw`

---

## Phase 7: User Story 5 - 같은 판정을 두 번 알리지 않는다 (P2)

**Independent Test**: `tests/test_desktop_pet.py`

- [X] T020 [US5] 알림 판단을 순수 함수로 분리하고, 연결된 상태에서 읽은 판정일 때만 마지막 판정을 바꾼다(FR-012, research R5). 시험: 끊김 뒤 같은 판정, 짝 바뀜 뒤 같은 판정, 다른 판정. 위치: `desktop/peekit_pet.pyw`, `tests/test_desktop_pet.py`

---

## Phase 8: User Story 6 - 서버가 늦게 떠도 저절로 연결된다 (P2)

**Independent Test**: `tests/peekit.test.tsx`

- [X] T021 [US6] 연결 재시도 타이머: 처음 1분 2초, 그 뒤 15초. 약속 번호가 다르면 멈추고, 사람이 누른 연결과 처음으로 되돌리기도 멈춘다. 연결 뒤 상태 읽기가 실패해도 재시도한다(FR-019, FR-020). 위치: `hooks/link.ts`, `hooks/state.ts`
- [X] T022 [US6] 시험 작성: 처음 몇 번 거절하는 서버에 저절로 연결됨, 약속 번호가 다르면 다시 시도하지 않음. 위치: `tests/peekit.test.tsx`

---

## Phase 9: User Story 7 - 세션 모델이 동시에 온 요청에 모두 답한다 (P2)

**Independent Test**: `tests/test_channel.py`

- [X] T023 [P] [US7] 시험 작성: 내준 일감이 있으면 살아 있음, 일감 처리 중 두 번째 요청이 답을 받음, 정말 없으면 바로 실패. 위치: `tests/test_channel.py`
- [X] T024 [US7] 서버에 `taken`을 두고 `alive()`에 반영한다(data-model.md 통로 `LocalChannel.taken`, FR-021). 위치: `peekit_checkit/runtime/channel.py`
- [X] T025 [US7] 플러그인 중계가 일감 요청은 하나씩 보내고, 받은 일감은 동시에 4개까지 따로 처리한다(FR-022). 위치: `hooks/relay.ts`

---

## Phase 10: User Story 8 - 끝난 뒤에 남는 것이 없다 (P3)

**Independent Test**: `tests/test_channel.py`, `tests/test_providers.py`, `tests/peekit.test.tsx`

- [X] T026 [P] [US8] 통로 파일은 토큰이 자기 것일 때만 지우고, 시작할 때 하루보다 오래되었고 포트가 거절하는 파일을 지운다(FR-023, FR-024). 시험 포함. 위치: `peekit_checkit/runtime/channel.py`, `peekit_checkit/runtime/server.py`, `tests/test_channel.py`
- [X] T027 [P] [US8] 서버 버전을 패키지 버전으로 알린다(FR-025). 시험 포함. 위치: `peekit_checkit/runtime/server.py`, `tests/test_channel.py`
- [X] T028 [P] [US8] CLI 제공자의 실행을 `Popen`으로 바꾸고, 시간 초과 때 프로세스 트리를 끝낸다(Windows `taskkill /T /F`, POSIX 프로세스 그룹). 손자 프로세스가 파이프를 쥐어도 5초 안에 오류로 돌아온다(FR-026). 시험 포함. 위치: `peekit_checkit/providers/cli.py`, `tests/test_providers.py`
- [X] T029 [P] [US8] 판정 카드를 최근 100개만 유지한다(data-model.md 플러그인 세션 상태 `cards`, FR-027). 위치: `hooks/session.ts`

---

## Phase 11: Polish & Cross-Cutting

- [X] T030 [P] 기준 spec 갱신: 002(사용하기 세션 단위, `last_check` 대신 세션 표시, 서버 버전), 004(세션 종료, 연결 재시도, 화면 있는 세션만 짝), 005(브리지 위치, 교체, 닫기 메뉴, 중복 알림, 표 갱신), 007(중계 생존 판단과 동시 처리, 통로 파일 지우기). 위치: `specs/002-mcp-server/spec.md`, `specs/004-claude-code-plugin/spec.md`, `specs/005-desktop-pet/spec.md`, `specs/007-llm-provider-choice/spec.md`
- [X] T031 [P] 문서 갱신: `docs/architecture.md`(사용하기 세션 단위, 통로 파일), `README.md`의 사용하기와 바탕화면 피킷 설명
- [X] T032 버전을 0.5.0으로 올리고(`pyproject.toml`, `.claude-plugin/plugin.json`, `uv lock`) `CHANGELOG.md`의 `## 0.5.0 - 2026-12-08`에 적는다
- [X] T033 `uv run pytest -q`, `claude plugin validate .`, 가능하면 `claude plugin test .`를 돌리고 quickstart의 확인 항목을 점검한다

---

## Phase 12: 상태 머신 적용

상태 머신([state-machine.md](state-machine.md))을 먼저 정하고, 표와 코드가 어긋난 곳을 고친다.

- [X] T034 구성 요소마다 상태, 사건, 전이, 불변식을 코드 없이 정한다. 위치: `specs/009-plugin-lifecycle/state-machine.md`
- [X] T035 [US2] 세션 표시 파일(`SessionMarks`)과 `Workspace.join`을 더하고, 서버가 시작 세션 ID와 훅마다 받은 세션 ID로 부른다(state-machine.md 2, FR-013, data-model.md 세션 상태 `Workspace.sessions`, `SessionMarks`). 서버를 다시 띄워도 켜짐이 이어지는 시험 포함. 위치: `peekit_checkit/runtime/state.py`, `peekit_checkit/runtime/workspace.py`, `peekit_checkit/runtime/server.py`, `tests/test_workspace.py`
- [X] T036 [US8] 플러그인 수명 값(`live`)과 `current()`를 두고, 재시도, 상태 읽기 시작, 중계, 짝 틱이 일하기 전에 확인한다. 세션이 끝나면 `rt.stopped`(state-machine.md 1.1, FR-029, data-model.md 플러그인 세션 상태 `live`). 세션이 끝난 뒤 재시도하지 않는 시험 포함. 위치: `types/index.d.ts`, `hooks/state.ts`, `hooks/link.ts`, `hooks/relay.ts`, `hooks/session.ts`, `tests/peekit.test.tsx`
- [X] T037 [US3] 짝 ID를 `live.desk`로 옮기고, 내려놓기를 `state.json`의 `owner`로만 판단한다. 틱이 겹치지 않게 하고, 끝낼 때 도는 틱을 기다린 뒤 내려놓는다(state-machine.md 6, FR-009). 다시 불러온 뒤 내려놓는 시험 포함. 위치: `hooks/desk.ts`, `tests/peekit.test.tsx`
- [X] T038 [US4] 자동 띄우기를 6.1절 조건으로 바꾸고, 피킷의 "이번만 닫기"가 `pet.json`에 `closed`를 쓴다(FR-028). 다시 띄우기, 이번만 닫기, 세션 전 닫기 시험 포함. 위치: `hooks/desk.ts`, `desktop/peekit_pet.pyw`, `tests/peekit.test.tsx`, `tests/test_desktop_pet.py`
- [X] T039 [US1] 피킷 교체를 `replacing.json` 답을 받은 뒤에만 끝내도록 바꾼다(state-machine.md 7, FR-006). 답이 없으면 남는 시험 포함. 위치: `desktop/peekit_pet.pyw`, `tests/test_desktop_pet.py`
- [X] T040 [US8] CLI 실행 중 목록과 `kill_all()`, Windows 작업 개체를 더하고 서버가 끝날 때 부른다(state-machine.md 8, FR-026, data-model.md CLI 자식 프로세스). 서버가 강제로 끝나도 손자까지 끝나는 시험(Windows) 포함. 위치: `peekit_checkit/providers/cli.py`, `peekit_checkit/runtime/server.py`, `tests/test_providers.py`
- [X] T041 기준 spec(002, 004, 005, 007), 문서, `CHANGELOG.md`의 0.5.0을 이 단계에 맞춘다
- [X] T042 `uv run pytest -q`, `claude plugin test .`, `claude plugin validate .`

---

## Dependencies & Execution Order

- Phase 2(T002 위치, T004 원자적 쓰기)는 US1, US3, US5의 플러그인 쪽 작업보다 먼저 한다. T003은 피킷 쪽 작업(T006 이후)보다 먼저 한다.
- US2(서버), US7(통로), US8의 Python 작업은 서로 독립이다.
- US3과 US6은 둘 다 `hooks/` 타이머를 만지므로 T018 뒤에 T021을 한다.
- Polish는 모든 이야기 뒤에 한다.

## Parallel Example

```text
T005(피킷 시험) | T010(서버 시험) | T023(통로 시험) | T028(CLI 제공자)
```

## Implementation Strategy

모두 한 PR로 낸다(사용자 지시: 라이프사이클 관련을 모아 처리). 순서는 P1(US1, US2, US3) → P2 → P3 → Polish이며, 각 이야기 뒤에 `uv run pytest -q`를 돌린다.
