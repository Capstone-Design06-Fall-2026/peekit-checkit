# Feature Specification: 바탕화면 피킷

**Feature Branch**: `005-desktop-pet`

**Created**: 2026-12-06

**Status**: Baseline (2026-12-06 구현 기준)

**Input**: 현재 구현 기준 spec. 대상 코드는 `desktop/peekit_pet.pyw`, `desktop/fonts/`, `hooks/desk.ts`(바탕화면 연동)

## 개요

바탕화면 피킷은 Windows 바탕화면에 떠다니는 피킷 캐릭터다. Claude Code 플러그인(004)의 상태를 터미널 밖에서
보여 주고, 사용하기를 켜고 끄는 부탁을 보낸다. 판정은 하지 않는 표현 계층이다(constitution I).

플러그인과는 Windows 사용자 상태 폴더의 `peekit\desktop` 폴더(브리지)의 파일로 이야기한다(009). 플러그인 버전마다
설치 폴더가 달라도 브리지는 하나이고, WSL의 플러그인도 Windows 쪽 같은 폴더를 쓴다. 파일은 임시 파일에 쓴 뒤 이름을
바꿔 한 번에 바꾼다.

| 파일 | 쓰는 쪽 | 내용 |
|---|---|---|
| `win.<창 ID>.json` | 화면이 붙은 플러그인 창마다(바뀌면 바로, 그대로면 2초마다) | 창 ID(`desk`), 연결, 지켜보기, 판정, 표정(`mood`), 최근 사용 시각(`active`), 처리한 부탁(`handled`), 플러그인 버전과 피킷 스크립트(`plugin`) |
| `sprites.json` | 짝인 플러그인 창 | 표정별 픽셀 그림과 고른 색 |
| `request.json` | 바탕화면 피킷 | 부탁: `use`(사용하기), `stop`(그만 쓰기), 처리할 창(`owner`) |
| `pet.json` | 바탕화면 피킷(2초마다, 짝이 바뀌면 바로) | 살아 있음 신호(시각, pid, 피킷 버전 `v`), 고른 짝(`owner`) |
| `pet_off.json` | 둘 다 | 사람이 자동 띄우기를 꺼 두었는지(`off`) |
| `pet_pos.json` | 바탕화면 피킷 | 창 위치 |
| `migrated.json` | 바탕화면 피킷 | 옛 브리지 폴더에서 옮겨 온 시각. 있으면 다시 옮기지 않는다 |
| `pet.log` | 바탕화면 피킷 | 로그 |

사람이 보는 화면(터미널, VS Code 창, 데스크톱 앱)이 붙은 Claude Code 창만 창 파일을 쓰고, 그 가운데서 바탕화면 피킷이
짝 하나를 고른다. 6초 안에 갱신된 창 가운데 가장 최근에 사용자가 만진 창(`active`)이 짝이고, 지금 짝은 다른 창이 더 최근에
만져졌을 때만 바뀐다. 화면이 모두 떨어지거나 세션이 끝난 창은 자기 창 파일을 바로 지운다. 5분 넘게 바뀌지 않은 창 파일은
피킷이 지운다(009 state-machine.md 6, 7).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - 바탕화면에서 판정을 본다 (Priority: P1)

플러그인이 판정을 받으면 바탕화면 피킷의 표정이 바뀌고 말풍선으로 알려 준다.

**Why this priority**: 터미널을 보지 않아도 판정을 알 수 있게 하는 것이 이 기능의 목적이다.

**Independent Test**: 수동 시험. Windows나 WSL 안의 Claude Code에서 `/peekit 바탕화면`으로 띄운 뒤, 실제 서버와 연결하지 않은 상태(또는 가짜 서버, 004 US5)에서 연습 장면(KEEP, REFRESH, REPLAN, BLOCK)을 바꿔 표정과 말풍선을 확인한다. 실제 서버에 연결된 상태에서는 연습 장면으로 들어갈 수 없다.

**Acceptance Scenarios**:

