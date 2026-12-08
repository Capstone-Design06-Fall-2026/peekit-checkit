---

description: "세션과 함께 사는 바탕화면 피킷 구현 할 일"
---

# Tasks: 세션과 함께 사는 바탕화면 피킷

**Input**: `specs/012-session-bound-pet/`의 설계 문서

**Prerequisites**: plan.md, spec.md, research.md, state-machine.md, data-model.md, contracts/bridge.md, quickstart.md

**Tests**: 시험을 넣는다. research R10이 피킷 쪽 판단(감시, 교체, 정리, 위치)을 순수 함수로 빼 `tests/test_desktop_pet.py`에서,
플러그인 쪽(박동, 끝 표시, 다시 불러오기, 다시 띄우기)을 `tests/peekit.test.tsx`에서 시험하라고 정했다. 각 이야기에서 시험을 먼저 쓰고
실패하는 것을 본 뒤 구현한다.

**Organization**: 사용자 이야기별로 묶는다. 피킷이 뜨는 최소 경로(인자, 주인별 파일, 잠금, 피킷 신호, 처음 띄우기)는 모든 이야기가
쓰므로 Phase 2에 둔다.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 다른 파일이고 끝나지 않은 일에 기대지 않아 함께 할 수 있음
- **[Story]**: 이 일이 속한 사용자 이야기(US1~US6)
- 고칠 파일 경로를 적는다. 상태 전이는 `state-machine.md`의 절 번호, 값의 제약은 `data-model.md`의 `항목.값`으로 가리킨다.

## Path Conventions

- 플러그인: `hooks/`, `types/`
- 바탕화면 피킷: `desktop/peekit_pet.pyw` (표준 라이브러리만)
- 시험: `tests/`
- 기준 문서: `specs/004-*`, `specs/005-*`, `specs/009-*`

---

## Phase 1: Setup (시험 준비)

**Purpose**: 이후 모든 이야기의 시험이 쓰는 가짜 주인과 흉내 도구

- [X] T001 [P] 가짜 주인 `tests/fake_owner.py`를 만든다. 창 ID를 하나 정하고 0.5초마다 `lease.<d>.json`의 `seq`를 올려 쓴다(임시 파일 뒤 이름 바꾸기). 피킷을 `--owner <d> --owner-pid <자기 pid>`로 띄우고 피킷 프로세스가 끝나는 시간을 잰다. 옵션은 quickstart 2절대로 `--rounds N`, `--kill`, `--no-watch`, `--end`, `--end-race`, `--stall`, `--kill-before-start`. 결과로 회차별 끝난 시간, 최댓값, 남은 `peekit_pet` 프로세스 수를 출력한다. 브리지 폴더는 `--bridge`로 바꿀 수 있게 하고, 기본값은 임시 폴더다.
- [X] T002 [P] `tests/peekit.test.tsx`의 `fakeDesk`를 넓힌다. `$.process.hookEnv()`가 `CLAUDE_PID`(그리고 WSL이면 `WSL_DISTRO_NAME`)를 주고, WSL에서 `/proc/<pid>/stat` 읽기에 정해 둔 값을 주며, 띄우기 명령의 인자를 기록하고, 파일 이름을 `<이름>.<d>.json` 형태로 다루게 한다. 시계를 앞으로 돌려 박동 타이머와 바탕화면 틱을 몰 수 있게 한다.

---

## Phase 2: Foundational (모든 이야기가 쓰는 최소 경로)

**Purpose**: 0.5.x의 단일 피킷 구조를 걷어 내고, 주인 하나에 묶인 피킷이 뜰 수 있게 한다.

**⚠️ CRITICAL**: 이 단계가 끝나야 사용자 이야기를 시작할 수 있다.

