# Feature Specification: Claude Code 플러그인 UX 다듬기

**Feature Branch**: `008-plugin-ux-polish`

**Created**: 2026-12-08

**Status**: Draft

**Input**: User description: "기존 spec 갱신 (새 기능 아님): specs/004-claude-code-plugin/spec.md 와 specs/005-desktop-pet/spec.md 를 현재 구현(브랜치 feat/improve-claude-plugin-ux 커밋 c27d502, cc4762a, 9d7ea05)에 맞춘다. 004: 사용 중이 아니면 메뉴가 띠의 기본 화면(피킷 부르기 단계 없음, 피킷 그림은 버튼 아님). 닫기는 따로 연 메뉴(사용 중 메뉴 버튼, 좁은 띠, /peekit)에만. 연결 중/끊김은 메뉴 제목. 꾸미기에 바탕화면 자동 띄우기 켜기/끄기. UiState.deskOff. 005: 화면이 붙은 세션이 로드되면 저절로 띄움(터미널 session.start surface, VS Code/데스크톱 session.attach, 다시 불러올 때 session.surfaces). claude -p와 휴대폰만 붙은 세션 제외. Windows와 WSL 모두 Windows 쪽 uv(uvw, 없으면 숨긴 uv)로 uv run --no-project --managed-python --gui-script, PowerShell Start-Process로 분리. uv 없으면 알림, macOS/Linux 미지원 알림. 꾸미기의 자동 띄우기 끄기는 pet_off.json과 같은 표시. pyw 가정과 WSL 전용 한계 제거. 자동 시험 추가됨."

## 개요

Claude Code 플러그인(004)과 바탕화면 피킷(005)을 쓰는 사람이 피킷을 쓰기까지 거치는 단계를 줄인다. 판정, MCP 도구,
바탕화면 피킷 창의 모양과 동작은 바꾸지 않는다(constitution I).

이 기능 전에는 두 가지 불편이 있었다.

- 사용 중이 아닐 때 입력창 위 띠의 말풍선에는 "피킷 부르기" 버튼 하나만 있었다. 무엇을 하든 부르기를 누른 뒤 메뉴에서
  한 번 더 골라야 했다.
- 바탕화면 피킷은 띠가 처음 그려진 뒤에야 저절로 떴고, WSL 안의 Claude Code에서 Windows의 Python 런처로만 띄웠다.
  Windows에서 Claude Code를 바로 쓰거나 Python 런처가 없는 PC에서는 뜨지 않았다.

기준 동작은 004와 005 spec에 반영한다. 이 문서는 바뀐 점과 그 이유를 모은다.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - 띠에서 바로 메뉴를 고른다 (Priority: P1)

사용 중이 아닐 때 입력창 위 띠의 말풍선에 메뉴 버튼이 바로 보인다. 연결 전이면 연결하기와 사용하기가 큰 버튼이고,
나머지(꾸미기, 도움말 등)가 그 아래에 있다. 피킷 그림은 그림일 뿐 누르는 버튼이 아니다. 사용 중에는 판정 화면을 보이고,
메뉴 버튼을 누르면 메뉴가 열린다.

**Why this priority**: 모든 조작이 메뉴에서 시작하므로, 클릭 한 번을 줄이는 효과가 가장 크다.

**Independent Test**: `tests/peekit.test.tsx`. 연결 전 띠를 그리면 연결하기 버튼이 바로 있고 피킷 그림 버튼은 없다.

**Acceptance Scenarios**:

1. **Given** 연결 전, **When** 터미널, VS Code 창, 데스크톱 앱에서 띠를 그리면, **Then** 메뉴 제목 "피킷을 연결할까요?"와 연결하기(1), 사용하기(2)가 바로 보인다.
2. **Given** 사용 중이 아님, **When** 메뉴가 띠의 기본 화면, **Then** 닫기 버튼이 없다. 닫을 곳이 없기 때문이다.
3. **Given** 사용 중, **When** 메뉴 버튼을 누르고 다시 닫기를 누르면, **Then** 메뉴가 열렸다가 판정 화면으로 돌아온다.
4. **Given** 좁은 터미널의 한 줄짜리 띠, **When** 메뉴 버튼을 누르면, **Then** 닫기가 붙은 메뉴가 열리고, 닫기를 누르면 한 줄짜리 띠로 돌아온다.
5. **Given** 서버에 연결하는 중이거나 연결이 끊김, **When** 기본 화면 메뉴를 그리면, **Then** 그 소식을 메뉴 제목으로 보인다.