1. **Given** 바탕화면 피킷이 떠 있음, **When** 짝인 창이 판정에 맞춰 창 파일의 `mood`와 판정을 바꾸면, **Then** 그 표정과 말풍선을 보인다. 다른 말풍선(물음, 기다림)이 열려 있는 동안의 알림은 띄우지 않는다.
3. **Given** 판정 P를 이미 알림, **When** 연결이 잠깐 끊겼다 같은 P로 돌아오거나, 짝인 창이 바뀌어도 P이거나, 짝이 이미 알린 창들 사이를 오가면, **Then** 다시 알리지 않는다. 판정은 코드, 제목, 대상 줄(`line`)로 가린다. 다른 판정이 나오거나, 판정이 지워졌다 다시 나오면 알린다(009).
2. **Given** `sprites.json`의 색이 바뀜, **When** 다음 갱신, **Then** 고른 색으로 그린다.

---

### User Story 2 - 바탕화면에서 사용하기를 켠다 (Priority: P2)

피킷을 누르면 "피킷을 사용하실건가요?" 말풍선이 뜬다. 예를 누르면 플러그인이 연결하고 사용하기를 켠다. 사용 중에는
닫기와 사용 중지를 고를 수 있다.

**Why this priority**: 데모에서 터미널 명령 없이 시작하게 하는 경로다.

**Independent Test**: 수동 시험. 예와 사용 중지를 눌러 플러그인 띠의 상태가 바뀌는지 본다.

**Acceptance Scenarios**:

1. **Given** 꺼진 상태, **When** 예를 누르면, **Then** `request.json`에 `use` 부탁(고유 id, 시각, 처리할 창 `owner`)을 쓰고, 그 창의 플러그인이 연결과 사용하기를 처리한다. 플러그인은 자기에게 온 2분 안의 부탁만 받고, 같은 id는 한 번만 처리한다. 피킷은 그 창이 처리했다고 알리거나 2분이 지나면 부탁을 지운다.
2. **Given** 짝이 없음(6초 안에 갱신된 창 파일이 없음), **When** 예를 누르면, **Then** 처리할 창 없이(`owner: null`) 부탁을 쓰고 `vscode://anthropic.claude-code/open`으로 VS Code의 Claude Code 창을 연 뒤 기다린다. 처음 생긴 짝이 그 부탁을 처리한다.
3. **Given** 사용 중, **When** 사용 중지를 누르면, **Then** `stop` 부탁을 쓴다.

---

### User Story 3 - 띄우고 옮기고 끈다 (Priority: P3)

사람이 보는 화면(터미널, VS Code 창, 데스크톱 앱)이 붙은 Claude Code 세션이 로드되면 저절로 뜬다. `/peekit 바탕화면`이나
메뉴로도 띄운다. 끌어서 옮기고(위치는 다음에도 유지), 마우스를 올리면 웃는다. 오른쪽 클릭 메뉴는 "말풍선 닫기",
"이번만 닫기", "자동으로 띄우지 않기"다(009). 이번만 닫으면 꺼짐 표시는 그대로 두고 `pet.json`에 닫힌 표시(`closed`)를
남겨, 그때 열려 있던 세션은 다시 띄우지 않고 그 뒤에 시작한 세션이 다시 띄운다. 자동으로 띄우지 않기는 꺼짐 표시(`pet_off.json`)를
켠 뒤 닫는다. 그 표시를 쓰지 못하면 닫지 않는다. 사람이 닫지 않았는데 피킷이 끝나면 화면이 붙은 세션이 다시 띄운다. 플러그인 꾸미기 패널의 자동 띄우기
켜기/끄기도 같은 꺼짐 표시를 쓴다(008).

**Why this priority**: 기본 조작이다.

**Independent Test**: 띄우기와 자동 띄우기는 `tests/peekit.test.tsx`, 닫기 메뉴가 쓰는 파일은 `tests/test_desktop_pet.py`, 창 조작은 수동 시험.

**Acceptance Scenarios**:

1. **Given** 이미 떠 있음, **When** 다시 띄우면, **Then** 하나만 남는다(이름 있는 mutex `PeekItDesktopPet`).
2. **Given** 사람이 "자동으로 띄우지 않기"로 닫음, **When** 플러그인이 저절로 띄우려 하면, **Then** `pet_off.json`을 보고 띄우지 않는다. 저절로 띄운 피킷(`--auto`)도 뜨자마자 꺼짐 표시를 보면 바로 끝난다. 사람이 다시 띄우면 `pet_off.json`을 `{"off": false}`로 바꾼다.
3. **Given** `pet.json` 신호가 6초 안에 있고 닫힌 표시가 없음, **When** 플러그인이 저절로 띄우려 하면, **Then** 이미 떠 있다고 보고 그냥 둔다.
4. **Given** 터미널에서 시작한 세션, 또는 나중에 VS Code 창이나 데스크톱 앱이 붙은 세션, **When** 로드되거나 붙으면, **Then** 1초 안에 저절로 띄운다. 화면이 없는 실행(`claude -p`)이나 휴대폰만 붙은 세션에서는 띄우지 않고 브리지 폴더에 쓰지도 않는다. 붙은 화면은 1초마다 다시 확인한다.
7. **Given** 사람이 "이번만 닫기"로 닫음, **When** 그 뒤에 화면이 붙은 Claude Code 세션이 새로 시작하면, **Then** 다시 뜬다. 이미 열려 있던 세션과 그 세션의 플러그인 다시 읽기는 다시 띄우지 않는다.
8. **Given** 사람이 닫지 않았는데 피킷이 끝남(교체 실패, 강제 종료), **When** 화면이 붙은 세션이 6초 넘게 신호를 못 받으면, **Then** 다시 띄운다. 띄워도 뜨지 않으면 플러그인 로드 하나에서 연달아 1분 간격으로 세 번까지만 시도하고(피킷이 뜬 것을 보면 다시 센다), uv가 없거나 지원하지 않는 OS면 더 시도하지 않는다(009 FR-028).

---

### User Story 4 - 업데이트해도 피킷이 하나로 이어진다 (Priority: P2)

플러그인 버전이 바뀌어도 같은 브리지 폴더를 쓰고, 떠 있는 피킷은 새 버전으로 바뀐다(009).

**Why this priority**: 롤링 릴리스라 PR마다 버전이 바뀌고, 버전마다 설치 폴더가 따로 생긴다.

**Independent Test**: `tests/test_desktop_pet.py`, 수동 시험(009 quickstart).

**Acceptance Scenarios**:

1. **Given** 이 기능 전 버전이 설치 폴더 안 `.peekit-desktop`에 남긴 위치와 꺼짐 표시, **When** 새 피킷이 처음 뜨면, **Then** 새 폴더에 없을 때만 가장 최근 것을 한 번 옮겨 온다.
2. **Given** 이 기능 전 버전의 피킷이 떠 있음, **When** 새 피킷이 뜨면, **Then** 옛 폴더의 살아 있음 신호(10초 안)와 pid를 보고, 그 프로세스가 Python이고 그 신호보다 먼저 시작했을 때만 끝낸 뒤 대신 남는다.
3. **Given** 떠 있는 피킷보다 높은 버전의 플러그인이 짝, **When** 짝 창 파일의 `plugin.version`을 읽으면, **Then** `plugin.script`를 `--replace <pid>`로 띄운다. 새 피킷은 창을 숨긴 채 만든 뒤 `replacing.json`으로 떴다고 답하고 단일 실행 잠금을 최대 10초 기다리며, 잠금을 얻은 뒤에 창을 보인다. 옛 피킷은 그 답을 보고 끝난다. 10초 안에 답이 없으면 옛 피킷이 남고 그 버전으로 다시 시도하지 않는다. 같거나 낮은 버전으로는 바뀌지 않는다.
5. **Given** 꾸미기 패널, **When** 자동 띄우기를 끄면, **Then** `pet_off.json`을 `{"off": true}`로 쓴다. 지금 떠 있는 피킷은 닫지 않는다. 다시 켜면 `{"off": false}`로 바꾸고, 떠 있지 않으면 바로 띄운다.
6. **Given** Windows에 uv가 없거나 Windows와 WSL이 아닌 OS, **When** 사람이 띄우려 하면, **Then** 띄우지 않고 그 이유를 알린다.

---

### Edge Cases