- [X] T003 [P] `types/index.d.ts`의 `Live`를 바꾼다. `data-model.md` `Live.bridge`, `Live.script`, `Live.pid`, `Live.pidStart`, `Live.distro`, `Live.deskClosed`를 더하고 `Live.since`, `Live.active`를 없앤다.
- [X] T004 `hooks/state.ts`의 `Live` 기본값(33행, 94~101행)을 T003에 맞춘다. 0.5.x의 `$.state`에 없는 값은 빈 글이나 거짓으로 읽는다(`data-model.md` `Live` 검증의 네 번째 줄). `Live.desk`는 그대로 영문 소문자와 숫자 8자다(`data-model.md` `Live.desk`).
- [X] T005 [P] `desktop/peekit_pet.pyw`에 인자 해석 함수를 만든다. `--owner <d>`, `--owner-pid <pid>`, `--owner-wsl <배포판>:<pid>:<시작 값>`, `--auto`, `--pos <x>,<y>`, `--replace <옛 pid>`, `--cleanup`(contracts/bridge.md "피킷을 띄우는 인자"). `--owner`가 없거나 `d`가 8자 영문 소문자·숫자가 아니면 로그를 남기고 창 없이 끝난다(state-machine.md 3절 첫 표 두 번째 행). 이 함수의 시험을 `tests/test_desktop_pet.py`에 쓴다.
- [X] T006 `desktop/peekit_pet.pyw`에 주인별 파일 경로(`lease`, `win`, `sprites`, `pet`, `request`, `replacing`에 `.<d>.json`)를 돌려주는 함수를 만들고, 피킷이 읽고 쓰는 파일을 모두 이것으로 바꾼다. `pet.log` 줄마다 주인 `d`를 붙인다(contracts/bridge.md "함께 쓰는 파일").
- [X] T007 `desktop/peekit_pet.pyw`의 `single_instance`를 주인별 잠금으로 바꾼다. mutex 이름은 `PeekItPet.<d>`이고, 못 얻으면 끝난다. 교체(`--replace`)일 때만 10초까지 기다린다. 얻은 뒤에는 `PeekItDesktopPet` 핸들을 열어 끝날 때까지 쥔다(실행 판단에는 쓰지 않는다). 잠금을 쥐었는지를 `data-model.md` `Pet.잠금을 쥔 적 있음`으로 기록한다(state-machine.md 3절 잠금 행, contracts/bridge.md "이름 있는 mutex").
- [X] T008 `desktop/peekit_pet.pyw`의 `beat`를 피킷 신호로 바꾼다. 잠금을 쥔 피킷만 1초마다 `pet.<d>.json`에 `{seq, pid, v, x, y}`를 쓴다(`data-model.md` `Pet` 아래 "피킷 신호"). 0.5.x의 `pet.json` 쓰기는 없앤다.
- [X] T009 `hooks/desk.ts`의 바탕화면 틱을 주인별 파일로 바꾼다. `win.<d>.json`, `sprites.<d>.json`, `pet.<d>.json`을 쓰고 읽는다. `pet.<d>.json`의 `seq`가 바뀌면 "피킷을 본 때"를 M의 시계로 지금으로, "마지막 자리"를 그 `x`, `y`로 둔다(state-machine.md 2절 2번 첫 줄). `petAlive`, `shouldLaunch`를 "피킷을 본 때가 3초 안"과 2.1의 "처음 띄움" 행(공통 조건 가운데 `pet_off.json`, 막힘, 횟수)으로 바꾼다. 읽기에 실패한 틱에서는 띄우기 판단을 하지 않는다.
- [X] T010 `hooks/desk.ts`의 `startCommand`, `launchDesk`가 `--owner <d>`를 넘기게 바꾼다. 이 단계에서는 주인 프로세스 인자 없이 띄워도 된다(US1에서 더함). 띄우는 방식(PowerShell `Start-Process`, `uvw` 또는 숨긴 `uv`)은 그대로 둔다.

**Checkpoint**: 새 플러그인이 세션마다 `--owner`를 단 피킷을 띄우고, 피킷은 자기 주인 파일만 읽는다. 아직 수명은 묶이지 않았다.

---

## Phase 3: User Story 1 - 세션을 닫으면 피킷도 사라진다 (Priority: P1) 🎯 MVP

**Goal**: 정상 종료, 창 X, 강제 종료, WSL 정지, 플러그인 끄기, 화면 떨어짐 가운데 어느 경로로 끝나도 피킷이 2초(알림 있음) 또는 5초(알림 없음) 안에 사라진다.

**Independent Test**: quickstart 2절(`fake_owner.py --kill`, `--no-watch`, `--end`, `--end-race`, `--kill-before-start`)과 3절 표의 경로를 Windows와 WSL에서 하나씩 한다.

### Tests for User Story 1 ⚠️

- [X] T011 [P] [US1] `tests/test_desktop_pet.py`에 감시 객체(시계 주입) 시험을 쓴다. 끝 표시 `end: true`는 확인된 끝, 박동 파일이 연달아 두 번 없음은 확인된 끝, 한 번 없음과 읽기 실패는 아무것도 바꾸지 않음, 공유 위반 네 번 뒤에도 끝나지 않음, 시작할 때 있던 `seq`는 기준값(죽은 주인이 남긴 파일로는 창을 보이지 않고 3초 뒤 끝남), W가 `NONE`이면 3초 정지로 추정된 끝(state-machine.md 3.1).
- [X] T012 [P] [US1] `tests/test_desktop_pet.py`에 WSL 감시 시험을 쓴다. `/proc/<pid>/stat`의 시작 값(22번째, 이름 괄호 뒤로 셈)을 이름에 빈칸과 괄호가 든 경우까지 읽는 함수, 감시 셸 글이 `sh`에서 `alive` 다음 `gone`을 내는지(`sh`가 없는 OS에서는 건너뜀). Windows에서만 도는 시험으로 가짜 주인 프로세스를 띄워 핸들 신호와 "이미 신호됨"을 확인한다(research R10 둘째 줄).
- [X] T013 [P] [US1] `tests/peekit.test.tsx`에 박동 시험을 쓴다. 첫 `session.start`에서 `CLAUDE_PID`를 `live.pid`에 적음(WSL이면 `live.pidStart`, `live.distro`도), 0.5초마다 `seq`가 커짐, `session.end`(`prompt_input_exit`, `unload`)에서 200ms 안에 `end: true`를 쓰고 못 쓰면 지움, 끝 표시 뒤에 끝난 박동 쓰기가 끝 표시를 다시 씀, 화면이 모두 떨어지면 끝 표시를 쓰고 `QUIET`, 띄우는 인자에 `--owner-pid` 또는 `--owner-wsl`이 들어감(state-machine.md 1절).

