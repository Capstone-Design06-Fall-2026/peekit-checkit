# Implementation Plan: 훅 처리 실패 시 fail-safe 차단과 상태 DB 스키마 충돌 규칙

**Branch**: `010-hook-failure-policy` | **Date**: 2026-12-08 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/010-hook-failure-policy/spec.md`

## Summary

Claude Code의 `PreToolUse` `mcp_tool` 훅이 어떤 방식으로 실패하더라도 도구 실행을 통과시키지 않도록(fail-safe) 두 층위에서 차단한다.

1. **호스트(Claude Code) 층위**: `hooks/hooks.json`의 `PreToolUse` 항목에 `"onFailure": "block"`을 추가해 MCP 서버 미기동·종료·무응답·시간 초과 및 도구 오류 시 Claude Code가 실행을 직접 차단한다.
2. **MCP 서버 층위**: `peekit_checkit/runtime/host.py`의 `answer()`가 `OutsideWorkspace`를 제외한 모든 `Exception`을 포착해 `PreToolUse`에서는 `deny`, 그 외 이벤트에서는 `additionalContext`로 반환한다. `server.py`의 `peekit_hook` 진입부 예외도 같은 방식으로 보호한다.
3. **상태 DB 스키마 충돌 정책**: `workspace.sqlite3`의 하위 호환(추가형) 변경에서는 `SCHEMA`를 유지하고 비호환 변경에서만 올리도록 규칙을 명시한다. `PRAGMA user_version > SCHEMA`일 때 전용 예외 `SchemaVersionError(ValueError)`를 발생시켜, 훅과 MCP 도구 모두 세션 재시작 안내를 명확히 반환한다.

## Technical Context

**Language/Version**: Python 3.11+ (MCP 서버 및 테스트), JSON (`hooks/hooks.json`, `.claude-plugin/plugin.json`)

**Primary Dependencies**: 표준 라이브러리 (`sqlite3`, `json`, `pathlib`), `mcp` (MCP 서버)

**Storage**: 사용자 상태 폴더의 SQLite DB (`workspace.sqlite3`, `PRAGMA user_version` 사용)

**Testing**: `uv run pytest` (외부 API 호출 없음), `claude plugin validate`

**Target Platform**: Windows 및 Linux(WSL 포함), Claude Code (`mcp_tool` 훅 `onFailure: "block"` 지원 버전, 로컬 `2.1.339` 검증 완료)

**Project Type**: Python MCP 서버 패키지 + Claude Code 플러그인

**Constraints**:
- `peekit_checkit/core/engine.py`는 수정하지 않음(표준 라이브러리 전용 유지).
- 파일 입출력 UTF-8 명시, Windows/Linux 호환 유지.
- `BaseException`(`KeyboardInterrupt`, `SystemExit`)은 삼키지 않고 `Exception`만 포착.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

- **I. MCP 서버가 본체다**: PASS — 판정과 예외 변환, 스키마 검사는 모두 MCP 서버(`runtime/workspace.py`, `runtime/host.py`, `runtime/server.py`)에 둔다. `hooks/hooks.json`은 Claude Code 어댑터 설정으로서 호스트 수준 실패 차단만 선언한다.
- **II. 에이전트에 묶이지 않는다**: PASS — 스키마 호환 규칙과 `SchemaVersionError`는 코어 `Workspace` 계층에 두어 에이전트에 무관하게 동작한다. `hooks/hooks.json`과 `host.py`는 기존 Claude Code 어댑터 경계 안에 머문다.
- **III. 확신할 수 없으면 멈춘다 (fail-safe)**: PASS — 이 변경의 직접 목적. 훅 미포착 예외, 서버 미기동·종료·시간 초과, 스키마 불일치 모두 실행을 차단한다. 테스트로 검증한다.
- **IV. 바뀐 것만 다시 읽는다**: PASS — Peek/Check 비용이나 읽기 횟수를 늘리지 않는다.
- **V. 수정 대상은 작업 폴더의 파일이다**: PASS — 작업 폴더 밖 파일(`OutsideWorkspace`)의 기존 비개입 동작을 그대로 유지한다.
- **VI. 판정 코어는 하나다**: PASS — `peekit_checkit/core/`의 판정 규칙은 변경하지 않는다.

## Project Structure

### Documentation (this feature)

```text
specs/010-hook-failure-policy/
├── spec.md              # 기능 스펙
├── plan.md              # 이 설계 문서
├── research.md          # Claude Code 2.1.339 실동작 검증 및 스키마 정책 근거
├── tasks.md             # 구현 작업 목록 (/speckit-tasks)
└── checklists/
    └── requirements.md  # 스펙 품질 체크리스트
```

### Source Code (repository root)

```text
hooks/
└── hooks.json                       # PreToolUse에 "onFailure": "block" 추가

peekit_checkit/runtime/
├── workspace.py                     # SchemaVersionError 추가, 스키마 변경 규칙 주석 명시
├── host.py                          # SchemaVersionError 별도 안내, Exception 전체 포착
└── server.py                        # peekit_hook 진입부 예외 보호

tests/
└── test_workspace.py                # 훅 예외 차단, 스키마 불일치 안내, hooks.json 검증 테스트

specs/
├── 002-mcp-server/spec.md           # 기준 spec 갱신 (스키마 호환 규칙 및 재시작 안내)
└── 004-claude-code-plugin/spec.md   # 기준 spec 갱신 (FR-004, SC-002, 알려진 불일치 해소)
```

**Structure Decision**: 기존 단일 Python 패키지(`peekit_checkit/`)와 플러그인 매니페스트(`hooks/`) 구조를 유지하며 새 모듈이나 의존성을 추가하지 않는다.

## Complexity Tracking

Constitution Check 위반 사항 없음.
