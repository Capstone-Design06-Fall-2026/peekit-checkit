# Implementation Plan: 플러그인 주변 구성 요소의 라이프사이클 정비

**Branch**: `009-plugin-lifecycle` (작업 브랜치 `chore/analyze-plugin-lifecycle`) | **Date**: 2026-12-08 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/009-plugin-lifecycle/spec.md`

## Summary

다음 다섯 가지를 고친다. 판정 코어와 계획, 계약의 저장과 해제는 바꾸지 않는다.

- 바탕화면 브리지를 사용자 상태 폴더로 옮긴다. 옛 버전 피킷은 끝내고, 새 버전 피킷은 스스로 교체되게 한다.
- 화면이 붙은 세션만 바탕화면 피킷의 짝이 되고, 세션이 끝나면 짝을 내려놓는다.
- "사용하기"와 판정 표시를 MCP 서버 프로세스(세션)의 값으로 옮긴다.
- 연결 재시도와 세션 모델 중계의 동시 처리를 더한다.
- 통로 파일, 서버 버전, CLI 손자 프로세스, 판정 카드처럼 프로세스가 끝난 뒤 남는 것을 정리한다.

설계 근거는 [research.md](research.md)에 있다.

## Technical Context

**Language/Version**: Python 3.11 이상(MCP 서버, 바탕화면 피킷은 uv 관리 Python과 tkinter), TypeScript(Claude Code 플러그인 모듈, 엔진 2.1.339 API)

**Primary Dependencies**: `mcp`(MCP 서버), Claude Code 플러그인 엔진(`$.fs`, `$.session`, `$.clock`, `$.mcp`, `$.process`), 표준 라이브러리(`ctypes`, `subprocess`, `importlib.metadata`)

**Storage**: 사용자 상태 폴더의 파일(브리지 폴더, `channels/`)과 SQLite(바뀌는 것은 `last_check`를 더 쓰지 않는 것뿐)

**Testing**: `uv run pytest`(CI), `claude plugin test .`(`tests/peekit.test.tsx`, CI 밖), Windows 수동 시험([quickstart.md](quickstart.md))

**Target Platform**: Windows, Linux, WSL. 바탕화면 피킷은 Windows와 WSL만

**Project Type**: MCP 서버 + Claude Code 플러그인 + 데스크톱 보조 프로그램

**Performance Goals**: 짝 넘김 1초 안, 판정 표정 반영 2초 안(005 SC-001 유지), 서버가 늦게 떠도 15초 간격 안에 연결

**Constraints**: 바탕화면 피킷은 표준 라이브러리만 쓴다. 플러그인은 Node 없이 `$`로만 밖에 닿는다.

**Scale/Scope**: 파일 약 12개(`hooks/desk.ts`, `link.ts`, `relay.ts`, `session.ts`, `register.tsx`, `state.ts`, `desktop/peekit_pet.pyw`, `runtime/channel.py`, `server.py`, `host.py`, `workspace.py`, `state.py`, `providers/cli.py`)와 기준 spec 002, 004, 005, 007

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| 원칙 | 판단 | 근거 |
|---|---|---|
| I. MCP 서버가 본체다 | 통과 | 사용하기와 판정 표시는 MCP 서버가 갖고, 플러그인과 바탕화면 피킷은 그것을 그리기만 한다. 판정 규칙은 표현 계층에 더하지 않는다. |
| II. 에이전트에 묶이지 않는다 | 통과 | 도구 이름과 입력은 그대로다. 세션 단위는 MCP 서버 프로세스 단위라, 다른 에이전트에서도 서버 하나가 세션 하나다. |
| III. fail-safe | 통과 | 판정과 훅의 거부 규칙은 그대로다. 세션 모델 중계가 덜 실패하므로, 전처리 실패로 생기던 BLOCK이 준다. 이것은 오탐을 없애는 것이고 BLOCK 조건을 약하게 하는 것이 아니다. |
| IV. 바뀐 것만 다시 읽는다 | 해당 없음 | 검사 경로를 바꾸지 않는다. |
| V. 수정 대상과 상태 위치 | 통과 | 브리지 폴더를 작업 폴더도 설치 폴더도 아닌 사용자 상태 폴더로 옮겨 원칙에 더 맞춘다. |
| VI. 판정 코어는 하나 | 해당 없음 | 코어를 바꾸지 않는다. |
| 개발 제약: Windows와 Linux | 통과 | WSL 브리지 위치(R1), Windows 프로세스 트리 종료(R12), POSIX 프로세스 그룹 종료를 다룬다. |
| 개발 흐름: 기준 spec | 통과 | 002, 004, 005, 007을 같은 작업에서 고친다. |

Phase 1 뒤 다시 확인: 위반 없음. Complexity Tracking 비움.

## Project Structure

### Documentation (this feature)

```text
specs/009-plugin-lifecycle/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── bridge.md
│   └── session-mode.md
├── checklists/requirements.md
└── tasks.md            # /speckit-tasks
```

### Source Code (repository root)

```text
peekit_checkit/
├── runtime/
│   ├── state.py        # 작업 폴더 동의 파일 제거
│   ├── workspace.py    # 세션 단위 on, shown
│   ├── host.py         # shown 갱신과 지우기
│   ├── server.py       # 상태와 set_mode, 버전, 통로 정리
│   └── channel.py      # taken, 토큰 확인 후 지우기, 오래된 파일 정리
└── providers/cli.py    # 프로세스 트리 종료
hooks/
├── desk.ts             # 브리지 위치, 원자적 쓰기, 화면 판단, 짝 내려놓기, plugin 정보
├── link.ts             # 연결 재시도
├── relay.ts            # 동시 처리
├── session.ts          # 세션 종료 처리, 카드 수
├── register.tsx        # session.end 연결
└── state.ts            # 재시도 타이머 값
desktop/peekit_pet.pyw  # 새 브리지, 옮겨 오기, 옛 피킷 끝내기, 교체, 닫기 메뉴, 중복 알림
tests/
├── test_workspace.py, test_external_runtime.py, test_contracts.py, test_drafts.py  # 세션 단위 반영
├── test_channel.py, test_providers.py
├── test_desktop_pet.py # 새 파일
└── peekit.test.tsx
```

**Structure Decision**: 기존 구조를 그대로 쓴다. 새 파일은 바탕화면 피킷의 Python 시험 하나뿐이다.

## Complexity Tracking

없음.