### Implementation for User Story 1

- [X] T014 [US1] `desktop/peekit_pet.pyw`에 감시 객체를 만든다. `data-model.md` `Pet.감시 값`(`seen`, `last`, `tick`, `missing`, `forgiven`)을 들고, state-machine.md 3.1의 1, 2, 4번(W 결과, 박동 파일 읽기, 박동 만료)을 한 번 도는 메서드가 "계속", "새 박동을 봄", "확인된 끝", "추정된 끝"을 돌려준다. tkinter 없이 부를 수 있어야 한다. 3번(절전 유예)과 60초 만료는 US2에서 더한다.
- [X] T015 [US1] `desktop/peekit_pet.pyw`에 Windows 주인 감시를 만든다. `ctypes`로 `OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION)`, `WaitForSingleObject`, `GetProcessTimes`를 쓴다. 상태 `NONE`, `STARTING_W`, `WATCHING`(`data-model.md` `Pet.주인 감시 W`)과 state-machine.md 3.2의 Windows 행(이미 신호됨이면 주인 없음, 시작 시각이 피킷 시작보다 1초 넘게 앞서야 `WATCHING`, 아니면 `NONE`)을 따른다.
- [X] T016 [US1] `desktop/peekit_pet.pyw`에 WSL 주인 감시를 만든다. 창 없는 `wsl.exe -d <배포판> -e sh -c <감시 셸>`(CREATE_NO_WINDOW)을 띄우고 읽기 스레드가 `alive`, `gone`을 받는다. 3초 안에 응답이 없거나 띄우지 못하면 감시기를 끝내고 `NONE`. 감시 셸은 시작 값을 처음 확인해 `alive`를 내고 0.5초마다 확인하다 다르거나 없으면 `gone`을 낸다(state-machine.md 3.2 WSL 행, contracts/bridge.md `--owner-wsl`, research F10).
- [X] T017 [US1] `desktop/peekit_pet.pyw`에 감시 스레드와 시작 관문을 만든다. tkinter 메인 루프와 떨어진 스레드가 250ms마다 T014를 부른다(research R3). `STARTING`에서는 새 박동을 본 뒤 W를 시작하고, W가 `WATCHING`이나 `NONE`이 된 뒤에만 잠금(T007)으로 넘어가 창을 보인다. 시작 뒤 3초 안에 새 박동을 못 보거나 W가 주인 없음을 알리면 창 없이 끝난다(state-machine.md 3절 `STARTING` 행, 3.5 D2).
- [X] T018 [US1] `desktop/peekit_pet.pyw`에 끝내기 절차를 만든다. 잠금을 쥔 피킷은 `pet.<d>.json`에 `{exit: owner|lease, x, y}`를 쓰고 `request.<d>.json`을 지운다. 잠금을 쥔 적 없는 피킷은 주인별 파일을 바꾸지 않는다(D6). 그다음 W(핸들, 감시기)를 끝내고 메인 루프에 닫기를 부탁하며, 1초 안에 끝나지 않으면 감시 스레드가 `os._exit`로 끝낸다(state-machine.md 3절 `EXIT` 아래 문단).
- [X] T019 [US1] `hooks/desk.ts`에 박동을 만든다. 상태 `QUIET`, `BEATING`, `ENDED`와 0.5초 타이머(바탕화면 틱과 따로, 앞 박동이 끝나지 않았으면 건너뜀). `seq`는 `max(파일의 seq, 0) + 1`부터 쓰고 임시 파일 뒤 이름 바꾸기로 쓴다(`data-model.md` `Lease.seq`). 이름을 바꾼 직후 `ENDED`이면 끝 표시를 다시 쓴다(`data-model.md` `Lease.end`). 지금 M이 아니면 쓰지 않는다(state-machine.md 1절 표, B1~B3).
- [X] T020 [US1] `hooks/session.ts`의 `startSession`이 다른 일을 기다리기 전에 박동을 먼저 걸게 한다(plan 위험 표의 F9 행). 같은 곳에서 `live.pid`가 비었으면 `$.process.hookEnv()`의 `CLAUDE_PID`를 적고, WSL이면 `/proc/<pid>/stat`의 시작 값과 `WSL_DISTRO_NAME`을 적는다(`data-model.md` `Live.pid`, `Live.pidStart`, `Live.distro`). 값을 얻지 못하면 비워 둔다.
- [X] T021 [US1] `hooks/desk.ts`의 `stopDesk`와 `hooks/session.ts`의 `endSession`을 바꾼다. `session.end`(`clear`, `resume` 제외, `unload` 포함)에서 박동을 `ENDED`로 두고 타이머를 멈추며, 200ms 안에서 `{seq, end: true}`를 한 번 쓰고 못 쓰면 지운다. 창 파일과 `sprites.<d>.json`도 지운다(state-machine.md 1절 `session.end` 행, contracts/bridge.md "정리" 첫 줄).
- [X] T022 [US1] `hooks/desk.ts`의 박동 타이머에서 화면이 모두 떨어지면 끝 표시를 쓰고(실패하면 지움) 창 파일을 지운 뒤 `QUIET`로 간다(state-machine.md 1절 화면 없음 행).
- [X] T023 [US1] `hooks/desk.ts`의 `startCommand`, `launchDesk`가 `live.pid`가 있으면 네이티브 Windows는 `--owner-pid <pid>`, WSL은 `--owner-wsl <distro>:<pid>:<pidStart>`를 넘기게 한다. 띄우기 전에 박동이 `BEATING`이 아니면 먼저 한 번 쓴다(state-machine.md 2.1 마지막 문단).