---

### User Story 2 - Claude Code를 켜면 바탕화면 피킷이 뜬다 (Priority: P2)

사람이 보는 화면(터미널, VS Code 창, 데스크톱 앱)이 붙은 Claude Code 세션이 로드되면 바탕화면 피킷이 저절로 뜬다.
Windows에서 바로 쓰든 WSL 안에서 쓰든 같다.

**Why this priority**: 바탕화면 피킷은 터미널 밖에서 판정을 보여 주는 장치라, 매번 손으로 띄우면 쓰지 않게 된다.

**Independent Test**: `tests/peekit.test.tsx`. 세션을 시작하고 1초가 지나면 띄우기 명령이 실행된다.

**Acceptance Scenarios**:

1. **Given** 터미널에서 시작한 세션, **When** 로드되면, **Then** 1초 안에 바탕화면 피킷을 띄운다.
2. **Given** 화면 없이 시작한 세션, **When** 나중에 VS Code 창이나 데스크톱 앱이 붙으면, **Then** 그때 띄운다.
3. **Given** 화면이 없는 실행(`claude -p`)이나 휴대폰만 붙은 세션, **When** 로드되면, **Then** 띄우지 않는다.
4. **Given** 플러그인을 다시 불러옴, **When** 이미 붙어 있는 화면이 있으면, **Then** 그 화면을 기준으로 판단한다. 이미 떠 있는 바탕화면 피킷은 그대로 둔다.
5. **Given** Windows에 uv가 없음, **When** 메뉴나 `/peekit 바탕화면`으로 띄우면, **Then** Windows에 uv가 있어야 한다고 알린다.
6. **Given** macOS나 Linux, **When** 띄우려 하면, **Then** 띄우지 않고 Windows와 WSL에서만 뜬다고 알린다.

---

### User Story 3 - 자동 띄우기를 켜고 끈다 (Priority: P3)

꾸미기 화면에서 바탕화면 자동 띄우기의 켬/끔을 보고 바꾼다. 끄면 다음부터 저절로 뜨지 않는다. 바탕화면 피킷 창의
"피킷 끄기"와 같은 꺼짐 상태라서, 어느 쪽에서 꺼도 다른 쪽에서 켜면 다시 뜬다.

**Why this priority**: 자동으로 뜨는 것을 원하지 않는 사람을 위한 탈출구다.

**Independent Test**: `tests/peekit.test.tsx`. 꺼 둔 상태에서 로드해도 띄우지 않고, 꾸미기에서 켜면 띄운다.

**Acceptance Scenarios**:

1. **Given** 바탕화면 피킷 창에서 "피킷 끄기"로 껐음, **When** 꾸미기를 열면, **Then** 자동 띄우기가 "끔"으로 보인다.
2. **Given** 자동 띄우기가 꺼져 있음, **When** "자동 띄우기 켜기"를 누르면, **Then** 꺼짐 표시를 지우고, 바탕화면 피킷이 떠 있지 않으면 바로 띄운다.
3. **Given** 자동 띄우기가 켜져 있음, **When** "자동 띄우기 끄기"를 누르면, **Then** 피킷 창의 피킷 끄기와 같은 꺼짐 표시를 남기고, 다음부터 저절로 뜨지 않는다고 알린다. 지금 떠 있는 바탕화면 피킷은 닫지 않는다.

---

### Edge Cases

