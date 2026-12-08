# Implementation Plan: 세션과 함께 사는 바탕화면 피킷

**Branch**: `012-session-bound-pet` (작업 브랜치 `fix/desktop-icon-session-cleanup`) | **Date**: 2026-12-08 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/012-session-bound-pet/spec.md`

## Summary

바탕화면 피킷을 "Windows 사용자마다 하나, 세션과 따로 산다"에서 "세션 프로세스마다 하나, 그 세션보다 오래 살지 않는다"로
바꾼다.

- **피킷이 주인 프로세스를 직접 지켜본다.** 플러그인이 `$.process.hookEnv()`의 `CLAUDE_PID`를 넘기고, 피킷은 Windows에서
  그 프로세스 핸들을, WSL에서 자기가 띄운 `wsl.exe` 감시 셸을 통해 주인이 없어지는 것을 OS로 기다린다. 창 X, 강제 종료,
  비정상 종료가 모두 여기서 잡히고, 다시 불러오기, 바쁨, 절전은 프로세스를 바꾸지 않으므로 살아 있는 세션의 피킷을 잘못
  끝내지 않는다(research R1).
- 프로세스는 살아 있는데 피킷을 끝낼 때(플러그인 끄기, 화면이 모두 떨어짐)는 플러그인이 박동 파일에 끝 표시를 쓴다.
  플러그인은 0.5초마다 박동 번호를 올리고, 피킷은 시작 뒤 번호가 바뀌는 것을 보아야 창을 보인다. 감시를 쓸 수 없을 때만
  3초 박동 정지를 끝으로 본다(R2).
- 감시는 그림 루프와 떼어 둔 스레드가 하고, 메인 루프가 걸려도 프로세스를 끝낸다(R3). 잘못 끝났으면 주인이 마지막 자리에
  곧바로 다시 띄운다(R7).
- 짝 고르기와 Windows 사용자 전체의 단일 실행 잠금을 없애고, 주인별 잠금으로 세션마다 하나를 보장한다(R4). 교체는 같은
  주인 안에서만 한다(R5).
- 0.5.x의 단일 피킷은 새 피킷이 끝내고, 다시 뜨지 못하게 막는다(R6).
- 이름표와 작업 폴더별 위치를 더한다(R8).

상태 전이와 보장은 [state-machine.md](state-machine.md), 파일과 인자는 [contracts/bridge.md](contracts/bridge.md)에 있다.

## Technical Context

**Language/Version**: TypeScript(Claude Code 플러그인 모듈, 엔진 2.1.339 API), Python 3.11 이상(바탕화면 피킷, uv 관리 Python과 tkinter)

**Primary Dependencies**: 플러그인 엔진(`$.fs`, `$.clock`, `$.session`, `$.state`, `$.process.run`, `$.process.hookEnv`), 피킷은 표준 라이브러리만(`ctypes`의 `OpenProcess`·`WaitForSingleObject`·`GetProcessTimes`, `threading`, `hashlib`, `subprocess`, `tkinter`), WSL에서는 Windows의 `wsl.exe`

**Storage**: 브리지 폴더의 JSON 파일(`%LOCALAPPDATA%\peekit\desktop`). 주인별 파일과 작업 폴더별 위치(`pos/`)

**Testing**: `uv run pytest`(`tests/test_desktop_pet.py`, CI), `claude plugin test .`(`tests/peekit.test.tsx`), 가짜 주인 스크립트와 Windows·WSL 수동 시험([quickstart.md](quickstart.md))

**Target Platform**: Windows와 WSL. macOS와 Linux는 지금처럼 지원하지 않는다

**Project Type**: Claude Code 플러그인(표현 계층) + 데스크톱 보조 프로그램

**Performance Goals**: 종료 알림이 오는 경로 2초, 알림 없는 경로 5초 안에 피킷이 사라짐(SC-002). 판정 표정 반영 2초 안(005 SC-001 유지)

**Constraints**: 피킷은 표준 라이브러리만 쓴다. 플러그인은 Node 없이 `$`로만 밖에 닿는다. 두 프로세스는 서로의 시각을 견주지 않는다. 판정 규칙과 MCP 도구는 바꾸지 않는다

**Scale/Scope**: 세션 1~10개. 파일 `hooks/desk.ts`, `hooks/register.tsx`(종료 처리), `hooks/state.ts`, `types/index.d.ts`, `desktop/peekit_pet.pyw`, 시험 `tests/test_desktop_pet.py`, `tests/peekit.test.tsx`, 새 `tests/fake_owner.py`. 기준 spec 004, 005, 009와 `CHANGELOG.md`, 버전 0.6.0

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 원칙 | 판단 | 근거 |
|---|---|---|
| I. MCP 서버가 본체다 | 통과 | 피킷과 플러그인의 바탕화면 연동만 바꾼다. 피킷은 주인 창 파일의 상태를 그리고 부탁을 넘기기만 한다. MCP 서버와 판정 코어는 건드리지 않는다. |
| II. 에이전트에 묶이지 않는다 | 해당 없음 | MCP 도구의 이름과 입력은 그대로다. 바탕화면 연동은 이미 Claude Code 플러그인 어댑터 안에 있다. |
| III. fail-safe | 통과 | 판정과 훅 거부 규칙은 그대로다. 피킷이 실패해도 검사 경로에 영향이 없다. 피킷의 수명은 확신이 없으면 끝나는 쪽(박동이 끊기면 끝남)으로 기울였다. |
| IV. 바뀐 것만 다시 읽는다 | 해당 없음 | 검사 경로를 바꾸지 않는다. |
| V. 수정 대상과 상태 위치 | 통과 | 브리지와 위치 기억은 사용자 상태 폴더에 둔다. 작업 폴더에 아무것도 쓰지 않는다. 위치 열쇠는 경로의 해시라 파일 이름에 경로가 드러나지 않는다. |
| VI. 판정 코어는 하나 | 해당 없음 | 코어를 바꾸지 않는다. |
| 개발 제약: Windows와 Linux | 통과(기존 한계 유지) | Windows와 WSL을 같은 박동 방식으로 다룬다(R1). 네이티브 Linux, macOS 미지원은 005 "알려진 불일치"에 이미 적혀 있다. |
| 개발 흐름: 기준 spec | 통과 | 004, 005, 009를 같은 작업에서 고친다(FR-021). 사용자에게 보이는 변경은 CHANGELOG 0.6.0에 적는다. |

Phase 1 뒤 다시 확인: 위반 없음. Complexity Tracking 비움.

## Project Structure

### Documentation (this feature)

```text
specs/012-session-bound-pet/
├── spec.md
├── plan.md              # 이 파일
├── research.md          # 결정과 근거 (R1~R10, 전제 F1~F10)
├── state-machine.md     # 박동, 바탕화면 틱, 피킷 프로세스의 상태 머신과 보장 (009 6, 7, 9절을 대신함)
├── data-model.md        # Live 수명 값, 박동, 창 상태, 피킷, 함께 쓰는 값
├── quickstart.md        # 자동 시험, 가짜 주인 20번, Windows·WSL 수동 시험
├── contracts/
│   └── bridge.md        # 브리지 2판: 파일, 띄우는 인자, mutex
├── checklists/
│   └── requirements.md
└── tasks.md             # /speckit-tasks가 만든다
```

### Source Code (repository root)

```text
hooks/
├── desk.ts          # 박동 타이머(1절), 바탕화면 틱(2절), 주인별 파일, 띄우기 인자, 이전 설계 표시와 --cleanup
├── register.tsx     # session.end에서 박동 끝 표시 (stopDesk 그대로 부름)
└── state.ts         # Live 기본값: bridge, script, deskClosed. since, active 정리
types/
└── index.d.ts       # Live 형
desktop/
└── peekit_pet.pyw   # --owner, 감시 스레드(3.1), 주인별 잠금, 교체, 이전 피킷 정리, 이름표, 작업 폴더별 위치, 파일 정리
tests/
├── test_desktop_pet.py  # 감시 판단, 교체 판단, 이전 피킷, 위치 열쇠, 정리 기준 (tkinter 없이)
├── peekit.test.tsx      # 박동, 끝 표시, 다시 불러오기, 닫힘 표시, 다시 띄우기, 이전 설계 표시
└── fake_owner.py        # 박동만 쓰는 가짜 주인 (quickstart 2)
specs/004-claude-code-plugin/spec.md      # FR-010, 세션 종료 시나리오
specs/005-desktop-pet/spec.md             # 개요 표, FR-004, FR-006, FR-007, US2·US3·US4
specs/009-plugin-lifecycle/spec.md        # US1, US3, US4를 012로 대신한다고 적음
specs/009-plugin-lifecycle/state-machine.md  # 6, 7, 9절을 012 state-machine.md로 바꿈
specs/009-plugin-lifecycle/contracts/bridge.md  # 012 contracts/bridge.md로 대신한다고 적음
CHANGELOG.md, pyproject.toml, .claude-plugin/plugin.json, uv.lock  # 0.6.0
```

**Structure Decision**: 새 모듈을 만들지 않고 바탕화면 연동이 있는 두 파일(`hooks/desk.ts`, `desktop/peekit_pet.pyw`)을
고친다. 피킷 쪽 판단(감시, 교체, 정리, 위치 열쇠)은 tkinter 없이 부를 수 있는 함수와 시계를 주입하는 감시 클래스로 빼서
CI에서 시험한다.

## 구현 순서와 위험

1. **피킷의 감시와 주인별 잠금 먼저**(state-machine 3절): 이것만으로 0.5.x 플러그인이 띄운 피킷은 `--owner`가 없어 뜨지 않고,
   새 피킷은 박동 없이는 살지 못한다. 감시 판단은 순수 함수와 시험부터 만든다.
2. **플러그인 박동**(1절): `live.bridge`로 다시 불러오기 때 브리지를 다시 찾지 않는 것이 핵심이다. 이것이 빠지면 WSL에서
   다시 불러올 때마다 피킷이 끝난다(R2).
3. **바탕화면 틱 정리**(2절): 짝, `active`, `since`, VS Code 열기를 없애고 주인별 파일로 바꾼다.
4. **교체, 이전 설계, 이름표, 위치**(R5, R6, R8).
5. **기준 문서와 버전**: 009 state-machine 6, 7, 9절 교체, 004·005·009 spec, CHANGELOG 0.6.0.

| 위험 | 대응 |
|---|---|
| 엔진이 바뀌어 `CLAUDE_PID`가 다른 프로세스를 가리킴(래퍼 등) | 2.1.339에서는 Windows와 WSL 모두 Claude Code 프로세스 자체임을 확인했다(research F8). 엔진을 올릴 때 quickstart 0을 다시 한다 |
| 실제 모듈에서 다시 불러오기 공백이 늘어남 | 최소 모듈로는 1초 안(research F9). `session.start`에서 다른 일을 기다리기 전에 박동을 먼저 건다. quickstart 4에서 `pet.log`의 가장 긴 틈을 본다 |
| 감시를 쓸 수 없는 환경에서 박동이 3초 넘게 끊김 | 박동 0.5초 간격으로 여유를 두고, 잘못 끝나면 끝난 기록을 남겨 주인이 1초 안에 마지막 자리로 다시 띄운다(R2, R7) |
| 감시 스레드가 부하로 자꾸 멈춰 절전 유예가 되풀이됨 | 같은 `seq`에는 한 번만 준다(state-machine 3.1의 3) |
| 실행이 늦어지는 사이 주인이 죽어 주인 없는 피킷이 뜸 | 시작한 뒤 박동이 바뀌는 것을 보아야 창을 보인다(state-machine 3.1). quickstart 2 `--kill-before-start` |
| 중복 후보가 끝나며 보이는 피킷의 닫힌 표시나 부탁을 지움 | 잠금을 쥔 적 없는 피킷은 주인별 파일을 지우지 않는다(D6) |
| 엔진 작업자 교체 때 `session.start`가 다시 오지 않음 | quickstart 4에서 확인한다. 오지 않으면 바탕화면 틱이 `QUIET`→`BEATING`으로 박동을 다시 시작하므로(1절 `QUIET` 행) 1초 안에 이어진다 |
| 0.5.x 세션과 함께 쓸 때 옛 피킷이 되살아남 | R6의 세 겹(끝내기, mutex 핸들, `pet.json` 표시). 남는 경우는 research R6 "알려진 한계" |
| 세션이 많을 때 브리지 파일이 늘어남 | 주인별 파일 다섯 개. 쓴 쪽이 지우고, 남은 것은 1시간 기준으로 지운다(R9). 잠금이 있는 주인의 파일은 지우지 않는다 |
| 플러그인 끄기에서 늦게 끝난 박동 쓰기가 끝 표시를 덮음 | 박동을 쓴 직후 끝난 상태면 끝 표시를 다시 쓴다. 그래도 남으면 박동 60초 정지로 끝난다(state-machine 1절, 3.1의 4). quickstart 2 `--end-race` |
| WSL 감시기만 끊겨 살아 있는 세션의 피킷이 끝남 | `RECHECK`로 배포판이 도는지 보고 감시기를 다시 띄운다(state-machine 3.2). quickstart 4의 7 |

## Complexity Tracking

> 위반 없음.