**Checkpoint**: quickstart 2절 `--kill` 20번 모두 2초 안, `--no-watch` 5초 안, `--kill-before-start` 창 없음. quickstart 3절 표를 Windows와 WSL에서 한 번씩 통과.

---

## Phase 4: User Story 2 - 세션이 살아 있는 동안에는 피킷도 살아 있다 (Priority: P1)

**Goal**: `/clear`, `/resume`, 다시 불러오기, 10분 바쁨, MCP 재시작, 절전, WSL 감시기 끊김에도 살아 있는 세션의 피킷이 끝나지 않는다.

**Independent Test**: quickstart 4절 표(1~7)와 2절 `--stall`.

### Tests for User Story 2 ⚠️

- [X] T024 [P] [US2] `tests/test_desktop_pet.py`에 시험을 쓴다. 절전 유예는 같은 `seq`에 한 번만(감시 루프가 1.5초 넘게 멈춘 경우를 시계로 흉내), W가 `WATCHING`이면 박동이 10초 멈춰도 끝나지 않고 60초에 추정된 끝, `RECHECK`에서 배포판이 돌지 않으면 주인 없음, 돌면 감시기를 세 번까지 다시 띄우고 그 뒤 `NONE`, 목록을 못 읽으면 `NONE`(state-machine.md 3.1의 3·4, 3.2 `RECHECK` 행).
- [X] T025 [P] [US2] `tests/peekit.test.tsx`에 시험을 쓴다. `live.bridge`가 있는 상태로 다시 불러오면 새 M이 브리지를 다시 찾지 않고(PowerShell을 부르지 않음) 바로 박동을 이어 씀, `session.end`(`clear`, `resume`)는 끝 표시를 쓰지 않고 박동이 이어짐, `$.state`가 비었을 때 `live`를 다시 적음(state-machine.md 1절).

### Implementation for User Story 2

- [X] T026 [US2] `desktop/peekit_pet.pyw`의 감시 객체(T014)에 절전 유예(지금 − `tick` > 1.5초이고 `forgiven` ≠ `last`이면 `seen` = 지금, `forgiven` = `last`)와 W 상태별 만료(`NONE` 3초, `WATCHING`·`RECHECK` 60초)를 더한다(state-machine.md 3.1의 3, 4).
- [X] T027 [US2] `desktop/peekit_pet.pyw`의 WSL 감시(T016)에 `RECHECK`를 더한다. 감시 셸이 `gone` 없이 끝나면 `seen` = 지금으로 두고 `wsl.exe --list --running --quiet`(UTF-16 출력, research F10)를 부른다. 배포판이 없으면 주인 없음, 있으면 다시 띄운 횟수가 3보다 적을 때 감시기를 바로 다시 띄우고, 아니면 `NONE`(state-machine.md 3.2, `data-model.md` `Pet.주인 감시 W`).
- [X] T028 [US2] `hooks/desk.ts`에서 `session.start`가 `live.bridge`가 있고 화면이 있으면 브리지를 다시 찾지 않고 바로 `BEATING`이 되게 한다. `QUIET`에서 바탕화면 틱이 브리지를 찾으면 `live.bridge`, `live.script`를 적고 `BEATING`이 된다(`data-model.md` `Live.bridge`, `Live.script`, state-machine.md 1절 적재 행과 `QUIET` 행).

**Checkpoint**: quickstart 4절 1~7 모두 피킷 그대로, `pet.log`에 새 `start` 없음. `fake_owner.py --stall`에서 피킷이 끝나지 않음.

---

## Phase 5: User Story 3 - 세션마다 자기 피킷을 본다 (Priority: P1)

**Goal**: 세션마다 피킷이 하나씩 뜨고, 피킷 아래에 작업 폴더 이름이 붙으며, 각 피킷은 자기 세션의 상태와 부탁만 다룬다.

**Independent Test**: quickstart 5절 1~3, 6.

### Tests for User Story 3 ⚠️

- [X] T029 [P] [US3] `tests/test_desktop_pet.py`에 시험을 쓴다. 이름표 글을 주어진 폭에 맞게 말줄임으로 줄이는 함수, 같은 주인의 두 번째 피킷은 잠금을 못 얻고 주인별 파일을 바꾸지 않고 끝남(D4, D6), 부탁은 `request.<d>.json`에만 쓰고 주인 창 파일의 `handled`가 그 `id`이거나 2분이 지나면 지움.
- [X] T030 [P] [US3] `tests/peekit.test.tsx`에 시험을 쓴다. `win.<d>.json`에 `name`, `folder`가 있고 `active`가 없음, `request.<d>.json`의 새 `id`를 한 번만 처리하고 `handled`로 알림, 화면 없는 실행과 휴대폰만 붙은 세션은 브리지에 아무것도 쓰지 않음, 짝이 없을 때 VS Code를 여는 길이 없음.

