---

description: "훅 처리 실패 시 fail-safe 차단과 상태 DB 스키마 충돌 규칙 구현 작업 목록"
---

# Tasks: 훅 처리 실패 시 fail-safe 차단과 상태 DB 스키마 충돌 규칙

**Input**: Design documents from `/specs/010-hook-failure-policy/`

**Prerequisites**: `plan.md`, `spec.md`, `research.md`

## Phase 1: User Story 1 - 훅 처리 실패 시 실행 직전 검사 차단 (Priority: P1)

**Goal**: `PreToolUse` 훅의 모든 내부 예외(`OutsideWorkspace` 제외)와 호스트 수준 실패(서버 미기동·종료·시간 초과)가 실행을 통과시키지 않도록 한다.

**Independent Test**: `tests/test_workspace.py`의 훅 예외 차단 테스트, `hooks/hooks.json` 매니페스트 테스트, `claude plugin validate`.

- [x] T001 [P] [US1] `hooks/hooks.json`의 `PreToolUse` `mcp_tool` 훅에 `"onFailure": "block"` 추가 (비차단 이벤트에는 추가하지 않음, FR-002, FR-003)
- [x] T002 [P] [US1] `peekit_checkit/runtime/host.py`의 `answer()`가 `OutsideWorkspace` 외 모든 `Exception`을 포착해 `PreToolUse`는 `deny`, 그 외 이벤트는 `additionalContext`로 반환하도록 수정 (FR-001)
- [x] T003 [US1] `peekit_checkit/runtime/server.py`의 `peekit_hook` 진입부(`work.join`, `announce`) 예외가 `PreToolUse` 통과로 이어지지 않도록 보호 (FR-004)
- [x] T004 [US1] `tests/test_workspace.py`에 US1 테스트 추가: `subprocess.TimeoutExpired`, `LLMError`, `RuntimeError` 등 임의 예외 차단, `OutsideWorkspace` 비개입 유지, `hooks/hooks.json`의 `onFailure: "block"` 검증, `peekit_hook` 진입부 예외 차단 (SC-001, SC-002)

---

## Phase 2: User Story 2 - 상태 DB 스키마 호환 규칙과 비호환 충돌 시 재시작 안내 (Priority: P1)

**Goal**: 추가형 변경은 `SCHEMA`를 유지하고, 비호환 변경으로 `PRAGMA user_version > SCHEMA`가 되었을 때 훅과 MCP 도구 모두 명확한 세션 재시작 안내를 반환한다.

**Independent Test**: `tests/test_workspace.py`에서 `PRAGMA user_version`을 `SCHEMA + 1`로 설정한 DB로 `Workspace`, `host.answer()`, `set_enabled(False)` 동작 검증.

- [x] T005 [US2] `peekit_checkit/runtime/workspace.py`에 `SchemaVersionError(ValueError)` 정의 및 `SCHEMA` 변경 규칙 주석 명시, `_db()`의 `schema > SCHEMA` 분기에서 `SchemaVersionError` 발생 (FR-005, FR-006)
- [x] T006 [US2] `peekit_checkit/runtime/host.py`의 `answer()`에서 `SchemaVersionError`를 별도 포착해 `PreToolUse` 거부 사유와 비차단 이벤트 맥락에 세션 재시작 안내 반환 (FR-007)
- [x] T007 [US2] `tests/test_workspace.py`에 US2 테스트 추가: `SchemaVersionError` 발생 및 `ValueError` 하위 호환, `PreToolUse` 거부 사유와 `UserPromptSubmit` 맥락의 재시작 안내 포함, `set_enabled(False)` 정상 동작 (SC-003)

---

## Phase 3: 기준 스펙, 릴리스 버전, 최종 검증

**Purpose**: 기준 spec 동기화, 롤링 릴리스 버전 갱신, 전체 테스트 및 플러그인 검증.

- [x] T008 [P] 기준 spec 갱신: `specs/002-mcp-server/spec.md`(스키마 호환 규칙, `SchemaVersionError` 재시작 안내), `specs/004-claude-code-plugin/spec.md`(FR-004, SC-002, 알려진 불일치 "훅 처리가 잡지 않는 예외" 제거) (FR-008)
- [x] T009 [P] 버전 `0.5.1`로 올리기(`pyproject.toml`, `.claude-plugin/plugin.json`, `uv lock`) 및 `CHANGELOG.md`의 `## 0.5.1 - 2026-12-08` 항목 작성
- [x] T010 `uv run pytest` 전체 실행 및 `claude plugin validate .` 실행으로 모든 검증 통과 확인 (SC-002, SC-004)