- 살아 있는 창 파일이 없음(없거나 깨졌거나 6초 넘게 갱신되지 않음): 플러그인이 꺼진 것으로 보고 꺼진 상태로 그린다.
- `sprites.json`이 깨짐: 이전 그림을 그대로 쓴다.
- 글꼴 `Jua`를 쓸 수 없음: `Malgun Gothic`으로 그린다. 글꼴 등록 중 예외가 나면 로그에 경고를 남긴다.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: 바탕화면 피킷은 Windows 쪽 uv가 실행하는 uv 관리 Python(tkinter)으로 돌고, 투명 창에 피킷 그림을 그려야 한다. Windows와 WSL 모두 같은 방식으로 띄운다(`uv run --no-project --managed-python --gui-script`, 콘솔 없는 `uvw`가 없으면 `uv`를 숨긴 창으로). 프로젝트 가상환경은 쓰지 않는다. WSL의 플러그인 폴더 가상환경은 Linux MCP 서버의 것이다.
- **FR-002**: 플러그인과는 브리지 폴더(Windows 사용자 상태 폴더의 `peekit\desktop`)의 JSON 파일로만 이야기하고, MCP 서버를 직접 부르지 않아야 한다. 양쪽 모두 파일을 한 번에 바뀌도록 쓴다.
- **FR-003**: 판정 규칙을 갖지 않는다. 표정은 짝인 창이 창 파일에 적어 준 `mood`를 그대로 쓰고, 스스로 바꾸는 것은 마우스를 올렸을 때(`smile`)와 플러그인이 꺼져 있을 때(깨어 있으면 `idle`, 아니면 `sleep`)뿐이다.
- **FR-004**: 한 사용자 세션에 하나만 떠야 한다. 새 버전으로 바뀔 때도 하나만 남고, 옛 피킷은 새 피킷이 답한 뒤에만 끝난다(009 state-machine.md 7).
- **FR-005**: 사람이 끈 상태(`pet_off.json`)를 플러그인의 자동 띄우기보다 우선해야 한다.
- **FR-006**: 바탕화면 피킷은 띄운 Claude Code 세션이나 플러그인을 다시 불러오는 것과 상관없이 떠 있어야 한다. 플러그인은 PowerShell `Start-Process`로 세션과 떼어 띄운다. 짝인 세션이 끝나면 피킷은 꺼진 상태로 남거나 다른 창과 짝이 된다. 사람이 띄우는 것과 달리 저절로 띄울 때는 `--auto`를 붙인다.
- **FR-007**: 창 파일 쓰기와 부탁 처리는 사람이 보는 화면이 붙은 세션만 한다(004 FR-010). 짝은 바탕화면 피킷이 고르고 `pet.json`의 `owner`로 알린다.

### Key Entities

- **브리지 폴더** `<Windows 사용자 상태 폴더>\peekit\desktop`: 위 표의 파일들. 예전 위치(`.peekit-desktop/`)는 `.gitignore`에 남아 있다.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 플러그인의 판정이 바뀐 뒤 2초 안에 바탕화면 피킷의 표정이 바뀐다. 마우스를 올려 둔 동안은 `smile`이 먼저다(플러그인이 1초마다 확인해 바뀌면 쓰고, 피킷이 0.4초마다 읽는다).
- **SC-002**: 여러 번 띄워도 창은 하나다.

## Assumptions

- 사용자는 Windows에서 Claude Code를 바로 돌리거나 WSL 안에서 돌린다.
- Windows 쪽 `PATH`에 uv가 있다. WSL에서 쓸 때도 Windows에 uv를 설치한다.
- WSL에서 Windows의 PowerShell을 부를 수 있다.

## 알려진 불일치

- **Linux와 macOS 미지원**: 바탕화면 피킷은 Windows와 WSL에서만 뜬다. 창이 Windows 전용 기능(색 하나를 투명하게 하는 창, 이름 있는 mutex, 글꼴 등록, `os.startfile`)에 기댄다. constitution 개발 제약의 "Windows와 Linux(WSL 포함) 양쪽"에서 네이티브 Linux는 빠져 있다.
- **띄운 뒤의 실패는 모름**: 플러그인은 `Start-Process`가 돌아오면 띄운 것으로 본다. uv 관리 Python을 처음 받다가 실패하는 것처럼 그 뒤에 생긴 실패는 알리지 못한다.
- **창 자체의 자동 시험 없음**: 창 그리기와 조작은 자동 테스트가 없다. `tests/test_desktop_pet.py`는 브리지 위치, 옮겨 오기, 교체 판단, 알림 판단, 닫기 메뉴가 쓰는 파일만 다룬다.
- **절약량 게이지**: 004와 같이 예시 비율(사용량 40%, 절약량 22%)을 그린다.