### Implementation for User Story 3

- [X] T031 [US3] `hooks/desk.ts`의 `deskTick`에서 짝과 `active`, `since`를 쓰는 코드를 없애고, 창 파일에 `name`(작업 폴더의 마지막 이름), `folder`(작업 폴더 전체 경로)를 더한다(`data-model.md` `Window.name`, `Window.folder`, `Window.at`). `takeRequest`가 `request.<d>.json`만 읽게 한다(state-machine.md 2절 5번).
- [X] T032 [US3] `desktop/peekit_pet.pyw`에서 `live_windows`, `pick_owner`, `request_next`의 짝 처리, `open_claude`, `opening` 말풍선을 없애고(`data-model.md` "없애는 값"), 피킷이 `win.<d>.json`과 `sprites.<d>.json`만 읽고 부탁을 `request.<d>.json`에 쓰게 한다(contracts/bridge.md "주인별 파일"). 짝이 없을 때의 "예" 처리를 없앤다(FR-009).
- [X] T033 [US3] `desktop/peekit_pet.pyw`에 이름표를 그린다. 창 파일의 `name`을 피킷 그림 바로 아래 가운데에, 피킷과 같은 글꼴(Jua, 없으면 Malgun Gothic) 작은 크기로, 게이지와 같은 갈색 테두리의 크림색 알약 위에 그린다. 폭을 넘으면 T029의 말줄임 함수를 쓴다. 창 높이와 클릭 판정(`hit`)이 이름표를 덮지 않게 맞춘다(research R8 셋째 줄, FR-010).

**Checkpoint**: 작업 폴더가 다른 세션 셋에서 피킷 셋, 이름표가 각자 맞고, 판정과 "예"가 자기 세션에만 닿는다.

---

## Phase 6: User Story 4 - 띄우고, 옮기고, 닫는다 (Priority: P2)

**Goal**: 자동 띄우기, 작업 폴더별 위치, 세션 단위 "이번만 닫기", 모든 세션의 "자동으로 띄우지 않기", 사람이 닫지 않았는데 끝난 피킷의 즉시 다시 띄우기.

**Independent Test**: quickstart 5절 4~5, 6절 1~3.

### Tests for User Story 4 ⚠️

