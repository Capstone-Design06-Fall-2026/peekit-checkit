# Implementation Plan: 훅 거부 이유 전달과 세션 기록 정리

**Branch**: `28-hook-reason-session-cleanup` | **Date**: 2026-12-08 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/011-hook-reason-session-cleanup/spec.md`

## Summary

훅이 에이전트에 전달하는 거부 이유와 프롬프트 안내를 정확히 맞추고, 세션 단위 기록이 계속 쌓이지 않도록 정리 경로를 추가한다.

1. **엔진 거부 이유의 선별 전달(#23)**: `peekit_checkit/runtime/workspace.py`에 전용 예외 `WriteDeniedError(ValueError)`를 추가하고, `begin_write()`의 계획 없는 수정 대상 변경 거부, 동시 수정 예약 충돌 거부, 수정 요청 ID 누락 거부에서만 발생시킨다(파일 이름의 제어 문자는 공백으로 치환한 한 줄 문자열로 정규화). `host.answer()`는 `(SchemaVersionError, WriteDeniedError)`만 `PeekIt BLOCK. <이유>`로 전달하고 그 외 모든 예외는 기존 일반 안내(`PeekIt 확인 필요`)로 차단해 지시 경계(instruction boundary)를 유지한다.
2. **하위 호환 세션 기록 정리(#24)**: `SCHEMA = 6`을 유지한 채 추가형 테이블 `session_activity(session TEXT PRIMARY KEY, updated_at REAL NOT NULL)`를 도입한다. `reads`와 `request:<session>` 기록 시 활동 시각을 갱신하고, `sweep_sessions()`로 24시간(`SESSION_TTL`) 지난 세션과 서브에이전트의 `reads`, `request:<session>`, 그리고 pre-0.5.0 잔재 `prompt:*`를 삭제한다. 서버 시작 시와 세션 쓰기 시(1시간 간격) 자동 정리하며, 미추적 기존 기록에는 정리 시점 기준 기한을 부여해 동시 실행 중인 0.5.1 세션과 충돌하지 않는다.
3. **불필요한 이전 읽기 안내 제거(#24)**: `host.prompt()`는 `resume()` 결과가 비어 있을 때 `There are prior reads with no registered action.` 안내를 포함하지 않는다. `Workspace.previous_reads()`는 만료된 세션의 읽기를 제외하고, `peekit_status(include_pending=true)`는 현재 세션과 만료 세션을 제외한다.

## Technical Context

**Language/Version**: Python 3.11+ (MCP 서버 및 테스트)

**Primary Dependencies**: 표준 라이브러리 (`sqlite3`, `json`, `time`, `pathlib`), `mcp` (MCP 서버)

**Storage**: 사용자 상태 폴더의 SQLite DB (`workspace.sqlite3`, `SCHEMA = 6` 유지, 추가형 테이블 `session_activity` 추가)

**Testing**: `uv run pytest` (외부 API 호출 없음), `claude plugin validate`

**Target Platform**: Windows 및 Linux(WSL 포함)

**Project Type**: Python MCP 서버 패키지 + Claude Code 플러그인

**Constraints**:
- `peekit_checkit/core/engine.py`는 수정하지 않음(표준 라이브러리 전용 유지).
- 파일 입출력 UTF-8 명시, Windows 및 Linux 호환 유지.
- `SCHEMA` 번호를 상향하지 않으며 기존 `reads`(3열)와 `settings`(2열, 리스트 JSON) 형식을 유지(010 호환 규칙 준수).
- 파일 내용, 외부 소스 값, 일반 예외 원문이 훅의 지시 경계 밖으로 노출되지 않도록 보장.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

- **I. MCP 서버가 본체다**: PASS — 거부 이유 예외 분류와 세션 기록 만료 및 정리는 모두 MCP 서버 코어 런타임(`runtime/workspace.py`, `runtime/host.py`, `runtime/server.py`)에 둔다. 플러그인 UI는 수정하지 않는다.
- **II. 에이전트에 묶이지 않는다**: PASS — `WriteDeniedError`와 `sweep_sessions()`는 `Workspace` 계층에 두어 에이전트 종류와 무관하게 동작한다. `host.py`는 기존 Claude Code 훅 어댑터 경계 안에서만 응답 문구를 정리한다.
- **III. 확신할 수 없으면 멈춘다 (fail-safe)**: PASS — 거부 조건을 완화하지 않고, 엔진이 허용한 고정 거부 사유와 한 줄 대상 파일 이름만 전달한다. 그 외 모든 예외는 여전히 차단(`deny`)되고 원문을 숨긴다.
- **IV. 바뀐 것만 다시 읽는다**: PASS — 실행 직전 Peek/Check 읽기 횟수를 늘리지 않으며, 새 세션마다 불필요한 `peekit_status` 호출을 유발하던 거짓 이전 읽기 안내를 없애 비용을 줄인다.
- **V. 수정 대상은 작업 폴더의 파일이다**: PASS — 작업 폴더 밖 파일(`OutsideWorkspace`) 비개입과 사용자 상태 폴더 격리를 그대로 유지한다.
- **VI. 판정 코어는 하나다**: PASS — `peekit_checkit/core/`의 판정 규칙은 변경하지 않는다.

## Project Structure

### Documentation (this feature)

```text
specs/011-hook-reason-session-cleanup/
├── spec.md              # 기능 스펙
├── plan.md              # 이 설계 문서
├── research.md          # 지시 경계, SQLite 하위 호환, 이전 읽기 안내 근거
├── tasks.md             # 구현 작업 목록 (/speckit-tasks)
└── checklists/
    └── requirements.md  # 스펙 품질 체크리스트
```

### Source Code (repository root)

```text
peekit_checkit/runtime/
├── workspace.py                     # WriteDeniedError, session_activity 테이블, SESSION_TTL/SWEEP_INTERVAL, sweep_sessions(), previous_reads 만료 필터
├── host.py                          # WriteDeniedError 거부 사유 전달, prompt()에서 불필요한 이전 읽기 안내 제거
└── server.py                        # 시작 시 sweep_sessions() 호출, peekit_status previous_reads에 current_session 전달

tests/
└── test_workspace.py                # US1(거부 사유 전달과 경계 유지), US2(세션 기록 만료, 정리, 하위 호환, 이전 읽기 안내 미출력) 테스트

specs/
├── 002-mcp-server/spec.md           # 기준 spec 갱신 (WriteDeniedError, 세션 기록 보관 기한과 정리, previous_reads)
└── 004-claude-code-plugin/spec.md   # 기준 spec 갱신 (US1 거부 사유 전달, US2 프롬프트 안내)
```

**Structure Decision**: 기존 단일 Python 패키지(`peekit_checkit/runtime/`) 구조를 유지하며 새 모듈이나 외부 의존성을 추가하지 않는다.

## Complexity Tracking

Constitution Check 위반 사항 없음.