- Claude Code 창이 여러 개: 바탕화면 피킷과 짝을 이룬 창 하나만 저절로 띄운다. 이미 떠 있으면(살아 있음 신호가 6초 안) 띄우지 않는다.
- uv 관리 Python이 아직 없음: 처음 띄울 때 받아 오느라 피킷이 늦게 뜰 수 있다. 플러그인은 띄우는 명령을 넘긴 뒤 기다리지 않으므로, 받기 실패처럼 그 뒤에 생긴 실패는 알 수 없다.
- 콘솔 없는 uv(`uvw`)가 없음: `uv`를 숨긴 창으로 띄운다.
- 플러그인 경로에 빈칸이나 작은따옴표: 경로가 쪼개지거나 명령이 깨지지 않는다.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: 사용 중이 아니면 메뉴가 띠의 기본 화면이어야 하고, 메뉴를 열기 위한 별도 버튼이 없어야 한다.
- **FR-002**: 닫기 버튼은 따로 연 메뉴(사용 중 화면의 메뉴 버튼, 좁은 띠의 메뉴 버튼, `/peekit`)에만 있어야 한다.
- **FR-003**: 띠의 피킷 그림은 누를 수 없어야 한다.
- **FR-004**: 연결 중과 연결 끊김은 기본 화면 메뉴의 제목으로 알려야 한다.
- **FR-005**: 사람이 보는 화면이 붙은 세션이 로드되면 바탕화면 피킷을 저절로 띄워야 하고, 화면이 없거나 휴대폰만 붙은 세션에서는 띄우지 않아야 한다.
- **FR-006**: Windows와 WSL 모두 Windows 쪽 uv로, uv가 관리하는 Python에서 바탕화면 피킷을 실행해야 한다. 프로젝트 가상환경은 쓰지 않는다. WSL의 플러그인 폴더 가상환경은 Linux MCP 서버의 것이기 때문이다.
- **FR-007**: 바탕화면 피킷은 Claude Code 세션이나 플러그인을 다시 불러오는 것과 상관없이 계속 떠 있어야 한다. 그래서 세션과 떼어 띄운다.
- **FR-008**: Windows에 uv가 없거나 지원하지 않는 OS면, 사람이 띄우려 할 때 그 이유를 알려야 한다.
- **FR-009**: 꾸미기의 자동 띄우기 끄기와 바탕화면 피킷 창의 피킷 끄기는 같은 꺼짐 상태(005의 `pet_off.json`)를 써야 하고, 꺼짐 상태는 자동 띄우기보다 앞서야 한다(005 FR-005).

### Key Entities

- **화면 상태의 자동 띄우기 꺼짐(`deskOff`)**: 꺼짐 상태(`pet_off.json`)를 꾸미기 화면이 그릴 수 있게 옮겨 둔 값. 플러그인이 1초마다 다시 읽는다.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 사용 중이 아닐 때 메뉴의 어느 항목이든 클릭 한 번으로 실행된다(이전에는 두 번).
- **SC-002**: 화면이 붙은 세션이 로드되고 1초 안에 바탕화면 피킷 띄우기가 시작된다.
- **SC-003**: Windows에 uv만 있으면, Python 런처를 따로 설치하지 않아도 Windows와 WSL 양쪽에서 바탕화면 피킷이 뜬다.
- **SC-004**: 자동 띄우기를 끈 뒤 새 세션을 열어도 바탕화면 피킷이 저절로 뜨지 않는다.

## Assumptions

- Windows 쪽 `PATH`에 uv가 있다. 네이티브 Windows에서는 MCP 서버 때문에 늘 있고, WSL에서는 Windows에 따로 설치한다.
- WSL에서 Windows의 PowerShell을 부를 수 있다(WSL 기본 설정).
- macOS와 Linux의 바탕화면 피킷은 범위 밖이다. 바탕화면 피킷 창은 Windows 전용 기능(색 하나를 투명하게 하는 창, 창 하나만 남기기, 글꼴 등록, VS Code 열기)에 기대고 있다.
- 바탕화면 피킷 창 자체(`desktop/peekit_pet.pyw`)는 바꾸지 않는다.