- [X] T034 [P] [US4] `tests/test_desktop_pet.py`에 시험을 쓴다. 위치 열쇠(작업 폴더 경로를 소문자로, `\`를 `/`로 바꾼 것의 SHA-1 앞 16자, `data-model.md` "함께 쓰는 값"의 위치 기억), 처음 자리 고르기(`--pos` > `pos/<열쇠>.json` > `pet_pos.json` > 오른쪽 아래, 화면 밖이면 기본 자리, state-machine.md 3.3), 닫기 표시를 쓰지 못하면 닫지 않음.
- [X] T035 [P] [US4] `tests/peekit.test.tsx`에 시험을 쓴다. `exit: closed`를 읽으면 `live.deskClosed`가 참이 되고 다시 불러오기와 `/clear` 뒤에도 띄우지 않음, 사람이 띄우면 풀림, `exit: off`는 아무것도 안 함, `exit: owner|lease`를 읽으면 다음 틱에 `--pos <x>,<y>`로 바로 띄움, 피킷 신호가 3초 멈추면 마지막 자리로 바로 띄움, 띄웠는데 뜨지 않으면 60초 간격, 연달아 세 번까지, uv가 없거나 지원하지 않는 OS면 막힘, 처리한 `pet.<d>.json`은 지움(state-machine.md 2.1, 3.4).

### Implementation for User Story 4

- [X] T036 [US4] `desktop/peekit_pet.pyw`의 메뉴 동작을 바꾼다. "이번만 닫기"는 `pet.<d>.json`에 `exit: closed`를 쓴 뒤 끝나고, "자동으로 띄우지 않기"는 `pet_off.json`에 `off: true`를 쓴 뒤 `exit: off`로 끝난다. 쓰지 못하면 닫지 않는다. 교체 중이면 새 피킷을 끝낸다(state-machine.md 3절 `RUNNING` 닫기 행, `data-model.md` `Pet` 아래 끝난 기록의 `exit`).
- [X] T037 [US4] `hooks/desk.ts`의 바탕화면 틱에서 끝난 기록을 처리한다. `closed`면 `live.deskClosed = true`, `owner`·`lease`면 2.1의 "사람이 닫지 않았는데 끝남"으로 표시하고, 처리한 뒤 `pet.<d>.json`을 지운다(`data-model.md` `Live.deskClosed`, state-machine.md 3.4).
- [X] T038 [US4] `hooks/desk.ts`의 띄우기 판단을 state-machine.md 2.1의 세 행으로 맞춘다. 공통 조건에 `live.deskClosed`를 더하고, "사람이 닫지 않았는데 끝남"은 `--pos <마지막 자리>`로 다음 틱에 바로 띄우며, "띄웠는데 뜨지 않음"만 60초 간격을 둔다. 피킷이 살아 있으면 연달아 띄운 횟수를 0으로 돌린다.
- [X] T039 [US4] `hooks/desk.ts`의 `openDesk`, `toggleDeskAuto`, `writeOff`를 바꾼다. 사람이 띄우면 `pet_off.json`을 `off: false`로, `live.deskClosed`를 거짓으로 두고 `--owner d`와 주인 프로세스 인자로 띄운다. 이미 그 세션의 피킷이 살아 있으면 하나 더 띄우지 않는다(state-machine.md 2.1 사람이 띄움 문단, FR-014).
- [X] T040 [US4] `desktop/peekit_pet.pyw`의 위치를 바꾼다. 처음 자리는 T034의 고르기 함수로 정하고, 사람이 끌어 놓으면(`on_release`) `pos/<열쇠>.json`에 `{x, y, h}`를 쓴다. 떠 있는 동안은 다른 피킷이 위치 기억을 바꿔도 움직이지 않는다. `pet_pos.json`은 읽기만 한다(state-machine.md 3.3, `data-model.md` "함께 쓰는 값"의 위치 기억과 이전 설계 위치).

**Checkpoint**: quickstart 6절 1~3. 피킷만 강제로 끝내면 4초 안에 같은 자리로 다시 뜬다.

---

## Phase 7: User Story 5 - 업데이트하면 그 세션의 피킷만 새 버전이 된다 (Priority: P2)

**Goal**: 주인 플러그인의 버전이 피킷과 다르면 그 세션의 피킷만 같은 자리에서 바꾸고, 바뀌는 동안 그 세션의 피킷은 많아야 하나만 보인다.

**Independent Test**: quickstart 4절 6, 5절 4.

### Tests for User Story 5 ⚠️

- [X] T041 [P] [US5] `tests/test_desktop_pet.py`에 시험을 쓴다. 교체 판단은 주인 창 파일의 `plugin.version`이 자기 버전과 다르면(높든 낮든) 참이고, 시도한 버전과 스크립트가 없는 경우는 거짓(`data-model.md` `Window.plugin`, `Pet.시도한 버전`), 교체 인자에 `--owner`, 주인 프로세스 인자, `--replace <자기 pid>`, `--pos <x>,<y>`가 들어감, `replacing.<d>.json`의 `for`가 자기 pid일 때만 답으로 봄, 실패한 교체 후보는 자기 `pid`가 적힌 `replacing.<d>.json`만 지움.

### Implementation for User Story 5

- [X] T042 [US5] `desktop/peekit_pet.pyw`의 `maybe_replace`, `check_replace`를 바꾼다. `RUNNING`에서 버전이 다르면 그 `plugin.script`를 교체 인자로 띄우고 `REPLACING`으로 간다. `replacing.<d>.json`의 `for`가 자기 pid면 `exit: replaced`로 끝나고, 10초 안에 답이 없으면 새 피킷을 끝내고 그 버전을 다시 시도하지 않는다(state-machine.md 3절 `RUNNING`·`REPLACING` 행, research R5).
- [X] T043 [US5] `desktop/peekit_pet.pyw`에 교체로 뜬 새 피킷의 `HIDDEN`을 만든다. 새 박동과 W 확인(T017)을 마친 뒤 창을 숨긴 채 만들고 `replacing.<d>.json` = `{pid, for}`를 쓴 다음 주인별 잠금을 10초까지 기다린다. 잠금을 얻으면 `--pos` 자리에 창을 보인다. 못 얻으면 D6대로 끝난다(state-machine.md 3절 `HIDDEN` 행, 3.5 D4).

**Checkpoint**: 다른 버전으로 다시 읽은 세션만 같은 자리에 새 버전 피킷 하나, 다른 세션의 피킷은 그대로다.

---

## Phase 8: User Story 6 - 이전 설계에서 넘어온다 (Priority: P3)

**Goal**: 0.5.x의 단일 피킷을 끝내고 다시 뜨지 못하게 하며, 꺼짐 설정과 위치를 잇는다.

**Independent Test**: quickstart 7절 1~4.

### Tests for User Story 6 ⚠️

- [X] T044 [P] [US6] `tests/test_desktop_pet.py`에 시험을 쓴다. 이전 피킷 pid 찾기는 `at`이 10초 안이고 `closed`도 `legacy`도 아닌 기록만 고름(브리지의 `pet.json`과 옛 `.peekit-desktop/pet.json`), `--cleanup`은 창을 만들지 않고 주인별 파일을 건드리지 않음(state-machine.md 4절).
- [X] T045 [P] [US6] `tests/peekit.test.tsx`에 시험을 쓴다. 박동을 쓰는 동안 5초마다 브리지의 `pet.json`에 `{closed: true, legacy: true, at}`를 씀, 0.5.x 피킷이 떠 있으면(`at`이 10초 안, 표시가 아님) 이 M에서 처음 보았을 때 `--cleanup`을 한 번 띄우고 표시는 쓰지 않음(state-machine.md 2.2).

### Implementation for User Story 6

- [X] T046 [US6] `desktop/peekit_pet.pyw`의 시작 절차를 state-machine.md 4절에 맞춘다. 0.5.x 피킷 기록을 찾아 `end_pet`으로 끝내고(Python 프로세스이고 기록보다 먼저 시작했을 때만), `migrated.json`이 없으면 `pet_off.json`, `pet_pos.json`을 한 번 옮긴다. `--cleanup`이면 이것만 하고 끝난다.
- [X] T047 [US6] `hooks/desk.ts`에 이전 설계 정리를 만든다. 바탕화면 틱에서 5초마다 브리지의 `pet.json`을 읽어 2.2 표대로 `--cleanup`을 띄우거나 이전 설계 표시를 쓴다(`data-model.md` "함께 쓰는 값"의 이전 설계 표시). `--cleanup`은 꺼짐 설정이나 `live.deskClosed`와 상관없이 띄운다(research R6 4번).

**Checkpoint**: 0.5.2 피킷이 떠 있는 상태에서 새 버전 세션을 시작하면 5초 안에 사라지고, 1분 뒤에도 다시 나타나지 않는다.

---

## Phase 9: Polish & Cross-Cutting Concerns

- [X] T048 `desktop/peekit_pet.pyw`에 남은 파일 정리를 만들고 `tests/test_desktop_pet.py`에 시험을 쓴다. 시작할 때와 10분마다, 마지막으로 바뀐 지 1시간이 넘은 `lease.*`, `win.*`, `sprites.*`, `pet.*`, `request.*`, `replacing.*`, `*.tmp`를 지운다. 자기 `<d>`의 파일과, mutex `PeekItPet.<d>`가 있는 `<d>`의 파일은 지우지 않는다. 잠금을 쥐지 않은 피킷과 `--cleanup`은 정리하지 않는다(contracts/bridge.md "정리", research R9).
- [X] T049 [P] `specs/009-plugin-lifecycle/state-machine.md`의 6, 7, 9절을 012 `state-machine.md`의 1~6절 내용으로 바꾸고, 012 파일 머리에 "009로 옮김, 설계 기록"이라고 적는다(FR-006, FR-021).
- [X] T050 [P] `specs/009-plugin-lifecycle/spec.md`의 US1, US3, US4와 `specs/009-plugin-lifecycle/contracts/bridge.md`에 012가 대신한다고 적고, 짝·단일 피킷·세션과 따로 사는 수명 문장을 고친다(FR-021).
- [X] T051 [P] `specs/005-desktop-pet/spec.md`의 개요 표, FR-004, FR-006, FR-007, US2의 짝 없는 부탁, US3, US4를 세션마다 하나·세션과 함께 끝남·이름표·세션 단위 닫기로 고친다(FR-021).
- [X] T052 [P] `specs/004-claude-code-plugin/spec.md`의 FR-010과 세션 종료 시나리오를 "세션이 끝나면 그 세션의 바탕화면 피킷도 끝난다"로 고친다(FR-021).
- [X] T053 [P] `README.md`와 `docs/` 아래 사용자 문서에서 바탕화면 피킷을 "하나", "짝", "세션이 끝나도 남음"으로 설명한 곳을 찾아 고친다. 없으면 건너뛴다.
- [X] T054 버전을 0.6.0으로 올린다. `pyproject.toml`과 `.claude-plugin/plugin.json`의 `version`을 같은 값으로 바꾸고 `uv lock`으로 `uv.lock`을 맞춘다. main의 버전이 그보다 높아졌으면 그보다 높게 올린다(AGENTS.md).
- [X] T055 `CHANGELOG.md`에 `## 0.6.0 - <날짜>`를 만들고 사용자에게 보이는 변경을 적는다. 세션마다 피킷 하나와 이름표, 세션이 끝나면 함께 끝남(경로와 시간), "이번만 닫기"가 세션 단위로 바뀜, 짝 고르기와 짝 없을 때 VS Code 열기 없앰, 0.5.x 피킷 정리.
- [X] T056 `uv run pytest`(`tests/`, CI와 같음)와 `claude plugin test .`(`tests/peekit.test.tsx`)를 돌려 모두 통과하는지 본다.
- [ ] T057 quickstart 0~7절을 Windows와 WSL에서 한다. 2절과 3절은 경로마다 20번(SC-001), 4절 2·6은 `pet.log`의 가장 긴 박동 틈이 2.5초를 넘지 않는지 본다. 결과를 012 `research.md`에 날짜와 함께 남기고, 어긋나면 spec과 state-machine을 먼저 고친다.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: 바로 시작한다.
- **Foundational (Phase 2)**: Setup 뒤. 모든 이야기를 막는다.
- **US1 (Phase 3)**: Phase 2 뒤. MVP다.
- **US2 (Phase 4)**: US1의 감시 객체(T014)와 WSL 감시(T016), 박동(T019)을 넓히므로 US1 뒤.
- **US3 (Phase 5)**: Phase 2 뒤. US1과 따로 할 수 있다.
- **US4 (Phase 6)**: 끝난 기록(T018)과 박동(T019)을 쓰므로 US1 뒤. US3과는 따로다.
- **US5 (Phase 7)**: 새 피킷의 시작 관문(T017)을 쓰므로 US1 뒤.
- **US6 (Phase 8)**: Phase 2 뒤. 다른 이야기와 따로다.
- **Polish (Phase 9)**: 원하는 이야기를 모두 끝낸 뒤. 기준 문서(T049~T052)는 구현이 spec과 같은 말을 하는 것을 확인한 뒤 고친다.

### User Story Dependencies

- **US1 (P1)**: Phase 2만 기댄다.
- **US2 (P1)**: US1에 기댄다(같은 감시 객체와 박동을 넓힘).
- **US3 (P1)**: Phase 2만 기댄다.
- **US4 (P2)**: US1에 기댄다(끝난 기록, 박동).
- **US5 (P2)**: US1에 기댄다(시작 관문).
- **US6 (P3)**: Phase 2만 기댄다.

### Within Each User Story

- 시험을 먼저 쓰고 실패하는 것을 본다.
- 피킷 쪽 순수 함수와 감시 객체 → 스레드와 창 연결 → 플러그인 쪽 순서로 한다.
- `desktop/peekit_pet.pyw`와 `hooks/desk.ts`는 각각 한 파일이라, 같은 파일을 고치는 일은 차례로 한다.

### Parallel Opportunities

- T001과 T002는 함께 할 수 있다.
- Phase 2의 T003·T005는 함께, T004는 T003 뒤.
- 각 이야기의 시험 둘(`tests/test_desktop_pet.py`, `tests/peekit.test.tsx`)은 함께 쓸 수 있다.
- Phase 2 뒤 US1, US3, US6은 파일이 겹치는 곳(`peekit_pet.pyw`, `desk.ts`)만 차례로 맞추면 함께 진행할 수 있다.
- Polish의 기준 문서 고치기(T049~T053)는 서로 다른 파일이라 함께 할 수 있다.

---

## Parallel Example: User Story 1

```bash
# 시험 셋을 함께 쓴다
Task: "감시 객체 시험 in tests/test_desktop_pet.py (T011)"
Task: "박동 시험 in tests/peekit.test.tsx (T013)"

# 피킷 쪽과 플러그인 쪽은 파일이 달라 함께 할 수 있다
Task: "감시 객체 in desktop/peekit_pet.pyw (T014)"
Task: "박동 in hooks/desk.ts (T019)"
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Phase 1: Setup
2. Phase 2: Foundational
3. Phase 3: US1
4. **멈추고 확인**: quickstart 2절과 3절. 사용자가 본 "세션을 닫아도 남는 피킷"이 여기서 고쳐진다.
5. US1만으로는 살아 있는 세션의 피킷이 잘못 끝날 수 있으므로(절전, WSL 감시기 끊김) US2까지 끝낸 뒤 내보낸다.

### Incremental Delivery

1. Setup + Foundational → 세션마다 `--owner` 피킷
2. US1 + US2 → 수명이 세션과 같아짐(내보낼 수 있는 첫 묶음)
3. US3 → 이름표와 세션별 상태
4. US4 → 닫기와 위치, 다시 띄우기
5. US5 → 세션별 버전 교체
6. US6 → 0.5.x 정리
7. Polish → 기준 문서, 0.6.0, 수동 시험

이 레포는 PR마다 버전을 올리므로, 하나의 PR로 낼지 묶음마다 낼지는 내보낼 때 정한다. 묶음마다 내면 그 PR에서 T054, T055와 그 묶음에 해당하는 기준 문서를 함께 고친다.

---

## Notes

- [P]는 다른 파일이고 끝나지 않은 일에 기대지 않는 일이다.
- 피킷은 표준 라이브러리만 쓴다. 두 프로세스는 서로의 시각을 견주지 않는다(contracts/bridge.md 공통 규칙).
- 구현 중 state-machine.md와 다른 동작이 필요해지면 코드보다 state-machine.md와 spec을 먼저 고친다.

---

## Phase 10: Convergence

- [X] T058 `specs/009-plugin-lifecycle/spec.md`에 남은 짝·단일 피킷 문장을 없앤다. 대체 안내가 덮는 US1, US3, US4, FR-001~012, FR-028, FR-032는 본문을 012와 005로 가는 안내로 줄인다. 대체 안내가 덮지 않는 곳은 세션별 피킷 기준으로 고친다: US5(같은 판정을 두 번 알리지 않음)의 "짝인 창이 바뀜" 시나리오, US8 시나리오 8의 "짝인 세션", 경계 사례의 "짝 후보"와 "`/clear` 뒤 짝", SC-003의 "피킷의 짝" per FR-021 (partial)
- [X] T059 `hooks/state.ts`의 `claimLive`가 이어받은 `live.desk`가 영문 소문자와 숫자 8자가 아니면 새로 정하게 한다. 0.5.x 세션이 만든 짧은 창 ID를 그대로 쓰면 피킷이 `--owner`를 거부해 그 세션에서 끝내 뜨지 않는다. `tests/peekit.test.tsx`에 시험을 더한다 per data-model `Live.desk` (partial)
